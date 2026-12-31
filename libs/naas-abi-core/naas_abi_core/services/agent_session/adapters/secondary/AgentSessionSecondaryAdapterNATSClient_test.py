"""The NATS client of agent_session, against its primary on a local nats-server.

The service's own tests (``tests/AgentSessionService_test.py``, written for
in-process callers) run here again, unchanged, with every operation over NATS:
their ``build`` is swapped for one that serves the service through
``AgentSessionPrimaryAdapterNATS`` and hands the tests the NATS client
(``tests/nats_support.RemoteService``). Then: the follow (``stream``) from a
``seq`` in the middle of a turn, and across an engine drain.
"""

from __future__ import annotations

import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock

import nats
import pytest

import naas_abi_core.services.agent_session.tests.AgentSessionService_test as in_process
from naas_abi_core.engine.call_context import ANONYMOUS_PRINCIPAL
from naas_abi_core.engine.nats_test_server import native_nats_server, nats_server_binary
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.agent_session.adapters.agent_session_nats_contract import (
    raise_for_error,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient import (
    AgentSessionSecondaryAdapterNATSClient,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Answer,
    CapacityError,
    EventKind,
    GitIdentityNotReadError,
    InvalidContentError,
    NoGitIdentityError,
    OfferNotReadError,
    ServiceNotRunningError,
    SessionNotFoundError,
    TurnRunningError,
)

# The service's tests, collected here too: they run over NATS in this module.
from naas_abi_core.services.agent_session.tests.AgentSessionService_test import *
from naas_abi_core.services.agent_session.tests.nats_support import Served
from naas_abi_core.services.agent_session.tests.support import (
    build,
    events,
    wait_for,
    wait_request,
    wait_state,
)
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)

# -- without a broker ------------------------------------------------------------------


def test_construction_is_lazy(monkeypatch):
    connect = AsyncMock()
    monkeypatch.setattr(nats, "connect", connect)
    client = AgentSessionSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    client.close_connection()  # nothing to close
    connect.assert_not_called()


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("NOT_FOUND", SessionNotFoundError),
        ("PERMISSION_DENIED", PermissionDeniedError),
        ("TURN_RUNNING", TurnRunningError),
        ("CAPACITY", CapacityError),
        ("UNAVAILABLE", ServiceNotRunningError),
        ("OFFER_NOT_READ", OfferNotReadError),
        ("NO_GIT_IDENTITY", NoGitIdentityError),
        ("GIT_IDENTITY_NOT_READ", GitIdentityNotReadError),
        ("INVALID_REQUEST", InvalidContentError),
        ("INTERNAL", RuntimeError),
    ],
)
def test_each_refusal_comes_back_as_the_services_error(code, error):
    with pytest.raises(error) as raised:
        raise_for_error(code, "refused", "s-1")
    if code == "NOT_FOUND":
        assert raised.value.session_id == "s-1"


def test_a_not_found_with_no_session_is_iams():
    """A start or a list names no session: IAM's not-found, as in process."""
    with pytest.raises(ResourceNotFoundError) as raised:
        raise_for_error("NOT_FOUND", "unknown container", None)
    assert not isinstance(raised.value, SessionNotFoundError)


def test_close_takes_a_session_the_connection_has_its_own_name():
    client = AgentSessionSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    with pytest.raises(TypeError):
        client.close()  # type: ignore[call-arg]
    client.close_connection()


# -- over NATS: the service's tests ----------------------------------------------------


@pytest.fixture(scope="module")
def nats_url() -> Iterator[str]:
    if nats_server_binary() is None:
        pytest.skip("nats-server is not installed")
    with (
        tempfile.TemporaryDirectory() as workdir,
        native_nats_server(Path(workdir)) as url,
    ):
        yield url


@pytest.fixture(autouse=True)
def _over_nats(request, monkeypatch):
    """The service tests' ``build`` serves the service over NATS (a test of
    this module that needs no broker asks for none)."""
    if request.node.name.startswith(
        (
            "test_construction",
            "test_each_refusal",
            "test_a_not_found",
            "test_close_takes",
            "test_failures_of_separate",
            "test_a_thread_that_cannot",
            "test_a_failed_transfer",
        )
    ):
        yield
        return
    nats_url = request.getfixturevalue("nats_url")
    served: list[Served] = []

    def remote_build(tmp_path, **options):
        service = build(tmp_path, **options)
        served.append(Served(service, nats_url))
        # The tests check who answered (``by``) against the in-process caller,
        # the anonymous principal: the client's token names the same id.
        return served[-1].remote(ANONYMOUS_PRINCIPAL.id)

    monkeypatch.setattr(in_process, "build", remote_build)
    yield
    for each in served:
        each.stop()


