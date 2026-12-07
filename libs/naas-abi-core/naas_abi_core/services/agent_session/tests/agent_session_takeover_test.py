"""Terminal takeover with the fake agent's TUI (in process).

Each path of a takeover (from idle, from stopped, during a turn and during a
wait, with a cancel), each end of a lease (give back, the TUI's exit, no
browser with a fake clock, an engine stop, a crash, a close), the import of
the TUI's turns (done, skipped), one writer, the limits, and the bytes rule:
no terminal byte in a document, an event, an audit record, a log line or an
error text.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from naas_abi_core import logger
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.session_codec import (
    event_to_data,
    session_to_data,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    SessionStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    TERMINAL_MESSAGE_BYTES,
    CapacityError,
    EventKind,
    InvalidContentError,
    NotTakenOverError,
    Profile,
    SessionState,
    TakenOverError,
    TakeoverUnsupportedError,
    TerminalEnded,
    TerminalStatus,
    TurnRunningError,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionGivenBack,
    AgentSessionTakenOver,
    AgentSessionTerminalWriterChanged,
)
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    FAKE_TUI,
    build,
    events,
    kinds,
    of_kind,
    wait_for,
    wait_request,
    wait_state,
    wait_turn_end,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService

TIMEOUT = 15.0


class Reader:
    """A terminal stream's messages: the screen (bytes), the statuses, the end."""

    def __init__(self, tab: Any) -> None:
        self.tab = tab
        self.screen = bytearray()
        self.statuses: list[TerminalStatus] = []
        self.ended: TerminalEnded | None = None

    def _one(self, deadline: float) -> None:
        left = deadline - time.monotonic()
        assert left > 0, f"timed out; screen: {bytes(self.screen[-400:])!r}"
        message = self.tab.receive(timeout=left)
        if message is None:
            return
        if isinstance(message, bytes):
            self.screen.extend(message)
        elif isinstance(message, TerminalStatus):
            self.statuses.append(message)
        else:
            self.ended = message

    def until(self, text: str) -> Reader:
        deadline = time.monotonic() + TIMEOUT
        while text.encode() not in self.screen:
            assert self.ended is None, f"ended ({self.ended}) before {text!r}"
            self._one(deadline)
        return self

    def until_status(self, writer: bool) -> TerminalStatus:
        deadline = time.monotonic() + TIMEOUT
        while not self.statuses or self.statuses[-1].writer is not writer:
            assert self.ended is None
            self._one(deadline)
        return self.statuses[-1]

    def until_end(self) -> TerminalEnded:
        deadline = time.monotonic() + TIMEOUT
        while self.ended is None:
            self._one(deadline)
        return self.ended


@pytest.fixture
def shared(tmp_path: Path):
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    root = DocumentService._for_engine(adapter)
    yield SimpleNamespace(root=root, tmp_path=tmp_path)
    adapter.close()


def engine(shared, **changes: Any):
    """One engine's service on the shared document store and agent folders."""
    store = SessionStoreDocumentAdapter()
    store.wire_services(SimpleNamespace(document=shared.root))
    fields: dict[str, Any] = {
        "store": store,
        "transport": AgentTransportInMemoryAdapter(
            state_root=str(shared.tmp_path / "agents")
        ),
        "profiles": (FAKE, FAKE_TUI),
    }
    fields.update(changes)
    service = build(shared.tmp_path, **fields)
    audit: list[object] = []
    service.runner.audit = audit.append
    service.audit = audit  # type: ignore[attr-defined]
    return service


@pytest.fixture
def service(shared):
    service = engine(shared)
    service.start_runner("engine-1")
    yield service
    service.stop_runner()


def with_a_turn(service, prompt: str = "hello", profile: str = "fake-tui"):
    """A session whose first turn ended: idle, with an ACP history."""
    session = service.start(workspace_id="ws-1", profile_id=profile, prompt=prompt)
    turn = wait_for(lambda: of_kind(service, session.id, EventKind.TURN_START))
    wait_turn_end(service, session.id, turn[0].data["turn_id"])
    wait_state(service, session.id, "idle")
    return service.get(session.id)


