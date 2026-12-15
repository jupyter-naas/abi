"""A person's files: ``add_file`` writes one into the session's paste folder
and gives its ``resource_link``; a next prompt links to it and the agent reads
it. Only the owner adds a file, to a session that is not final; ``close``
removes the folder."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import threading
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urlparse

import pytest

from naas_abi_core.engine.call_context import use_call_context
from naas_abi_core.services.agent_session import AgentSessionRunner as runner_module
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    FileReadError,
    FileTarget,
    FileTooBigError,
    FileWriteError,
    InvalidContentError,
    SandboxFile,
    ServiceNotRunningError,
    Session,
    SessionClosedError,
    SessionNotFoundError,
    SessionSandbox,
    SessionSandboxes,
    SessionState,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionFileAdded,
    AgentSessionFileRead,
)
from naas_abi_core.services.agent_session.tests.nats_support import Served
from naas_abi_core.services.agent_session.tests.support import (
    build,
    of_kind,
    wait_state,
    wait_turn_end,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.names import anywhere
from naas_abi_core.services.iam.roles import PLATFORM_ADMIN
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    nats_server,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement

T0 = datetime(2026, 12, 7, 10, 30, 5, tzinfo=UTC)


def _transport(tmp_path: Path, cls: type = AgentTransportInMemoryAdapter):
    return cls(state_root=str(tmp_path / "agents"), files_root=str(tmp_path / "files"))


@pytest.fixture
def service(tmp_path: Path):
    service = build(tmp_path, transport=_transport(tmp_path))
    service.start_runner("engine-1")
    yield service
    service.stop_runner()


def _idle(service) -> Session:
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    return session


def _path(link: dict) -> Path:
    return Path(unquote(urlparse(link["uri"]).path))


def _said(service, session_id: str, turn: str) -> str:
    wait_turn_end(service, session_id, turn)
    return "".join(
        e.data["text"]
        for e in of_kind(service, session_id, EventKind.TEXT)
        if e.turn_id == turn
    )


def test_a_file_is_written_and_the_agent_reads_it_from_its_link(service):
    session = _idle(service)
    data = os.urandom(300_000)
    link = service.add_file(
        session.id,
        name="My Report (final).pdf",
        content_type="application/pdf",
        data=data,
    )
    assert link["type"] == "resource_link" and link["uri"].startswith("file:///")
    assert link["name"] == "My-Report--final-.pdf"
    assert link["mimeType"] == "application/pdf" and link["size"] == len(data)
    path = _path(link)
    assert path.read_bytes() == data and path.stat().st_mode & 0o777 == 0o600
    folder = service.transport.paste_folder(service.runner.file_target(session))
    assert path.parent.parent == Path(folder)
    turn = service.prompt(session.id, [{"type": "text", "text": "files"}, link])
    sha = hashlib.sha256(data).hexdigest()
    assert _said(service, session.id, turn) == f"{link['name']} {len(data)} {sha}"
    # The user message keeps the link as it was given.
    message = of_kind(service, session.id, EventKind.USER_MESSAGE)[-1]
    assert message.data["content"][1] == link


def test_a_file_streamed_in_pieces_and_an_image_named_by_its_time(tmp_path):
    clock = FakeClock(T0)
    service = build(tmp_path, transport=_transport(tmp_path), clock=clock)
    service.start_runner("engine-1")
    try:
        session = _idle(service)
        pieces = [b"a" * 1000, b"", b"b" * 24]
        link = service.add_file(
            session.id,
            name="Screenshot 1.PNG",
            content_type="image/png",
            data=iter(pieces),
        )
        assert link["name"] == "pasted-20261207-103005.png"
        assert link["size"] == 1024 and _path(link).read_bytes() == b"".join(pieces)
    finally:
        service.stop_runner()


def test_a_prompt_of_links_only_is_valid(service):
    session = _idle(service)
    links = [
        service.add_file(
            session.id, name=f"n{i}.txt", content_type="text/plain", data=b"x"
        )
        for i in range(2)
    ]
    turn = service.prompt(session.id, links)
    wait_turn_end(service, session.id, turn)
    message = of_kind(service, session.id, EventKind.USER_MESSAGE)[-1]
    assert message.data["content"] == links


def test_a_link_must_point_at_a_file_of_the_session(service):
    session, other = _idle(service), _idle(service)
    link = service.add_file(
        session.id, name="a.txt", content_type="text/plain", data=b"a"
    )
    theirs = service.add_file(
        other.id, name="a.txt", content_type="text/plain", data=b"b"
    )
    folder = service.transport.paste_folder(service.runner.file_target(session))
    bad = [
        theirs,
        {**link, "uri": "file:///etc/passwd", "name": "passwd"},
        {**link, "uri": f"file://{folder}/0123456789ab/../../x", "name": "x"},
        {**link, "uri": f"file://{folder}/not-an-id/a.txt"},
        {**link, "uri": link["uri"].replace("file://", "https://host")},
        {**link, "name": "b.txt"},
        {**link, "size": service.max_file_bytes + 1},
        {**link, "size": "1"},
        {**link, "mimeType": "not a type"},
        {**link, "text": "extra"},
        {"type": "image", "data": "", "mimeType": "image/png"},
        {"type": "resource", "resource": {"uri": link["uri"], "text": "x"}},
    ]
    for block in bad:
        with pytest.raises(InvalidContentError):
            service.prompt(session.id, [{"type": "text", "text": "files"}, block])
    too_many = [
        service.add_file(session.id, name=f"f{i}.txt", content_type=None, data=b"f")
        for i in range(service.max_prompt_files + 1)
    ]
    with pytest.raises(InvalidContentError):
        service.prompt(session.id, too_many)
    # A start takes text only: a session has no file before it starts.
    with pytest.raises(InvalidContentError):
        service.start(workspace_id="ws-1", profile_id="fake", prompt=[link])
    assert not of_kind(service, session.id, EventKind.USER_MESSAGE)


def test_a_file_over_the_limit_is_refused_and_nothing_stays(tmp_path):
    settings = RunnerSettings(idle_check_seconds=0, max_file_bytes=1000)
    service = build(tmp_path, transport=_transport(tmp_path), settings=settings)
    service.start_runner("engine-1")
    emitted: list[object] = []
    try:
        session = _idle(service)
        service._emit = emitted.append  # type: ignore[method-assign]
        with pytest.raises(FileTooBigError):
            service.add_file(session.id, name="a", content_type=None, data=b"x" * 1001)
        with pytest.raises(FileTooBigError):
            service.authorize_add_file(session.id, 1001)
        with pytest.raises(FileTooBigError):  # no size given: counted as it comes
            service.add_file(
                session.id, name="a", content_type=None, data=iter([b"x" * 600] * 2)
            )
        folder = Path(
            service.transport.paste_folder(service.runner.file_target(session))
        )
        assert not folder.exists() or list(folder.iterdir()) == []
        assert emitted == []
        service.authorize_add_file(session.id, 1000)
        assert (
            service.add_file(session.id, name="a", content_type=None, data=b"x" * 1000)[
                "size"
            ]
            == 1000
        )
    finally:
        service.stop_runner()


def test_the_audit_event_has_the_name_and_the_size_only(service):
    session = _idle(service)
    emitted: list[object] = []
    service._emit = emitted.append  # type: ignore[method-assign]
    service.add_file(
        session.id, name="notes.md", content_type="text/markdown", data=b"secret words"
    )
    (event,) = emitted
    assert isinstance(event, AgentSessionFileAdded)
    assert event.session_id == session.id
    assert event.file_name == "notes.md" and event.size == 12
    assert "secret words" not in repr(event)


def test_states_closed_and_failed_are_refused_and_stopped_works(tmp_path):
    clock = FakeClock()
    service = build(
        tmp_path,
        transport=_transport(tmp_path),
        clock=clock,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    service.start_runner("engine-1")
    try:
        session = _idle(service)
        clock.advance(61)
        service.runner.check_idle()
        assert service.get(session.id).state == SessionState.STOPPED
        link = service.add_file(session.id, name="a.txt", content_type=None, data=b"a")
        # No agent starts for a file.
        assert not service.runner.is_live(session.id)
        assert service.get(session.id).state == SessionState.STOPPED
        assert _path(link).read_bytes() == b"a"
        service.close(session.id)
        for call in (
            lambda: service.add_file(
                session.id, name="b", content_type=None, data=b"b"
            ),
            lambda: service.authorize_add_file(session.id, 1),
        ):
            with pytest.raises(SessionClosedError):
                call()
        failed = service.store.create_session(
            replace(service.get(session.id), id="s-failed", state=SessionState.FAILED)
        )
        with pytest.raises(SessionClosedError):
            service.add_file(failed.id, name="b", content_type=None, data=b"b")
        with pytest.raises(SessionNotFoundError):
            service.add_file("s-none", name="b", content_type=None, data=b"b")
    finally:
        service.stop_runner()


def test_a_session_on_an_enrolled_machine_takes_no_file(service):
    session = _idle(service)
    on_machine = service.store.create_session(
        replace(service.get(session.id), id="s-machine", machine_id="m-1")
    )
    with pytest.raises(InvalidContentError):
        service.add_file(on_machine.id, name="a", content_type=None, data=b"a")


def test_close_removes_the_paste_folder(service):
    session = _idle(service)
    link = service.add_file(session.id, name="a.txt", content_type=None, data=b"a")
    folder = _path(link).parent.parent
    assert folder.is_dir()
    service.close(session.id)
    assert not folder.exists()


class _RemoveFails(AgentTransportInMemoryAdapter):
    async def remove_files(self, target: FileTarget) -> None:
        raise OSError("the sandbox is gone")


def test_a_removal_that_fails_does_not_stop_the_close(tmp_path, monkeypatch):
    warnings: list[str] = []
    monkeypatch.setattr(runner_module.logger, "warning", warnings.append)
    service = build(tmp_path, transport=_transport(tmp_path, _RemoveFails))
    service.start_runner("engine-1")
    try:
        session = _idle(service)
        service.add_file(session.id, name="a.txt", content_type=None, data=b"a")
        assert service.close(session.id).state == SessionState.CLOSED
        assert any("pasted files were not removed (OSError)" in w for w in warnings)
        assert not any("the sandbox is gone" in w for w in warnings)
    finally:
        service.stop_runner()


def test_add_file_without_the_runner_is_unavailable(tmp_path):
    service = build(tmp_path, transport=_transport(tmp_path))
    service.start_runner("engine-1")
    session = _idle(service)
    service.stop_runner()
    with pytest.raises(ServiceNotRunningError):
        service.add_file(session.id, name="a", content_type=None, data=b"a")


# -- authorization ----------------------------------------------------------------------


@pytest.fixture
def world(tmp_path):
    iam = contract_iam()
    h = IAMHarness(iam)
    service = wire(build(tmp_path, transport=_transport(tmp_path)), iam)
    service.start_runner("engine-1")
    yield service, h
    service.stop_runner()


def _grant(h: IAMHarness, principal_id: str, actions: list[str]) -> None:
    h.grant(
        principal_id,
        statement(
            "Allow",
            actions,
            [
                *anywhere(f"agent_session:session/{principal_id}/*"),
                *anywhere("agent_session:profile/*"),
            ],
        ),
    )


def test_only_the_owner_with_add_file_adds_a_file(world):
    service, h = world
    alice, bob, carol, admin = (h.user(n) for n in ("alice", "bob", "carol", "root"))
    _grant(h, alice.id, ["agent_session:*"])
    _grant(h, bob.id, ["agent_session:*"])
    h.attach(PLATFORM_ADMIN, admin.id)
    with h.as_(actor="api", on_behalf_of=alice):
        session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")

    def add() -> dict:
        return service.add_file(session.id, name="a.txt", content_type=None, data=b"a")

    with h.as_(actor="api", on_behalf_of=bob):  # another user: not found
        with pytest.raises(SessionNotFoundError):
            add()
        with pytest.raises(SessionNotFoundError):
            service.authorize_add_file(session.id, 1)
    # A platform admin reads every session, and adds nothing.
    with h.as_(actor="api", on_behalf_of=admin), pytest.raises(PermissionDeniedError):
        add()
    with h.as_(actor="api", on_behalf_of=alice):
        link = add()
        assert _path(link).read_bytes() == b"a"
    # The owner with every action but AddFile.
    _grant(
        h,
        carol.id,
        [
            "agent_session:GetSession",
            "agent_session:StartSession",
            "agent_session:UseProfile",
            "agent_session:Prompt",
        ],
    )
    with h.as_(actor="api", on_behalf_of=carol):
        mine = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, mine.id, "idle")
    with h.as_(actor="api", on_behalf_of=carol):
        with pytest.raises(PermissionDeniedError):
            service.add_file(mine.id, name="a.txt", content_type=None, data=b"a")
        with pytest.raises(PermissionDeniedError):
            service.authorize_add_file(mine.id, 1)


# -- over NATS ------------------------------------------------------------------------


@pytest.fixture
def remote_world(tmp_path):
    """The service on its NATS primary, with IAM and a registered workspace."""
    with nats_server() as url:
        iam = contract_iam()
        h = IAMHarness(iam)
        iam._register_catalog(NEXUS)
        ws = h.register("ws-1")
        service = wire(build(tmp_path, transport=_transport(tmp_path)), iam)
        service.start_runner("engine-1")
        served = Served(service, url)
        try:
            yield served, h, ws
        finally:
            served.stop()
            service.stop_runner()


class _Pulled:
    """An upload that records whether any piece of it was read."""

    def __init__(self, data: bytes, piece: int = 1024 * 1024) -> None:
        self.data, self.piece, self.read = data, piece, 0

    def __iter__(self):
        for offset in range(0, len(self.data), self.piece):
            self.read += 1
            yield self.data[offset : offset + self.piece]


def test_over_nats_a_file_of_the_limit_is_written_and_one_more_byte_is_refused_at_open(
    remote_world,
):
    served, h, ws = remote_world
    client = served.client("api")
    alice, bob = h.user("alice"), h.user("bob")
    _grant(h, alice.id, ["agent_session:*"])
    _grant(h, bob.id, ["agent_session:*"])
    limit = served.service.max_file_bytes
    assert limit == 25 * 1024 * 1024
    with use_call_context(
        replace(h.context(actor="api", on_behalf_of=alice), container=ws)
    ):
        session = client.start(workspace_id="ws-1", profile_id="fake")
        wait_state(served.service, session.id, "idle")
        data = os.urandom(limit)
        link = client.add_file(
            session.id,
            name="big file.bin",
            content_type="application/octet-stream",
            data=_Pulled(data),
            size=limit,
        )
        assert link["type"] == "resource_link" and link["name"] == "big-file.bin"
        assert link["size"] == limit and link["mimeType"] == "application/octet-stream"
        assert (
            hashlib.sha256(_path(link).read_bytes()).digest()
            == hashlib.sha256(data).digest()
        )
        # The link goes back in a prompt, over NATS too.
        turn = client.prompt(session.id, [{"type": "text", "text": "files"}, link])
        said = _said(served.service, session.id, turn)
        assert said == f"big-file.bin {limit} {hashlib.sha256(data).hexdigest()}"
        too_big = _Pulled(data + b"x")
        with pytest.raises(FileTooBigError):
            client.add_file(
                session.id, name="b", content_type=None, data=too_big, size=limit + 1
            )
        assert too_big.read == 0  # refused at the open: no byte sent
        # A size that the upload does not keep is refused, and nothing stays.
        before = sorted(_path(link).parent.parent.iterdir())
        with pytest.raises(InvalidContentError):
            client.add_file(
                session.id, name="c", content_type=None, data=[b"abc"], size=2
            )
        assert sorted(_path(link).parent.parent.iterdir()) == before
    with use_call_context(
        replace(h.context(actor="api", on_behalf_of=bob), container=ws)
    ):
        theirs = _Pulled(b"x")
        with pytest.raises(SessionNotFoundError):
            client.add_file(
                session.id, name="d", content_type=None, data=theirs, size=1
            )
        assert theirs.read == 0


# -- a close during an upload, failures as FILE_WRITE_FAILED -------------------------------


class _Sandboxes(SessionSandboxes):
    """Sandboxes in a dictionary; ``ensure`` waits for ``gate`` and may fail."""

    def __init__(self) -> None:
        self.gate = threading.Event()
        self.gate.set()
        self.ensuring = threading.Event()
        self.fail: Exception | None = None
        self.made: list[str] = []
        self.deleted: list[str | None] = []

    def ensure(self, session: Session) -> SessionSandbox:
        self.ensuring.set()
        assert self.gate.wait(30)
        if self.fail is not None:
            raise self.fail
        environment = f"env-{session.id}"
        self.made.append(environment)
        return SessionSandbox(environment_id=environment, workdir="/sandbox")

    def delete(self, session: Session) -> None:
        self.deleted.append(session.environment_id)

    def sweep(self, keep) -> list[str]:
        return []


def _stopped(service, session_id: str = "s-stopped") -> Session:
    """A stored session with no agent and no sandbox yet: a file makes one."""
    session = _idle(service)
    return service.store.create_session(
        replace(
            service.get(session.id),
            id=session_id,
            state=SessionState.STOPPED,
            runner=None,
            current_turn_id=None,
            environment_id=None,
            last_seq=0,
            open_requests=(),
        )
    )


def _in_thread(call):
    outcome: dict[str, object] = {}

    def run() -> None:
        try:
            outcome["value"] = call()
        except BaseException as exc:  # noqa: BLE001 - the test reads it
            outcome["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


def test_a_close_while_the_sandbox_is_made_leaves_no_file_and_no_sandbox(tmp_path):
    sandboxes = _Sandboxes()
    transport = _transport(tmp_path)
    service = build(tmp_path, transport=transport, sandboxes=sandboxes)
    service.start_runner("engine-1")
    try:
        session = _stopped(service)
        sandboxes.gate.clear()
        sandboxes.ensuring.clear()
        thread, outcome = _in_thread(
            lambda: service.add_file(
                session.id, name="a.txt", content_type=None, data=b"a" * 1000
            )
        )
        assert sandboxes.ensuring.wait(10)
        assert service.close(session.id).state == SessionState.CLOSED
        sandboxes.gate.set()  # the sandbox is ready after the close
        thread.join(10)
        assert isinstance(outcome.get("error"), SessionClosedError)
        made = f"env-{session.id}"
        assert made in sandboxes.made
        assert made in sandboxes.deleted
        folder = Path(transport.paste_folder(service.runner.file_target(session)))
        assert not folder.exists() or not any(folder.rglob("*"))
        assert service.get(session.id).environment_id is None
    finally:
        service.stop_runner()


class _SlowWrite(AgentTransportInMemoryAdapter):
    """Writes a file only when ``gate`` opens."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.gate = threading.Event()
        self.gate.set()
        self.writing = threading.Event()

    async def put_file(self, target: FileTarget, *, name: str, chunks) -> str:
        self.writing.set()
        await asyncio.to_thread(self.gate.wait, 30)
        return await super().put_file(target, name=name, chunks=chunks)