# -- follow ------------------------------------------------------------------------------


@pytest.fixture
def served(nats_url, tmp_path):
    service = build(tmp_path)
    service.start_runner("engine-1")
    served = Served(service, nats_url)
    yield served
    served.stop()
    service.stop_runner()


def _read_all(stream, until, timeout: float = 15.0) -> list:
    """Events of ``stream`` until ``until(event)`` is true (that event included)."""
    got = []
    while True:
        event = wait_for(lambda: stream.read(timeout=0.2), timeout, "an event")
        got.append(event)
        if until(event):
            return got


def _seqs(events_) -> list[int]:
    return [e.seq for e in events_]


def test_a_follow_from_a_seq_in_the_middle_of_a_turn_reaches_its_end(served):
    remote = served.remote()
    session = remote.start(workspace_id="ws-1", profile_id="fake")
    wait_state(served.service, session.id, "idle")
    turn = remote.prompt(session.id, "text permission")
    request = wait_request(served.service, session.id, EventKind.PERMISSION)
    middle = request.seq - 1  # the turn has events before and after it
    with remote.stream(session.id, after_seq=middle) as stream:
        first = stream.read(timeout=10)
        assert first is not None and first.seq == middle + 1
        remote.answer(session.id, request.data["request_id"], Answer(option_id="allow"))
        rest = _read_all(
            stream,
            lambda e: e.kind == EventKind.TURN_END and e.data["turn_id"] == turn,
        )
    got = [first, *rest]
    stored = [e for e in events(served.service, session.id) if e.seq > middle]
    assert _seqs(got) == _seqs(stored[: len(got)])
    assert _seqs(got) == list(range(middle + 1, middle + 1 + len(got)))
    assert got[-1].data["stop_reason"] == "end_turn"


def test_a_follow_opens_again_after_the_engine_drains_with_no_gap_and_no_duplicate(
    served, nats_url
):
    remote = served.remote()
    session = remote.start(workspace_id="ws-1", profile_id="fake")
    wait_state(served.service, session.id, "idle")
    turn = remote.prompt(session.id, "permission")
    request = wait_request(served.service, session.id, EventKind.PERMISSION)
    stream = remote.stream(session.id, after_seq=2)
    try:
        before = _read_all(stream, lambda e: e.seq == request.seq)
        # A deploy: the engine stops taking calls and drains; its follows end.
        # The next engine serves the same sessions.
        served.run(served.primary.stop_accepting())
        successor = Served(served.service, nats_url)
        try:
            remote.answer(
                session.id, request.data["request_id"], Answer(option_id="allow")
            )
            after = _read_all(
                stream,
                lambda e: e.kind == EventKind.TURN_END and e.data["turn_id"] == turn,
            )
            closed = remote.close(session.id)
            assert closed.state.value == "closed"
            tail = _read_all(
                stream,
                lambda e: e.kind == EventKind.STATUS and e.data["state"] == "closed",
            )
            assert stream.read(timeout=5) is None and stream.ended
        finally:
            successor.stop()
    finally:
        stream.close()
    got = before + after + tail
    assert _seqs(got) == list(range(3, 3 + len(got)))
    assert _seqs(got) == _seqs(events(served.service, session.id)[2:])


def test_a_follow_of_a_closed_session_gives_its_events_then_ends(served):
    remote = served.remote()
    session = remote.start(workspace_id="ws-1", profile_id="fake", prompt="text")
    wait_state(served.service, session.id, "idle")
    remote.close(session.id)
    with remote.stream(session.id) as stream:
        got = list(stream)
    assert _seqs(got) == _seqs(events(served.service, session.id))
    assert got[-1].data["state"] == "closed"


def test_a_follow_of_an_unknown_session_is_refused_at_once(served):
    remote = served.remote()
    with pytest.raises(SessionNotFoundError):
        remote.stream("nope")