def after(service, session_id: str, seq: int) -> list[Any]:
    return [e for e in events(service, session_id) if e.seq > seq]


def history(shared, session) -> Path:
    return (
        shared.tmp_path
        / "agents"
        / session.owner
        / session.id
        / "sessions"
        / f"{session.acp_session_id}.jsonl"
    )


# -- from idle, then give back --------------------------------------------------------


def test_a_takeover_from_idle_then_a_give_back_imports_the_tui_s_turns(service):
    session = with_a_turn(service)
    taken = service.take_over(session.id)
    assert taken.state == SessionState.TAKEN_OVER
    assert taken.lease is not None and taken.lease.holder == session.owner
    # The mode it was set to, the prompt and the answer.
    assert taken.import_mark is not None and taken.import_mark.count == 3
    assert taken.import_mark.digest and taken.import_mark.reason is None
    assert taken.mcp_key is None and taken.runner == "engine-1"
    takeover = of_kind(service, session.id, EventKind.TAKEOVER)[-1]
    assert takeover.data == {"by": session.owner, "turn_cancelled": False}
    assert of_kind(service, session.id, EventKind.STATUS)[-1].data["state"] == (
        "taken_over"
    )
    mark = takeover.seq

    with service.attach_terminal(session.id, cols=100, rows=30) as tab:
        screen = Reader(tab)
        assert screen.until_status(writer=True).holder == session.owner
        screen.until("> ")
        assert tab.send(b"/size\r")
        screen.until("30 100")  # the writer's size is the PTY's
        assert tab.send(b"text tool\r")
        screen.until("Hello from the fake agent.")
        back = service.give_back(session.id)
        assert screen.until_end().reason == "button"

    assert back.state == SessionState.IDLE
    assert back.lease is None and back.import_mark is None
    later = after(service, session.id, mark)
    assert [e.kind.value for e in later] == [
        "status",  # starting: give back
        "user_message",
        "text",  # the thought
        "text",  # the answer, merged
        "tool_call",
        "tool_call",
        "tool_call",
        "give_back",
        "status",  # idle
    ]
    assert later[0].data["state"] == "starting"
    assert later[0].data["detail"] == "give back"
    imported = later[1:7]
    assert all(e.data["source"] == "terminal" for e in imported)
    assert all(e.turn_id is None for e in imported)
    assert imported[0].data["content"] == [{"type": "text", "text": "text tool"}]
    assert imported[2].data["text"] == "Hello from the fake agent."
    assert later[7].data == {
        "reason": "button",
        "by": session.owner,
        "import": "done",
        "count": 8,
    }
    assert later[-1].data["state"] == "idle"

    # The agent goes on, on the same ACP session; a resume imports nothing again.
    turn = service.prompt(session.id, "again")
    wait_turn_end(service, session.id, turn)
    assert of_kind(service, session.id, EventKind.TEXT)[-1].data["text"] == (
        "echo: again"
    )
    assert len(of_kind(service, session.id, EventKind.GIVE_BACK)) == 1
    audit = service.audit
    assert any(isinstance(a, AgentSessionTakenOver) for a in audit)
    given = [a for a in audit if isinstance(a, AgentSessionGivenBack)]
    assert [(a.reason, a.by) for a in given] == [("button", session.owner)]


def test_the_tui_gets_its_first_run_settings_and_the_session_id(service):
    session = with_a_turn(service)
    service.take_over(session.id)
    spec = service.runner.transport.opened[-1]
    assert service.runner.transport.terminals[-1] is not None
    assert spec.args == ("--tui", session.acp_session_id)
    assert spec.env["FAKE_TUI_FIRST_RUN"] == "done"
    service.give_back(session.id)


# -- from stopped ---------------------------------------------------------------------