def test_a_file_written_after_the_close_removed_the_folder_goes(tmp_path):
    transport = _transport(tmp_path, _SlowWrite)
    service = build(tmp_path, transport=transport)
    service.start_runner("engine-1")
    try:
        session = _idle(service)
        transport.gate.clear()
        thread, outcome = _in_thread(
            lambda: service.add_file(
                session.id, name="a.txt", content_type=None, data=b"a"
            )
        )
        assert transport.writing.wait(10)
        service.close(session.id)
        transport.gate.set()
        thread.join(10)
        assert isinstance(outcome.get("error"), SessionClosedError)
        folder = Path(transport.paste_folder(service.runner.file_target(session)))
        assert not folder.exists()
    finally:
        service.stop_runner()


def test_a_file_records_the_sandbox_it_made_on_its_session(tmp_path):
    sandboxes = _Sandboxes()
    service = build(tmp_path, transport=_transport(tmp_path), sandboxes=sandboxes)
    service.start_runner("engine-1")
    try:
        session = _stopped(service)
        service.add_file(session.id, name="a.txt", content_type=None, data=b"a")
        assert service.get(session.id).environment_id == f"env-{session.id}"
    finally:
        service.stop_runner()


class _RemoveHangs(AgentTransportInMemoryAdapter):
    async def remove_files(self, target: FileTarget) -> None:
        await asyncio.sleep(3600)


