import asyncio
import time
from threading import Event as ThreadingEvent
from threading import Thread
from unittest.mock import AsyncMock

import nats
import pytest
from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import StaticTokenSource
from naas_abi_core.engine.nats_test_tokens import OTHER_TOKENS, TEST_TOKENS
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.proto.source_control.v1 import source_control_pb2
from naas_abi_core.services.source_control.adapters.primary.source_control__primary_adapter__NATS import (
    SourceControlPrimaryAdapterNATS,
)
from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    CONFLICT_READ_BUDGET,
    MERGE_CHECKING_WAITS,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
    AS_PERSON_TIMEOUT_SECONDS,
    MERGE_TIMEOUT_SECONDS,
    SourceControlSecondaryAdapterNATSClient,
    _raise_for_error,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    AccessDeniedError,
    BranchNameConflictError,
    BranchNotFoundError,
    MergeBlockedError,
    MergeConflictError,
    ProposalNotFoundError,
    RepoNotFoundError,
    ValidationError,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    GenericSourceControlSecondaryAdapterTest,
)

JWT_SECRET = TEST_TOKENS.verifier


# ---------------------------------------------------------------------------
# Construction is lazy -- no network I/O until a method is actually called.
# ---------------------------------------------------------------------------


def test_init_is_lazy(monkeypatch):
    connect = AsyncMock()
    monkeypatch.setattr(nats, "connect", connect)
    SourceControlSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    connect.assert_not_called()


def test_close_without_connecting_is_a_noop():
    client = SourceControlSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    client.close()  # must not raise, must not connect


def test_context_manager_calls_close():
    closed = []
    client = SourceControlSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    client.close = lambda: closed.append(True)  # type: ignore[method-assign]

    with client:
        pass

    assert closed == [True]


# ---------------------------------------------------------------------------
# Error-code -> exception mapping. Must stay exactly symmetric with how
# SourceControlPrimaryAdapterNATS encodes CallError.code.
# ---------------------------------------------------------------------------


def test_raise_for_error_maps_repo_not_found():
    with pytest.raises(RepoNotFoundError):
        _raise_for_error(common_pb2.CallError(code="REPO_NOT_FOUND", message="x"))


def test_raise_for_error_maps_branch_not_found():
    with pytest.raises(BranchNotFoundError):
        _raise_for_error(common_pb2.CallError(code="BRANCH_NOT_FOUND", message="x"))


def test_raise_for_error_maps_proposal_not_found():
    with pytest.raises(ProposalNotFoundError):
        _raise_for_error(common_pb2.CallError(code="PROPOSAL_NOT_FOUND", message="x"))


def test_raise_for_error_maps_branch_name_conflict():
    with pytest.raises(BranchNameConflictError):
        _raise_for_error(common_pb2.CallError(code="BRANCH_NAME_CONFLICT", message="x"))


@pytest.mark.parametrize("default", [10.0, 60.0])
def test_merge_has_a_deadline_for_the_forge_waits(monkeypatch, default):
    # The Forgejo adapter waits while Forgejo checks the pull request, then
    # reads its trees: a merge gets MERGE_TIMEOUT_SECONDS, or the client's
    # own deadline when it is longer. The other calls keep the default.
    client = SourceControlSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api"), timeout_seconds=default
    )
    seen: list[tuple[str, float | None, int]] = []

    def call(subject, request, response_cls, **kwargs):
        seen.append(
            (subject, kwargs.get("timeout_seconds"), request.context.timeout_ms)
        )
        if response_cls is source_control_pb2.MergeResponse:
            return response_cls(
                merge_result=source_control_pb2.MergeResult(merged=True)
            )
        return response_cls(proposal=source_control_pb2.Proposal(number=1))

    monkeypatch.setattr(client, "_call", call)
    assert client.merge(repo_id="alice/proj", number=1, head_sha="h").merged
    client.get_proposal(repo_id="alice/proj", number=1)
    deadline = max(default, MERGE_TIMEOUT_SECONDS)
    assert MERGE_TIMEOUT_SECONDS > sum(MERGE_CHECKING_WAITS) + CONFLICT_READ_BUDGET
    assert seen[0][1:] == (deadline, int(deadline * 1000))
    assert seen[1][1:] == (None, int(default * 1000))