def test_a_takeover_from_stopped(shared):
    clock = FakeClock()
    service = engine(shared, clock=clock)
    service.start_runner("engine-1")
    try:
        session = with_a_turn(service)
        clock.advance(1801)
        assert service.runner.check_idle() == [session.id]
        wait_state(service, session.id, "stopped")
        taken = service.take_over(session.id)
        assert taken.state == SessionState.TAKEN_OVER
        assert of_kind(service, session.id, EventKind.TAKEOVER)[-1].data == {
            "by": session.owner,
            "turn_cancelled": False,
        }
        with service.attach_terminal(session.id, cols=80, rows=24) as tab:
            screen = Reader(tab).until("> ")
            tab.send(b"from the terminal\r")
            screen.until("echo: from the terminal")
        back = service.give_back(session.id)
        assert back.state == SessionState.IDLE
        give_back = of_kind(service, session.id, EventKind.GIVE_BACK)[-1]
        assert give_back.data["import"] == "done" and give_back.data["count"] == 2
    finally:
        service.stop_runner()


# -- during a turn, during a wait -----------------------------------------------------


def test_a_takeover_during_a_turn_needs_cancel_turn(service):
    session = with_a_turn(service)
    turn = service.prompt(session.id, "wait")
    wait_state(service, session.id, "running")
    with pytest.raises(TurnRunningError):
        service.take_over(session.id)
    assert service.get(session.id).state == SessionState.RUNNING

    taken = service.take_over(session.id, cancel_turn=True)
    assert taken.state == SessionState.TAKEN_OVER
    end = wait_turn_end(service, session.id, turn)
    assert end.data["stop_reason"] == "cancelled"
    assert of_kind(service, session.id, EventKind.TAKEOVER)[-1].data == {
        "by": session.owner,
        "turn_cancelled": True,
    }
    assert end.seq < of_kind(service, session.id, EventKind.TAKEOVER)[-1].seq
    service.give_back(session.id)


def test_a_takeover_during_a_wait_cancels_the_request_and_the_turn(service):
    session = with_a_turn(service)
    turn = service.prompt(session.id, "permission")
    wait_request(service, session.id, EventKind.PERMISSION)
    wait_state(service, session.id, "waiting")
    with pytest.raises(TurnRunningError):
        service.take_over(session.id)
    service.take_over(session.id, cancel_turn=True)
    answer = of_kind(service, session.id, EventKind.PERMISSION_ANSWER)[-1]
    assert answer.data["outcome"] == "cancelled"
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "cancelled"
    assert service.get(session.id).open_requests == ()
    assert service.waits.open_keys == set()  # the wait closed with its request
    service.give_back(session.id)


def test_a_session_that_starts_cannot_be_taken_over(service):
    session = service.start(workspace_id="ws-1", profile_id="fake-tui", prompt="hold")
    with pytest.raises((TurnRunningError, TakeoverUnsupportedError)):
        service.take_over(session.id, cancel_turn=True)


# -- what a taken-over session refuses ------------------------------------------------


def test_prompts_and_a_second_takeover_are_refused_while_taken_over(service):
    session = with_a_turn(service)
    service.take_over(session.id)
    with pytest.raises(TakenOverError) as refused:
        service.prompt(session.id, "hello")
    assert refused.value.code == "TAKEN_OVER" and refused.value.status == 409
    with pytest.raises(TakenOverError):
        service.take_over(session.id)
    assert service.resume(session.id) == SessionState.TAKEN_OVER
    assert service.cancel(session.id) is False
    service.give_back(session.id)
    with pytest.raises(NotTakenOverError):
        service.give_back(session.id)
    with pytest.raises(NotTakenOverError):
        service.attach_terminal(session.id, cols=80, rows=24)


