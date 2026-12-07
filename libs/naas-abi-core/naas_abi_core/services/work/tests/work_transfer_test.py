"""The NATS client's file transfers, on a stream the test plays: before the start, a refusal keeps its class and an
engine that does not open is asked again; after the start, the work service may have stored the file, so only its own
refusals keep their class and anything else is "result unknown", never sent again. The transfer host's own refusals
(a session that is gone) cannot be made on demand over a real broker: the stream here gives them."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from naas_abi_proto.work.v1 import work_pb2 as pb
from nats.errors import NoRespondersError

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.nats_rpc import NatsRPCError
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.work.adapters.secondary.WorkSecondaryAdapterNATSClient import (
    WorkSecondaryAdapterNATSClient,
)
from naas_abi_core.services.work.WorkPorts import (
    WorkConflict,
    WorkInvalid,
    WorkNotFound,
    WorkUnavailable,
    WorkUnknown,
)

FILE = pb.TaskFile(id=5, task_id=7, name="a.bin", size=3).SerializeToString()


class Stream:
    """``_transfer_stream`` of a test. ``before``: a refusal code at the start (nothing done). ``after``: what the
    first read after the start gives: a refusal code, or an exception. ``times``: how many opens fail so."""

    def __init__(
        self, *, before: str | None = None, after: Any = None, times: int = 1_000
    ) -> None:
        self.before, self.after, self.times = before, after, times
        self.opens = 0

    @contextmanager
    def __call__(
        self,
        prefix: str,
        operation: str,
        metadata: bytes,
        raise_error: Any,
        upload: Any = None,
    ) -> Iterator[Iterator[bytes]]:
        self.opens += 1
        failing = self.opens <= self.times
        if failing and self.before is not None:
            raise_error(common_pb2.CallError(code=self.before, message="refused"))
        yield self._frames(raise_error, failing)

    def _frames(self, raise_error: Any, failing: bool) -> Iterator[bytes]:
        if failing and isinstance(self.after, str):
            raise_error(common_pb2.CallError(code=self.after, message="refused"))
        if failing and isinstance(self.after, BaseException):
            raise self.after
        yield FILE


@pytest.fixture
def client() -> Iterator[WorkSecondaryAdapterNATSClient]:
    client = WorkSecondaryAdapterNATSClient(
        "nats://127.0.0.1:1", TEST_TOKENS.source("api"), unavailable_seconds=0.3
    )
    with as_service_account("api"):
        yield client


def _add(client: WorkSecondaryAdapterNATSClient, monkeypatch, stream: Stream) -> Any:
    monkeypatch.setattr(client._rpc, "_transfer_stream", stream)
    return client.add_file(7, "a.bin", "text/plain", b"abc")


@pytest.mark.parametrize(
    "after",
    [
        # The transfer host's own refusals: the file may be stored.
        "NOT_FOUND",  # "Transfer expired or closed": the service uses the code too
        "CONFLICT",
        "RESOURCE_EXHAUSTED",
        "DEADLINE_EXCEEDED",
        "UNAUTHENTICATED",
        "INTERNAL",
        NatsRPCError("NOT_FOUND", "Transfer expired or closed"),
        NatsRPCError("INTERNAL", "Stream sequence mismatch"),
        NoRespondersError(),  # the engine that stored it stopped
        TimeoutError(),
    ],
)
def test_an_upload_that_breaks_after_its_start_is_unknown_and_never_sent_again(
    client, monkeypatch, after
):
    stream = Stream(after=after)
    with pytest.raises(WorkUnknown):
        _add(client, monkeypatch, stream)
    assert stream.opens == 1


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("PERMISSION_DENIED", PermissionDeniedError),
        ("INVALID_ARGUMENT", WorkInvalid),
        ("PAYLOAD_TOO_LARGE", WorkInvalid),
        ("VERSION_CONFLICT", WorkConflict),
    ],
)
def test_the_work_service_s_refusal_after_the_start_keeps_its_class(
    client, monkeypatch, code, error
):
    stream = Stream(after=code)
    with pytest.raises(error):
        _add(client, monkeypatch, stream)
    assert stream.opens == 1


def test_an_engine_that_does_not_hold_the_work_after_the_start_is_asked_again(
    client, monkeypatch
):
    """UNAVAILABLE after the start is the service's own WorkUnavailable: that engine added nothing."""
    stream = Stream(after="UNAVAILABLE", times=1)
    assert _add(client, monkeypatch, stream).id == 5
    assert stream.opens == 2


def test_a_refusal_before_the_start_keeps_its_class(client, monkeypatch):
    with pytest.raises(WorkNotFound):
        _add(client, monkeypatch, Stream(before="NOT_FOUND"))
    stream = Stream(before="RESOURCE_EXHAUSTED", times=1)
    assert _add(client, monkeypatch, stream).id == 5
    assert stream.opens == 2


def test_an_upload_no_engine_opens_is_asked_again_then_unavailable(client, monkeypatch):
    @contextmanager
    def nobody(*args: Any, **kwargs: Any) -> Iterator[None]:
        yield None

    monkeypatch.setattr(client._rpc, "_transfer_stream", nobody)
    with pytest.raises(WorkUnavailable):
        client.add_file(7, "a.bin", "text/plain", b"abc")


def test_a_read_s_refusal_after_the_start_keeps_its_class(client, monkeypatch):
    """A read changes nothing: the work service's NOT_FOUND comes after the start, and stays not found."""
    monkeypatch.setattr(client._rpc, "_transfer_stream", Stream(after="NOT_FOUND"))
    with pytest.raises(WorkNotFound):
        client.read_file(7, 5)