@pytest.mark.parametrize("default", [10.0, 60.0])
def test_what_reads_the_person_first_has_a_longer_deadline(monkeypatch, default):
    # Opening a proposal, or a review, is several calls of the forge in the owning
    # service: a caller that gives up after the first ones does not know the end.
    client = SourceControlSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api"), timeout_seconds=default
    )
    seen: list[tuple[float | None, int]] = []

    def call(subject, request, response_cls, **kwargs):
        seen.append((kwargs.get("timeout_seconds"), request.context.timeout_ms))
        return response_cls()

    monkeypatch.setattr(client, "_call", call)
    client.create_proposal(
        repo_id="alice/proj",
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )
    client.submit_review(repo_id="alice/proj", number=1, event="approve")
    deadline = max(default, AS_PERSON_TIMEOUT_SECONDS)
    assert seen == [(deadline, int(deadline * 1000))] * 2


def test_raise_for_error_maps_merge_conflict():
    with pytest.raises(MergeConflictError):
        _raise_for_error(common_pb2.CallError(code="MERGE_CONFLICT", message="x"))


def test_raise_for_error_maps_merge_blocked():
    with pytest.raises(MergeBlockedError):
        _raise_for_error(common_pb2.CallError(code="MERGE_BLOCKED", message="x"))


def test_raise_for_error_maps_proposal_head_changed():
    from naas_abi_core.services.source_control.SourceControlPorts import (
        ProposalHeadChangedError,
    )

    with pytest.raises(ProposalHeadChangedError) as caught:
        _raise_for_error(
            common_pb2.CallError(code="PROPOSAL_HEAD_CHANGED", message="x", status=409)
        )
    assert caught.value.status == 409


def test_raise_for_error_maps_proposal_merged():
    from naas_abi_core.services.source_control.SourceControlPorts import (
        ProposalMergedError,
    )

    with pytest.raises(ProposalMergedError):
        _raise_for_error(common_pb2.CallError(code="PROPOSAL_MERGED", message="x"))


def test_raise_for_error_maps_access_denied():
    with pytest.raises(AccessDeniedError):
        _raise_for_error(common_pb2.CallError(code="ACCESS_DENIED", message="x"))


def test_raise_for_error_maps_validation_error():
    with pytest.raises(ValidationError):
        _raise_for_error(common_pb2.CallError(code="VALIDATION_ERROR", message="x"))


def test_raise_for_error_maps_unimplemented_to_not_implemented():
    with pytest.raises(NotImplementedError, match="not here"):
        _raise_for_error(common_pb2.CallError(code="UNIMPLEMENTED", message="not here"))


def test_raise_for_error_maps_unknown_code_to_runtime_error():
    with pytest.raises(RuntimeError, match="INTERNAL"):
        _raise_for_error(common_pb2.CallError(code="INTERNAL", message="boom"))


def test_raise_for_error_maps_unauthenticated_to_runtime_error():
    with pytest.raises(RuntimeError, match="UNAUTHENTICATED"):
        _raise_for_error(
            common_pb2.CallError(code="UNAUTHENTICATED", message="no token")
        )


def test_raise_for_error_carries_status_when_present():
    with pytest.raises(RepoNotFoundError) as exc_info:
        _raise_for_error(
            common_pb2.CallError(code="REPO_NOT_FOUND", message="x", status=404)
        )
    assert exc_info.value.status == 404


def test_raise_for_error_leaves_status_none_when_absent():
    with pytest.raises(RepoNotFoundError) as exc_info:
        _raise_for_error(common_pb2.CallError(code="REPO_NOT_FOUND", message="x"))
    assert exc_info.value.status is None


# ---------------------------------------------------------------------------
# Token issuance: issued once, reused, reissued only close to expiry.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Real round trip: a live NATS container, a real SourceControlPrimaryAdapterNATS
# wrapping a real InMemoryAdapter, and the client talking to it over the
# wire. Skips cleanly when Docker/testcontainers is unavailable.
# ---------------------------------------------------------------------------