def test_a_profile_with_no_terminal_or_an_agent_that_cannot_load_is_unsupported(
    shared,
):
    no_load = Profile(
        id="fake-tui-no-load",
        command="fake-acp-agent",
        env={"FAKE_ACP_NO_LOAD": "1"},
        terminal=("fake-acp-agent", "--tui", "{session_id}"),
    )
    service = engine(shared, profiles=(FAKE, FAKE_TUI, no_load))
    service.start_runner("engine-1")
    try:
        plain = with_a_turn(service, profile="fake")
        with pytest.raises(TakeoverUnsupportedError) as refused:
            service.take_over(plain.id)
        assert refused.value.code == "TAKEOVER_UNSUPPORTED"
        cannot = with_a_turn(service, profile="fake-tui-no-load")
        with pytest.raises(TakeoverUnsupportedError):
            service.take_over(cannot.id)
        assert service.get(cannot.id).state == SessionState.IDLE
    finally:
        service.stop_runner()


# -- the ends of a lease --------------------------------------------------------------


def test_the_tui_s_exit_gives_the_agent_back(service):
    session = with_a_turn(service)
    service.take_over(session.id)
    with service.attach_terminal(session.id, cols=80, rows=24) as tab:
        screen = Reader(tab).until("> ")
        tab.send(b"plan\r")
        screen.until("> ")
        tab.send(b"/exit\r")
        assert screen.until_end().reason == "tui_exit"
    wait_state(service, session.id, "idle")
    give_back = of_kind(service, session.id, EventKind.GIVE_BACK)[-1]
    assert give_back.data["reason"] == "tui_exit"
    assert give_back.data["by"] == session.owner
    assert give_back.data["import"] == "done"
    plan = of_kind(service, session.id, EventKind.PLAN)[-1]
    assert plan.data["source"] == "terminal"


def test_no_browser_for_ten_minutes_gives_the_agent_back(shared):
    clock = FakeClock()
    service = engine(shared, clock=clock)
    service.start_runner("engine-1")
    try:
        session = with_a_turn(service)
        service.take_over(session.id)
        clock.advance(599)
        assert service.runner.check_idle() == []
        tab = service.attach_terminal(session.id, cols=80, rows=24)
        # A check runs on the runner's loop after the tab's callbacks: they
        # read the clock before it moves.
        assert service.runner.check_idle() == []
        clock.advance(3600)  # a tab is attached: no limit
        assert service.runner.check_idle() == []
        tab.close()
        assert service.runner.check_idle() == []
        assert service.store.get_session(session.id).lease.browser_at == clock.now()
        clock.advance(599)
        assert service.runner.check_idle() == []
        clock.advance(2)
        assert service.runner.check_idle() == [session.id]
        wait_state(service, session.id, "idle")
        give_back = of_kind(service, session.id, EventKind.GIVE_BACK)[-1]
        assert give_back.data["reason"] == "no_browser"
        assert give_back.data["by"] == "service"
    finally:
        service.stop_runner()


def test_an_engine_stop_ends_the_lease_and_the_next_resume_imports(shared):
    first = engine(shared)
    first.start_runner("engine-1")
    session = with_a_turn(first)
    first.take_over(session.id)
    tab = first.attach_terminal(session.id, cols=80, rows=24)
    screen = Reader(tab).until("> ")
    tab.send(b"typed before the stop\r")
    screen.until("echo: typed before the stop")
    first.stop_runner()
    assert screen.until_end().reason == "engine_stop"
    stopped = first.store.get_session(session.id)
    assert stopped.state == SessionState.STOPPED and stopped.lease is None
    assert stopped.import_mark is not None
    assert stopped.import_mark.reason == "engine_stop"
    assert stopped.import_mark.by == "service"
    assert of_kind(first, session.id, EventKind.GIVE_BACK) == []
    given = [a for a in first.audit if isinstance(a, AgentSessionGivenBack)]
    assert [a.reason for a in given] == ["engine_stop"]

    second = engine(shared)
    second.start_runner("engine-2")
    try:
        second.resume(session.id)
        wait_state(second, session.id, "idle")
        give_back = of_kind(second, session.id, EventKind.GIVE_BACK)[-1]
        assert give_back.data == {
            "reason": "engine_stop",
            "by": "service",
            "import": "done",
            "count": 2,
        }
        imported = of_kind(second, session.id, EventKind.USER_MESSAGE)[-1]
        assert imported.data["source"] == "terminal"
        assert second.store.get_session(session.id).import_mark is None
    finally:
        second.stop_runner()