def test_a_removal_that_does_not_answer_stops_at_its_limit_and_the_sandbox_goes(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(runner_module, "REMOVE_FILES_TIMEOUT", 0.2)
    warnings: list[str] = []
    monkeypatch.setattr(runner_module.logger, "warning", warnings.append)
    sandboxes = _Sandboxes()
    service = build(
        tmp_path, transport=_transport(tmp_path, _RemoveHangs), sandboxes=sandboxes
    )
    service.start_runner("engine-1")
    try:
        session = _idle(service)
        assert service.close(session.id).state == SessionState.CLOSED
        assert f"env-{session.id}" in sandboxes.deleted
        assert any(
            "pasted files were not removed (TimeoutError)" in w for w in warnings
        )
    finally:
        service.stop_runner()


class _WriteFails(AgentTransportInMemoryAdapter):
    async def put_file(self, target: FileTarget, *, name: str, chunks) -> str:
        raise OSError("/var/secret/host-path is full")


def test_a_sandbox_or_a_write_that_fails_is_file_write_failed_with_no_backend_text(
    tmp_path,
):
    sandboxes = _Sandboxes()
    service = build(
        tmp_path, transport=_transport(tmp_path, _WriteFails), sandboxes=sandboxes
    )
    service.start_runner("engine-1")
    try:
        session = _stopped(service)
        sandboxes.fail = RuntimeError("provisioning failed at 10.0.0.7")
        with pytest.raises(FileWriteError) as made:
            service.add_file(session.id, name="a.txt", content_type=None, data=b"a")
        assert "RuntimeError" in str(made.value) and "10.0.0.7" not in str(made.value)
        sandboxes.fail = None
        with pytest.raises(FileWriteError) as written:
            service.add_file(session.id, name="a.txt", content_type=None, data=b"a")
        assert "OSError" in str(written.value) and "secret" not in str(written.value)
        # No call made: the sandbox lock is free again.
        service.runner._sandbox_pool.shutdown(wait=True)
        with pytest.raises(FileWriteError):
            service.add_file(session.id, name="a.txt", content_type=None, data=b"a")
        assert not service.runner._sandbox_lock(session.id).locked()
    finally:
        service.stop_runner()


def test_a_file_that_takes_too_long_is_file_write_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(runner_module, "FILE_CALL_TIMEOUT", 0.3)
    transport = _transport(tmp_path, _SlowWrite)
    service = build(tmp_path, transport=transport)
    service.start_runner("engine-1")
    try:
        session = _idle(service)
        transport.gate.clear()
        with pytest.raises(FileWriteError):
            service.add_file(session.id, name="a.txt", content_type=None, data=b"a")
    finally:
        transport.gate.set()
        service.stop_runner()


class _NoFolder(AgentTransportInMemoryAdapter):
    def paste_folder(self, target: FileTarget) -> str | None:
        raise ValueError("Invalid id for a folder name")


def test_a_text_prompt_needs_no_paste_folder_and_a_link_without_one_is_invalid(
    tmp_path,
):
    service = build(tmp_path, transport=_transport(tmp_path, _NoFolder))
    service.start_runner("engine-1")
    try:
        session = _idle(service)
        turn = service.prompt(session.id, "text")
        wait_turn_end(service, session.id, turn)
        link = {
            "type": "resource_link",
            "uri": "file:///x/.pastes/0123456789ab/a.txt",
            "name": "a.txt",
        }
        with pytest.raises(InvalidContentError):
            service.prompt(session.id, [link])
    finally:
        service.stop_runner()


def test_the_same_link_twice_goes_once(service):
    session = _idle(service)
    link = service.add_file(session.id, name="a.txt", content_type=None, data=b"a")
    turn = service.prompt(session.id, [{"type": "text", "text": "files"}, link, link])
    assert _said(service, session.id, turn).count("a.txt") == 1
    message = of_kind(service, session.id, EventKind.USER_MESSAGE)[-1]
    assert message.data["content"] == [{"type": "text", "text": "files"}, link]


# -- a file that ABI reads (``read_file``) ---------------------------------------------


def _write_in_session(service, session: Session, relative: str, data: bytes) -> str:
    """Write a file into the session's folder, as its agent would: its path."""
    target = service.runner.file_target(session)
    local = service.transport.session_folder(target) / relative
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_bytes(data)
    return str(local)


def test_the_owner_reads_a_file_of_the_sandbox_whole(service, monkeypatch):
    from naas_abi_core.services.agent_session import sandbox_files

    monkeypatch.setattr(sandbox_files, "SPOOL_MEMORY_BYTES", 64 * 1024)
    session = _idle(service)
    data = os.urandom(3 * 512 * 1024 + 5)  # over the spool's memory: on disk
    path = _write_in_session(service, session, "work/report.bin", data)
    emitted: list[object] = []
    service._emit = emitted.append  # type: ignore[method-assign]
    with service.read_file(session.id, path, max_bytes=len(data)) as file:
        assert (file.name, file.size) == ("report.bin", len(data))
        assert file.sha256 == hashlib.sha256(data).hexdigest()
        pieces = list(file.chunks())
        assert b"".join(pieces) == data and max(map(len, pieces)) <= 512 * 1024
        assert file.read() == data
    assert file.data.closed
    (event,) = emitted
    assert isinstance(event, AgentSessionFileRead)
    assert event.session_id == session.id
    assert event.file_name == "report.bin" and event.size == len(data)
    assert path not in repr(event) and data[:16].hex() not in repr(event)


def test_read_file_refuses_a_path_a_folder_and_a_file_over_its_most_bytes(service):
    session = _idle(service)
    path = _write_in_session(service, session, "a.txt", b"hello")
    folder = path.rsplit("/", 1)[0]
    for refused in ("a.txt", f"{folder}/../a.txt", folder, f"{folder}/none.txt", ""):
        with pytest.raises(InvalidContentError):
            service.read_file(session.id, refused, max_bytes=10)
    for most in (-1, True, 1.5, "10"):
        with pytest.raises(InvalidContentError):
            service.read_file(session.id, path, max_bytes=most)  # type: ignore[arg-type]
    with pytest.raises(FileTooBigError):
        service.read_file(session.id, path, max_bytes=4)
    with service.read_file(session.id, path, max_bytes=5) as file:
        assert file.read() == b"hello"


def test_read_file_closed_failed_and_machine_sessions_are_refused(tmp_path):
    clock = FakeClock()
    service = build(
        tmp_path,
        transport=_transport(tmp_path),
        clock=clock,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    service.start_runner("engine-1")
    try:
        session = _idle(service)
        path = _write_in_session(service, session, "a.txt", b"a")
        clock.advance(61)
        service.runner.check_idle()
        assert service.get(session.id).state == SessionState.STOPPED
        with service.read_file(session.id, path, max_bytes=1) as file:
            assert file.read() == b"a"
        # No agent starts for a file.
        assert not service.runner.is_live(session.id)
        assert service.get(session.id).state == SessionState.STOPPED
        on_machine = service.store.create_session(
            replace(service.get(session.id), id="s-machine", machine_id="m-1")
        )
        with pytest.raises(InvalidContentError, match="enrolled machine"):
            service.read_file(on_machine.id, path, max_bytes=1)
        service.close(session.id)
        with pytest.raises(SessionClosedError):
            service.read_file(session.id, path, max_bytes=1)
        failed = service.store.create_session(
            replace(service.get(session.id), id="s-failed", state=SessionState.FAILED)
        )
        with pytest.raises(SessionClosedError):
            service.read_file(failed.id, path, max_bytes=1)
        with pytest.raises(SessionNotFoundError):
            service.read_file("s-none", path, max_bytes=1)
    finally:
        service.stop_runner()


def test_read_file_without_the_runner_is_unavailable(tmp_path):
    service = build(tmp_path, transport=_transport(tmp_path))
    service.start_runner("engine-1")
    session = _idle(service)
    path = _write_in_session(service, session, "a.txt", b"a")
    service.stop_runner()
    with pytest.raises(ServiceNotRunningError):
        service.read_file(session.id, path, max_bytes=1)


class _ReadFails(AgentTransportInMemoryAdapter):
    def get_file(self, target, path, *, max_bytes):
        raise OSError("disk /srv/secret-folder failed")


class _ReadCut(AgentTransportInMemoryAdapter):
    """A transport that gives fewer bytes than the size it says."""

    @contextlib.asynccontextmanager
    async def get_file(self, target, path, *, max_bytes):
        async def chunks():
            yield b"abc"

        yield SandboxFile(name="a.txt", size=4, chunks=chunks())


def test_a_read_that_fails_is_file_read_failed_with_no_backend_text(tmp_path):
    for cls, word in ((_ReadFails, "OSError"), (_ReadCut, "changed")):
        service = build(tmp_path, transport=_transport(tmp_path, cls))
        service.start_runner("engine-1")
        try:
            session = _idle(service)
            with pytest.raises(FileReadError) as failed:
                service.read_file(session.id, "/sandbox/a.txt", max_bytes=10)
            assert word in str(failed.value)
            assert "secret-folder" not in str(failed.value)
        finally:
            service.stop_runner()


def test_read_file_is_in_the_catalog_as_a_write_on_a_session_in_process_only():
    from naas_abi_core.services.agent_session.iam_catalog import CATALOG

    (spec,) = [a for a in CATALOG.actions if a.name == "ReadFile"]
    assert spec.level == "write" and spec.resource_types == ("session",)
    assert spec.subjects == ()


def test_only_the_owner_with_read_file_reads_a_file(world):
    service, h = world
    alice, bob, carol, admin = (h.user(n) for n in ("alice", "bob", "carol", "root"))
    _grant(h, alice.id, ["agent_session:*"])
    _grant(h, bob.id, ["agent_session:*"])
    h.attach(PLATFORM_ADMIN, admin.id)
    with h.as_(actor="api", on_behalf_of=alice):
        session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    path = _write_in_session(service, session, "a.txt", b"alice's")

    def read() -> bytes:
        with service.read_file(session.id, path, max_bytes=100) as file:
            return file.read()

    # Another user: not found.
    with h.as_(actor="api", on_behalf_of=bob), pytest.raises(SessionNotFoundError):
        read()
    # A platform admin reads every session, and no file of one.
    with h.as_(actor="api", on_behalf_of=admin), pytest.raises(PermissionDeniedError):
        read()
    with h.as_(actor="api", on_behalf_of=alice):
        assert read() == b"alice's"
    # The owner with every action but ReadFile.
    _grant(
        h,
        carol.id,
        [
            "agent_session:GetSession",
            "agent_session:StartSession",
            "agent_session:UseProfile",
            "agent_session:AddFile",
        ],
    )
    with h.as_(actor="api", on_behalf_of=carol):
        mine = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, mine.id, "idle")
    own = _write_in_session(service, mine, "a.txt", b"carol's")
    with h.as_(actor="api", on_behalf_of=carol), pytest.raises(PermissionDeniedError):
        service.read_file(mine.id, own, max_bytes=100)