class _PrimaryAdapterServer:
    """Runs SourceControlPrimaryAdapterNATS on its own background event loop
    for as long as a test needs it -- the server-side mirror of the client's
    own background loop, since nats-py has no synchronous API on either
    side."""

    def __init__(self, nats_url: str, verifier, wrapped_adapter) -> None:
        self._nats_url = nats_url
        self._verifier = verifier
        self._wrapped_adapter = wrapped_adapter
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: Thread | None = None
        self._nc: nats.NATS | None = None
        self._primary: SourceControlPrimaryAdapterNATS | None = None

    def start(self) -> None:
        ready = ThreadingEvent()
        errors: list[BaseException] = []

        def _run() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            try:
                loop.run_until_complete(self._start_async())
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                ready.set()
            if not errors:
                loop.run_forever()
            loop.close()

        thread = Thread(
            target=_run, daemon=True, name="source-control-nats-primary-test-loop"
        )
        thread.start()
        ready.wait(timeout=15)
        self._thread = thread
        if errors:
            raise errors[0]

    async def _start_async(self) -> None:
        self._nc = await nats.connect(self._nats_url)
        self._primary = SourceControlPrimaryAdapterNATS(
            self._wrapped_adapter, self._verifier
        )
        await self._primary.start(self._nc)

    def stop(self) -> None:
        loop = self._loop
        if loop is None:
            return
        try:
            future = asyncio.run_coroutine_threadsafe(self._stop_async(), loop)
            future.result(timeout=5.0)
        except Exception as exc:  # noqa: BLE001
            # Best-effort teardown of a test-only harness -- the loop gets
            # stopped and the thread joined regardless, right below.
            logger.debug(f"test harness: error stopping NATS test server: {exc}")
        loop.call_soon_threadsafe(loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    async def _stop_async(self) -> None:
        if self._primary is not None:
            await self._primary.stop()
        if self._nc is not None:
            await self._nc.close()


@pytest.fixture(scope="session")
def nats_url():
    try:
        # Imported here, not at module level: testcontainers is a dev-only
        # dependency, absent from environments that don't run
        # `uv sync --all-extras` for this package -- see the identical
        # pattern in NATSJetStreamAdapter_test.py / ObjectStorageSecondaryAdapterNATSClient_test.py.
        from testcontainers.core.container import DockerContainer

        with DockerContainer("nats:2.14.7-alpine").with_exposed_ports(
            4222
        ) as container:
            host = container.get_container_host_ip()
            port = container.get_exposed_port(4222)
            url = f"nats://{host}:{port}"

            deadline = time.time() + 30
            last_exc: Exception | None = None

            async def _probe() -> None:
                nc = await nats.connect(url, connect_timeout=2)
                await nc.close()

            while time.time() < deadline:
                try:
                    asyncio.run(_probe())
                    break
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    time.sleep(0.5)
            else:
                pytest.fail(f"NATS container did not become ready in time: {last_exc}")

            yield url
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Docker/Testcontainers unavailable: {exc}")


@pytest.mark.integration
class TestSourceControlSecondaryAdapterNATSClient(
    GenericSourceControlSecondaryAdapterTest
):
    """Round-trips the shared adapter contract through a real primary adapter
    (wrapping a real InMemoryAdapter) and the real client, over a live NATS
    server."""

    @pytest.fixture
    def adapter_class(self):
        return SourceControlSecondaryAdapterNATSClient

    @pytest.fixture
    def client(self, nats_url):
        wrapped = InMemoryAdapter()
        server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
        server.start()

        client = SourceControlSecondaryAdapterNATSClient(
            nats_url=nats_url,
            credentials=TEST_TOKENS.source("api"),
            timeout_seconds=10.0,
        )
        yield client
        client.close()
        server.stop()

    @pytest.fixture
    def adapter(self, client):
        return client

    @pytest.fixture
    def scratch_repo(self, client):
        repo = client.ensure_repo(owner="landing", name="scratch")
        return f"{repo.owner}/{repo.name}"

    def test_ensure_repo_and_list_repos_round_trip(self, client):
        repo = client.ensure_repo(owner="alice", name="proj")
        assert repo.owner == "alice"
        assert repo.name == "proj"
        assert any(r.id == repo.id for r in client.list_repos())

    def test_proposal_and_merge_round_trip(self, client):
        client.ensure_repo(owner="alice", name="proj")
        client.create_branch(repo_id="alice/proj", name="feature", from_ref="main")
        proposal = client.create_proposal(
            repo_id="alice/proj",
            title="t",
            body="b",
            source_branch="feature",
            target_branch="main",
        )
        assert proposal.number == 1
        result = client.merge(repo_id="alice/proj", number=1)
        assert result.merged is True

    def test_repo_not_found_surfaces_as_repo_not_found_error(self, client):
        with pytest.raises(RepoNotFoundError):
            client.list_branches(repo_id="nope/nope")


@pytest.mark.integration
def test_wrong_secret_surfaces_as_runtime_error(nats_url):
    wrapped = InMemoryAdapter()
    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
    server.start()
    client = SourceControlSecondaryAdapterNATSClient(
        nats_url=nats_url,
        credentials=OTHER_TOKENS.source("api"),
        timeout_seconds=5.0,
    )
    try:
        with pytest.raises(RuntimeError, match="UNAUTHENTICATED"):
            client.list_repos()
    finally:
        client.close()
        server.stop()


def test_the_client_presents_its_credentials_token():
    client = SourceControlSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", StaticTokenSource("token-1", "api")
    )
    assert client._current_token() == "token-1"