def test_a_crash_take_over_ends_the_lease_and_the_next_takeover_imports_first(
    shared,
):
    first = engine(shared)
    first.start_runner("engine-1")
    session = with_a_turn(first)
    first.take_over(session.id)
    tab = first.attach_terminal(session.id, cols=80, rows=24)
    screen = Reader(tab).until("> ")
    tab.send(b"typed before the crash\r")
    screen.until("echo: typed before the crash")
    runner = first.runner
    loop = runner._loop
    loop.call_soon_threadsafe(loop.stop)  # no shutdown: nothing is written
    runner._thread.join(timeout=5)
    runner._loop = None
    runner.instance_id = None

    second = engine(shared)
    second.start_runner("engine-2")
    try:
        adopted = second.store.get_session(session.id)
        assert adopted.state == SessionState.STOPPED and adopted.lease is None
        assert adopted.import_mark is not None
        assert adopted.import_mark.reason == "engine_stop"
        # A takeover from stopped imports the waiting turns first.
        second.take_over(session.id)
        give_back = of_kind(second, session.id, EventKind.GIVE_BACK)[-1]
        assert give_back.data["import"] == "done" and give_back.data["count"] == 2
        assert give_back.seq < of_kind(second, session.id, EventKind.TAKEOVER)[-1].seq
        second.give_back(session.id)
        wait_state(second, session.id, "idle")
    finally:
        second.stop_runner()


def test_a_history_that_does_not_match_the_mark_is_skipped(service, shared):
    session = with_a_turn(service)
    service.take_over(session.id)
    with service.attach_terminal(session.id, cols=80, rows=24) as tab:
        screen = Reader(tab).until("> ")
        tab.send(b"in the terminal\r")
        screen.until("echo: in the terminal")
        # The agent's history before the takeover changed under it: update
        # N0 (the answer of the first turn) is not the one the mark hashed.
        lines = history(shared, session).read_text().splitlines()
        answer = json.loads(lines[2])
        answer["content"]["text"] = "rewritten"
        lines[2] = json.dumps(answer)
        history(shared, session).write_text("\n".join(lines) + "\n")
        service.give_back(session.id)
    give_back = of_kind(service, session.id, EventKind.GIVE_BACK)[-1]
    assert give_back.data["import"] == "skipped" and give_back.data["count"] == 0
    assert all(e.data.get("source") != "terminal" for e in events(service, session.id))
    assert service.get(session.id).state == SessionState.IDLE


def test_a_close_while_taken_over(service):
    session = with_a_turn(service)
    service.take_over(session.id)
    tab = service.attach_terminal(session.id, cols=80, rows=24)
    Reader(tab).until("> ")
    closed = service.close(session.id)
    assert closed.state == SessionState.CLOSED
    assert closed.lease is None and closed.import_mark is None
    assert Reader(tab).until_end().reason == "close"
    tail = kinds(service, session.id)[-2:]
    assert tail == ["give_back", "status"]
    assert of_kind(service, session.id, EventKind.GIVE_BACK)[-1].data == {
        "reason": "close",
        "by": session.owner,
        "import": "none",
        "count": 0,
    }


def test_a_close_with_an_import_that_waits(shared):
    first = engine(shared)
    first.start_runner("engine-1")
    session = with_a_turn(first)
    first.take_over(session.id)
    first.stop_runner()
    second = engine(shared)
    second.start_runner("engine-2")
    try:
        second.close(session.id)
        give_back = of_kind(second, session.id, EventKind.GIVE_BACK)[-1]
        assert give_back.data["reason"] == "engine_stop"
        assert give_back.data["import"] == "none"
        closed = second.store.get_session(session.id)
        assert closed.state == SessionState.CLOSED and closed.import_mark is None
    finally:
        second.stop_runner()