def test_a_start_in_another_workspace_than_the_calls_container_is_refused(served):
    from dataclasses import replace

    from naas_abi_core.engine.call_context import (
        current_call_context,
        use_call_context,
    )
    from naas_abi_core.services.agent_session.tests.nats_support import (
        workspace_container,
    )

    client = served.client()
    in_ws_2 = replace(current_call_context(), container=workspace_container("ws-2"))
    with use_call_context(in_ws_2):
        with pytest.raises(InvalidContentError):
            client.start(workspace_id="ws-1", profile_id="fake")
        # An empty workspace id is the container's.
        session = client.start(workspace_id="", profile_id="fake")
        assert session.workspace_id == "ws-2"
    with pytest.raises(InvalidContentError):
        client.start(workspace_id="ws-1", profile_id="fake")  # no container


def test_no_engine_serves(nats_url):
    client = AgentSessionSecondaryAdapterNATSClient(
        nats_url, TEST_TOKENS.source("api"), timeout_seconds=2
    )
    try:
        with pytest.raises(ServiceNotRunningError):
            client.get("s-1")
    finally:
        client.close_connection()


# -- follow: failures, backpressure, threads -------------------------------------------


def _idle(served):
    remote = served.remote()
    session = remote.start(workspace_id="ws-1", profile_id="fake")
    wait_state(served.service, session.id, "idle")
    return remote, session


def _count_opens(served, monkeypatch) -> list[int]:
    """Each follow ``open`` checks ``ReadEvents`` with ``events(limit=1)``."""
    opens = [0]
    events_ = served.service.events

    def counted(session_id, **options):
        if options.get("limit") == 1:
            opens[0] += 1
        return events_(session_id, **options)

    monkeypatch.setattr(served.service, "events", counted)
    return opens


def test_a_follow_that_fails_after_its_open_backs_off_then_gives_up(
    served, monkeypatch
):
    _, session = _idle(served)
    client = served.client(reconnect_seconds=1.0)
    opens = _count_opens(served, monkeypatch)

    def broken(*args, **kwargs):
        raise RuntimeError("the store is down")

    monkeypatch.setattr(served.service, "stream", broken)
    started_at = time.monotonic()
    with client.stream(session.id) as stream, pytest.raises(ServiceNotRunningError):
        wait_for(lambda: stream.read(timeout=0.2), 10, "the end")
    assert 1.0 <= time.monotonic() - started_at < 6
    # Backoff (0.05 s, doubled): a few opens in a second, not one per read.
    assert 2 <= opens[0] <= 8, opens


def test_a_frame_the_client_cannot_read_is_raised_not_retried(served, monkeypatch):
    import naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient as module

    remote, session = _idle(served)
    opens = _count_opens(served, monkeypatch)

    def unreadable(raw):
        raise ValueError("'brand_new' is not a valid EventKind")

    monkeypatch.setattr(module, "pb_to_event", unreadable)
    with (
        remote.stream(session.id) as stream,
        pytest.raises(module.FollowUnreadableError),
    ):
        wait_for(lambda: stream.read(timeout=0.2), 10, "the error")
    assert opens[0] == 1


def test_a_slow_reader_holds_a_bounded_buffer(served, monkeypatch):
    import naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient as module

    monkeypatch.setattr(module, "FOLLOW_BUFFER", 3)
    remote = served.remote()
    session = remote.start(workspace_id="ws-1", profile_id="fake", prompt="text tool")
    wait_state(served.service, session.id, "idle")
    total = served.service.get(session.id).last_seq
    assert total > 6
    with remote.stream(session.id) as stream:
        time.sleep(0.5)  # nobody reads
        assert stream._follower.items.qsize() <= 3
        got = [stream.read(timeout=5) for _ in range(total)]
    assert [e.seq for e in got] == list(range(1, total + 1))


def test_a_stream_dropped_without_close_stops_its_thread(served):
    import gc

    remote, session = _idle(served)
    stream = remote.stream(session.id)
    left = stream._follower.left
    del stream
    gc.collect()
    assert left.is_set()


def test_idle_follows_hold_no_worker_of_the_default_pool(served):
    """Tens of idle follows: a ``to_thread`` call on the engine's loop still
    runs at once."""
    import asyncio

    remote, session = _idle(served)
    other = served.client("other")
    streams = [remote.stream(session.id) for _ in range(20)]
    streams += [other.stream(session.id) for _ in range(20)]
    try:
        for stream in streams:  # each has its stored events: all opened
            assert stream.read(timeout=10) is not None
        time.sleep(0.5)

        async def quick() -> float:
            began = asyncio.get_running_loop().time()
            for _ in range(5):
                await asyncio.to_thread(lambda: None)
            return asyncio.get_running_loop().time() - began

        assert served.run(quick()) < 0.5
    finally:
        for stream in streams:
            stream.close()