# -- one writer, the tabs ---------------------------------------------------------------


def test_one_writer_and_take_the_keyboard(service):
    session = with_a_turn(service)
    service.take_over(session.id)
    first = service.attach_terminal(session.id, cols=100, rows=30)
    one = Reader(first)
    assert one.until_status(writer=True)
    one.until("> ")
    second = service.attach_terminal(session.id, cols=90, rows=20)
    two = Reader(second)
    assert two.until_status(writer=False).holder == session.owner
    two.until("> ")  # the current screen, from the ring buffer
    assert second.send(b"/echo read-only\r") is False  # a reader's input goes nowhere
    assert first.send(b"/size\r")
    one.until("30 100")
    two.until("30 100")  # every tab sees the output

    second.take_keyboard()
    assert two.until_status(writer=True)
    assert one.until_status(writer=False)
    lease = wait_for(
        lambda: (
            (service.store.get_session(session.id).lease or None)
            if service.store.get_session(session.id).lease.writer == second.id
            else None
        )
    )
    assert lease.writer == second.id
    assert first.send(b"/echo nothing\r") is False
    assert second.send(b"/size\r")
    two.until("20 90")  # the new writer's size
    changes = [
        a for a in service.audit if isinstance(a, AgentSessionTerminalWriterChanged)
    ]
    assert (changes[-1].writer, changes[-1].previous_writer) == (second.id, first.id)
    first.close()
    second.close()
    assert one.until_end().reason == "detached"
    service.give_back(session.id)


def test_the_limits(shared):
    service = engine(
        shared,
        settings=RunnerSettings(
            idle_check_seconds=0, max_terminal_streams=2, max_live_agents=1
        ),
    )
    service.start_runner("engine-1")
    try:
        session = with_a_turn(service)
        service.take_over(session.id)
        # The TUI counts as a live agent.
        assert service.runner.live_count() == 1
        with pytest.raises(CapacityError):
            service.start(workspace_id="ws-1", profile_id="fake")
        one = service.attach_terminal(session.id, cols=80, rows=24)
        service.attach_terminal(session.id, cols=80, rows=24)
        with pytest.raises(CapacityError):
            service.attach_terminal(session.id, cols=80, rows=24)
        with pytest.raises(InvalidContentError):
            one.send(b"x" * (TERMINAL_MESSAGE_BYTES + 1))
        with pytest.raises(InvalidContentError):
            service.attach_terminal(session.id, cols=0, rows=24)
        service.give_back(session.id)
    finally:
        service.stop_runner()


# -- the bytes rule -------------------------------------------------------------------


def test_no_terminal_byte_is_kept_anywhere(service, shared):
    marker = "tz" + "MARK" + "ER7731"  # built at run time
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    try:
        session = with_a_turn(service)
        service.take_over(session.id)
        published_before = len(service.publisher.published)
        with service.attach_terminal(session.id, cols=80, rows=24) as tab:
            screen = Reader(tab).until("> ")
            tab.send(f"/echo {marker}\r".encode())  # in, then out
            screen.until(f"{marker}\r\n")
            tab.send(marker.encode())  # typed, never sent
            with pytest.raises(InvalidContentError) as refused:
                tab.send((marker * 100_000).encode())
            assert marker not in str(refused.value)
            tab.send(b"\x15")  # erase the line
            service.give_back(session.id)
        assert marker.encode() in screen.screen  # it went both ways
        stored = json.dumps(
            [event_to_data(e) for e in events(service, session.id)], default=str
        ) + json.dumps(session_to_data(service.get(session.id)), default=str)
        assert marker not in stored
        live = json.dumps(
            [event_to_data(e) for e in service.publisher.published[published_before:]],
            default=str,
        )
        assert marker not in live
        assert all(marker not in repr(a) for a in service.audit)
        assert all(marker not in line for line in lines)
    finally:
        logger.remove(sink)