def test_bad_answer_content_and_negative_limits_are_refused_or_bounded(served):
    from naas_abi_proto.agent_session.v1 import agent_session_pb2 as pb

    _, session = _idle(served)
    client = served.client()
    for content in (b"not json", b"[1, 2]"):
        with pytest.raises(InvalidContentError):
            client._rpc.call(
                "answer",
                pb.AnswerRequest(
                    session_id=session.id, request_id="r", content=content
                ),
                pb.AnswerResponse,
                session.id,
            )
    assert len(client.events(session.id, limit=-1)) == 1
    assert len(client.list(limit=-5).items) == 1


# -- follow: round 2 ---------------------------------------------------------------------


def _client_module():
    import naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient as module

    return module


def test_failures_of_separate_outages_never_give_up():
    """Failures at 0, 40 and 75 s with reconnect_seconds=60 (fake clock): each
    transfer between them stayed up, so no outage lasted 60 s."""
    module = _client_module()
    now = [0.0]
    outage = module._Outage(60, clock=lambda: now[0])
    assert outage.transfer_ended(got=0, up_seconds=0.1, failed=True) == 0.05
    for at, up in ((40.0, 39.9), (75.0, 35.0)):
        now[0] = at
        assert outage.transfer_ended(got=0, up_seconds=up, failed=True) == 0.05
    # One outage: a short empty end is a failure of it too, then give up.
    now[0] = 100.0
    assert outage.transfer_ended(got=0, up_seconds=0.01, failed=False) == 0.1
    now[0] = 135.0
    with pytest.raises(module._GiveUp):
        outage.failed()


def test_close_from_another_thread_ends_a_blocked_iteration(served):
    import threading

    remote, session = _idle(served)
    stream = remote.stream(session.id)
    seen: list = []
    done = threading.Event()

    def iterate():
        for event in stream:  # read() with no timeout
            seen.append(event.seq)
        done.set()

    threading.Thread(target=iterate, daemon=True).start()
    wait_for(lambda: len(seen) == len(events(served.service, session.id)))
    time.sleep(0.3)  # blocked on an idle session
    stream.close()
    assert done.wait(5), "the iteration did not end"


def test_next_seq_is_the_readers_not_the_buffers(served):
    remote = served.remote()
    session = remote.start(workspace_id="ws-1", profile_id="fake", prompt="text tool")
    wait_state(served.service, session.id, "idle")
    with remote.stream(session.id) as stream:
        first = stream.read(timeout=5)
        wait_for(lambda: stream._follower.items.qsize() > 2, what="a buffer")
        assert first.seq == 1 and stream.next_seq == 2


def test_the_events_before_an_unreadable_one_are_given_first(served, monkeypatch):
    module = _client_module()
    remote, session = _idle(served)
    real = module.pb_to_event

    def third_unreadable(raw):
        if raw.seq == 3:
            raise ValueError("'brand_new' is not a valid EventKind")
        return real(raw)

    monkeypatch.setattr(module, "pb_to_event", third_unreadable)
    with remote.stream(session.id) as stream:
        got = [stream.read(timeout=5).seq, stream.read(timeout=5).seq]
        with pytest.raises(module.FollowUnreadableError):
            stream.read(timeout=5)
    assert got == [1, 2]


class _Transfer:
    def __init__(self, frames=()):
        self.frames, self.exits = frames, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.exits.append(exc)
        return False


def test_a_thread_that_cannot_start_closes_the_first_transfer(monkeypatch):
    import threading

    module = _client_module()
    transfer = _Transfer()
    rpc = module._AgentSessionRPC("nats://127.0.0.1:1", TEST_TOKENS.source("api"))
    monkeypatch.setattr(
        rpc, "open_follow", lambda *a: (transfer, iter(()), time.monotonic())
    )

    def no_thread(self):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", no_thread)
    with pytest.raises(RuntimeError, match="new thread"):
        module.FollowStream(rpc, "s-1", 0, 60)
    assert transfer.exits == [(None, None, None)]


def test_a_failed_transfer_is_closed_with_its_failure():
    module = _client_module()
    transfer = _Transfer()

    def frames():
        raise ConnectionError("dropped")
        yield b""  # a generator

    follower = module._Follower(None, "s-1", 0, 60)
    got, failure = follower.read((transfer, frames(), time.monotonic()))
    assert got == 0 and isinstance(failure, ConnectionError)
    ((kind, value, _tb),) = transfer.exits
    assert kind is ConnectionError and value is failure
