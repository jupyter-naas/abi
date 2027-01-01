"""The runner's races: a prompt or a cancel during the agent's bring-up or its
idle stop, errors in background work, failed writes, streams of closed
sessions, the runner's stop and restart."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
    SessionStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentConnection,
    AgentTransport,
    EventKind,
    LaunchSpec,
    SessionEvent,
    SessionState,
    TurnRunningError,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.tests.support import (
    assert_numbered,
    build,
    events,
    kinds,
    of_kind,
    turn_ended,
    wait_for,
    wait_state,
    wait_turn_end,
)


class SlowConnection(AgentConnection):
    def __init__(self, inner: AgentConnection, close_delay: float) -> None:
        self.inner, self.close_delay = inner, close_delay

    @property
    def cwd(self) -> str:
        return self.inner.cwd

    async def read(self) -> bytes:
        return await self.inner.read()

    async def write(self, data: bytes) -> None:
        await self.inner.write(data)

    def stderr_tail(self) -> str:
        return self.inner.stderr_tail()

    @property
    def exit_status(self) -> int | None:
        return self.inner.exit_status

    async def wait(self) -> int:
        return await self.inner.wait()

    async def resize(self, cols: int, rows: int) -> None:
        await self.inner.resize(cols, rows)

    async def close(self) -> None:
        await asyncio.sleep(self.close_delay)
        await self.inner.close()


class SlowTransport(AgentTransport):
    """The in-memory agents, slow to start or to stop."""

    def __init__(self, state_root: Path, open_delay: float = 0, close_delay: float = 0):
        self.inner = AgentTransportInMemoryAdapter(state_root=str(state_root))
        self.open_delay, self.close_delay = open_delay, close_delay
        self.connections: list[SlowConnection] = []

    async def open(self, spec: LaunchSpec, *, terminal=None) -> AgentConnection:
        await asyncio.sleep(self.open_delay)
        connection = SlowConnection(
            await self.inner.open(spec, terminal=terminal), self.close_delay
        )
        self.connections.append(connection)
        return connection

    def paste_folder(self, target):
        return self.inner.paste_folder(target)

    async def put_file(self, target, *, name, chunks):
        return await self.inner.put_file(target, name=name, chunks=chunks)

    async def remove_files(self, target):
        await self.inner.remove_files(target)

    def get_file(self, target, path, *, max_bytes):
        return self.inner.get_file(target, path, max_bytes=max_bytes)


class FlakyStore(SessionStoreInMemoryAdapter):
    """Fails one write when asked to, or all of them while ``down``."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False
        self.fail_append: Any = None  # (event) -> bool, once
        self.fail_put: Any = None  # (session) -> bool, once
        self.last_kind: EventKind | None = None

    def append_event(self, event: SessionEvent) -> None:
        if self.down or (self.fail_append and self.fail_append(event)):
            self.fail_append = None
            raise RuntimeError("the store is down")
        super().append_event(event)
        self.last_kind = event.kind

    def put_session(self, session):
        if self.down or (self.fail_put and self.fail_put(session)):
            self.fail_put = None
            raise RuntimeError("the store is down")
        return super().put_session(session)


@pytest.fixture
def make(tmp_path):
    made = []

    def make_service(**kwargs):
        kwargs.setdefault("settings", RunnerSettings(idle_check_seconds=0))
        service = build(tmp_path, **kwargs)
        service.start_runner("engine-1")
        made.append(service)
        return service

    yield make_service
    for service in made:
        service.stop_runner()


def turn_of(service, session_id: str, turn_id: str) -> list[str]:
    return [e.kind.value for e in events(service, session_id) if e.turn_id == turn_id]


# A prompt during the start or the resume ----------------------------------------------


def test_a_prompt_during_the_start_waits_for_the_agent(make, tmp_path):
    service = make(transport=SlowTransport(tmp_path / "agents", open_delay=0.5))
    session = service.start(workspace_id="ws-1", profile_id="fake")
    time.sleep(0.05)
    turn = service.prompt(session.id, "text")
    end = wait_turn_end(service, session.id, turn)
    assert end.data["stop_reason"] == "end_turn"
    assert kinds(service, session.id)[:5] == [
        "status",
        "mode",
        "agent_settings",
        "status",
        "turn_start",
    ]
    wait_state(service, session.id, "idle")
    assert service.prompt(session.id, "mode")  # no turn left reserved
    assert_numbered(service, session.id)


def test_a_prompt_during_a_resume_waits_for_the_load(make, tmp_path):
    clock = FakeClock()
    service = make(
        transport=SlowTransport(tmp_path / "agents", open_delay=0.3),
        clock=clock,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    session = service.start(workspace_id="ws-1", profile_id="fake", prompt="text")
    wait_state(service, session.id, "idle")
    wait_for(lambda: of_kind(service, session.id, EventKind.TURN_END))
    clock.advance(61)
    service.runner.check_idle()
    texts = len(of_kind(service, session.id, EventKind.TEXT))
    service.resume(session.id)
    time.sleep(0.05)
    turn = service.prompt(session.id, "mode")
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
    # The history that session/load sent again is not stored twice.
    assert len(of_kind(service, session.id, EventKind.TEXT)) == texts + 1
    assert service.runner._lives[session.id].replaying is False
    assert_numbered(service, session.id)


# An error in background work ----------------------------------------------------------


def test_an_error_in_a_turn_ends_it_and_stops_the_session(make):
    store = FlakyStore()
    service = make(store=store)
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    store.fail_append = lambda event: event.kind == EventKind.USER_MESSAGE
    turn = service.prompt(session.id, "text")
    end = wait_turn_end(service, session.id, turn)
    assert end.data["stop_reason"] == "error"
    error = of_kind(service, session.id, EventKind.ERROR)[-1]
    assert error.data["code"] == "internal_error"
    wait_state(service, session.id, "stopped")
    assert not service.runner.is_live(session.id)
    assert service.cancel(session.id) is False  # nothing left running
    turn = service.prompt(session.id, "mode")  # resumes
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
    assert_numbered(service, session.id)


# A prompt during an idle stop ---------------------------------------------------------


def test_a_prompt_during_an_idle_stop_starts_a_new_agent(make, tmp_path):
    clock = FakeClock()
    transport = SlowTransport(tmp_path / "agents", close_delay=0.5)
    service = make(
        transport=transport,
        clock=clock,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    clock.advance(61)
    stopping = threading.Thread(target=service.runner.check_idle)
    stopping.start()
    wait_for(lambda: service.runner._lives[session.id].stopping, what="the idle stop")
    turn = service.prompt(session.id, "text")
    stopping.join(5)
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
    wait_state(service, session.id, "idle")
    details = [e.data["detail"] for e in of_kind(service, session.id, EventKind.STATUS)]
    assert "idle" in details and "resume" in details
    assert details.index("idle") < details.index("resume")
    assert len(transport.connections) == 2
    assert_numbered(service, session.id)


# A failed session write ---------------------------------------------------------------


def test_a_failed_session_write_does_not_fence_the_runner(make):
    store = FlakyStore()
    service = make(store=store)
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    # The text event is stored, then the session's move fails.
    store.fail_put = lambda s: store.last_kind == EventKind.TEXT
    turn = service.prompt(session.id, "text")
    wait_turn_end(service, session.id, turn)
    wait_state(service, session.id, "stopped")
    turn = service.prompt(session.id, "mode")
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
    assert_numbered(service, session.id)


def test_a_new_agent_starts_from_the_newest_stored_event(make):
    clock = FakeClock()
    service = make(
        clock=clock, settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60)
    )
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    clock.advance(61)
    service.runner.check_idle()
    stored = service.store.get_session(session.id)
    # An event stored by a write whose session move was lost.
    service.store.append_event(
        SessionEvent(
            session_id=session.id,
            seq=stored.last_seq + 1,
            at=clock.now(),
            kind=EventKind.STATUS,
            data={"state": "stopped", "detail": "lagging"},
        )
    )
    turn = service.prompt(session.id, "text")
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
    assert_numbered(service, session.id)


# Streams of closed and failed sessions ------------------------------------------------


def test_a_stream_of_a_closed_session_ends_at_once(make):
    service = make(stream_poll_seconds=15)
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    service.close(session.id)
    last = service.get(session.id).last_seq
    started = time.monotonic()
    with service.stream(session.id, after_seq=last) as stream:
        assert list(stream) == []
    with service.stream(session.id, after_seq=0) as stream:
        seen = [e.seq for e in stream]
    assert seen == list(range(1, last + 1))
    assert time.monotonic() - started < 3  # no 15 s poll


def test_a_failed_session_s_stream_ends(make, tmp_path):
    async def broken(spec, end):
        raise RuntimeError("no such agent")

    service = make(transport=AgentTransportInMemoryAdapter(broken))
    session = service.start(workspace_id="ws-1", profile_id="fake", prompt="text")
    wait_state(service, session.id, "failed")
    started = time.monotonic()
    with service.stream(session.id) as stream:
        seen = [e.kind.value for e in stream]
    assert seen[-1] == "status" and time.monotonic() - started < 3
    # The first prompt's turn is whole, before the final status.
    assert seen[-4:-1] == ["turn_start", "user_message", "turn_end"]


# A cancel or a close during the start -------------------------------------------------


def test_a_cancel_during_the_start_cancels_the_turn_only(make, tmp_path):
    service = make(transport=SlowTransport(tmp_path / "agents", open_delay=0.5))
    session = service.start(workspace_id="ws-1", profile_id="fake", prompt="text")
    turn = wait_for(lambda: service.runner._lives[session.id].turn_id)
    assert service.cancel(session.id) is True
    assert turn_of(service, session.id, turn) == [
        "turn_start",
        "user_message",
        "turn_end",
    ]
    assert (
        of_kind(service, session.id, EventKind.TURN_END)[-1].data["stop_reason"]
        == "cancelled"
    )
    wait_state(service, session.id, "idle")  # the agent came up: not failed
    assert not of_kind(service, session.id, EventKind.TEXT)  # never sent
    turn = service.prompt(session.id, "text")
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
    assert_numbered(service, session.id)


def test_a_close_during_the_start_stops_the_agent_that_starts_late(make, tmp_path):
    transport = SlowTransport(tmp_path / "agents", open_delay=0.3)
    service = make(transport=transport)
    session = service.start(workspace_id="ws-1", profile_id="fake", prompt="text")
    time.sleep(0.05)
    assert service.close(session.id).state == SessionState.CLOSED
    wait_for(lambda: transport.inner.connections, what="the late agent")
    wait_for(
        lambda: transport.inner.connections[0].exit_status is not None,
        what="the late agent to stop",
    )
    assert kinds(service, session.id)[-1] == "status"
    assert service.get(session.id).state == SessionState.CLOSED
    assert_numbered(service, session.id)


def test_a_cancel_just_after_a_prompt_is_not_lost(make):
    service = make()
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    turn = service.prompt(session.id, "wait")
    assert service.cancel(session.id) is True
    end = wait_turn_end(service, session.id, turn, timeout=10)
    assert end.data["stop_reason"] == "cancelled"
    wait_state(service, session.id, "idle")
    turn = service.prompt(session.id, "wait")
    with pytest.raises(TurnRunningError):
        service.prompt(session.id, "text")
    service.cancel(session.id)
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "cancelled"


# A runner that stops with its store down ----------------------------------------------


def test_a_runner_that_stops_with_the_store_down_holds_nothing_after(make):
    store = FlakyStore()
    service = make(store=store)
    session = service.start(workspace_id="ws-1", profile_id="fake", prompt="hold")
    wait_state(service, session.id, "running")
    store.down = True
    service.stop_runner()  # does not raise
    assert service.runner._lives == {}
    store.down = False
    service.start_runner("engine-2")  # its cleanup ends the turn
    wait_state(service, session.id, "stopped")
    assert (
        of_kind(service, session.id, EventKind.TURN_END)[-1].data["stop_reason"]
        == "interrupted"
    )
    turn = service.prompt(session.id, "mode")
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"


# A final status, recoveries, open turns, streams, stops ---------------------------------


def statuses(service, session_id: str) -> list[str | None]:
    return [e.data.get("state") for e in of_kind(service, session_id, EventKind.STATUS)]


def test_a_close_during_an_idle_stop_stays_closed(make, tmp_path):
    clock = FakeClock()
    service = make(
        transport=SlowTransport(tmp_path / "agents", close_delay=0.6),
        clock=clock,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    clock.advance(61)
    stopping = threading.Thread(target=service.runner.check_idle)
    stopping.start()
    wait_for(lambda: service.runner._lives[session.id].stopping)
    assert service.close(session.id).state == SessionState.CLOSED
    stopping.join(5)
    assert service.store.get_session(session.id).state == SessionState.CLOSED
    assert statuses(service, session.id)[-1] == "closed"  # nothing after it
    assert_numbered(service, session.id)


def test_a_close_during_a_recovery_stays_closed(make, tmp_path):
    store = FlakyStore()
    service = make(
        store=store, transport=SlowTransport(tmp_path / "agents", close_delay=0.6)
    )
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    store.fail_append = lambda e: e.kind == EventKind.TOOL_CALL  # in a callback
    service.prompt(session.id, "tool wait")
    wait_for(lambda: store.fail_append is None, what="the failed tool_call")
    time.sleep(0.15)  # the recovery stops the agent (a slow close)
    assert service.close(session.id).state == SessionState.CLOSED
    time.sleep(1.2)
    assert service.store.get_session(session.id).state == SessionState.CLOSED
    assert statuses(service, session.id)[-1] == "closed"
    assert_numbered(service, session.id)


def test_two_failures_give_one_recovery(make):
    store = FlakyStore()
    service = make(store=store)
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    # The text merge's flush fails, then a tool call in the same turn.
    failures = {"n": 0}

    def fail(event):
        if event.kind in (EventKind.TEXT, EventKind.TOOL_CALL) and failures["n"] < 2:
            failures["n"] += 1
            store.fail_append = fail  # FlakyStore clears it: fail twice
            return True
        return False

    store.fail_append = fail
    turn = service.prompt(session.id, "text tool wait")
    wait_turn_end(service, session.id, turn)
    wait_state(service, session.id, "stopped")
    time.sleep(0.3)
    errors = [
        e
        for e in of_kind(service, session.id, EventKind.ERROR)
        if e.data["code"] == "internal_error"
    ]
    assert len(errors) == 1
    assert statuses(service, session.id).count("stopped") == 1
    assert_numbered(service, session.id)


def test_a_turn_left_open_by_a_store_outage_ends_at_the_next_start(make):
    store = FlakyStore()
    service = make(store=store)
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    first = service.prompt(session.id, "wait")
    wait_state(service, session.id, "running")
    store.down = True
    service.cancel(session.id)  # its end and its recovery cannot be written
    wait_for(lambda: not service.runner._lives, what="the live session to go")
    store.down = False
    assert service.get(session.id).current_turn_id == first
    second = service.prompt(session.id, "text")
    wait_turn_end(service, session.id, second)
    ended = turn_ended(service, session.id, first)
    assert ended is not None and ended.data["stop_reason"] == "interrupted"
    starts = [e.seq for e in of_kind(service, session.id, EventKind.TURN_START)]
    assert ended.seq < starts[-1]  # the old turn ends before the new one starts
    assert_numbered(service, session.id)


def test_a_stream_gets_the_final_events_written_while_it_reads(make):
    service = make(stream_poll_seconds=0.05)
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    last = service.get(session.id).last_seq
    original = service.store.read_events
    armed = {"on": True}

    def read_events(session_id, after_seq=0, limit=100):
        found = original(session_id, after_seq=after_seq, limit=limit)
        if armed["on"] and after_seq >= last and not found:
            armed["on"] = False
            service.close(session.id)  # between the empty read and the state check
        return found

    service.store.read_events = read_events
    with service.stream(session.id, after_seq=last) as stream:
        seen = [e.data.get("state") for e in stream]
    assert seen and seen[-1] == "closed"


def test_a_cancel_through_a_new_agent_waits_for_the_old_one(make, tmp_path):
    clock = FakeClock()
    service = make(
        transport=SlowTransport(tmp_path / "agents", close_delay=0.5),
        clock=clock,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    clock.advance(61)
    stopping = threading.Thread(target=service.runner.check_idle)
    stopping.start()
    wait_for(lambda: service.runner._lives[session.id].stopping)
    turn = service.prompt(session.id, "text")  # a new agent, waiting
    assert service.cancel(session.id) is True  # no _Fenced, no error
    stopping.join(5)
    assert turn_of(service, session.id, turn) == [
        "turn_start",
        "user_message",
        "turn_end",
    ]
    details = [e.data["detail"] for e in of_kind(service, session.id, EventKind.STATUS)]
    # The old agent's last status comes before the cancelled turn.
    assert details.index("idle") < [
        e.turn_id for e in events(service, session.id)
    ].index(turn)
    wait_state(service, session.id, "idle")
    assert_numbered(service, session.id)


def test_stop_closes_an_agent_that_still_opens(make, tmp_path):
    transport = SlowTransport(tmp_path / "agents", open_delay=0.5)
    service = make(transport=transport)
    session = service.start(workspace_id="ws-1", profile_id="fake")
    time.sleep(0.05)
    service.stop_runner()
    wait_for(lambda: transport.inner.connections, what="the late agent")
    wait_for(
        lambda: transport.inner.connections[0].exit_status is not None,
        what="the late agent to stop",
    )
    assert service.store.get_session(session.id).runner is None


# Store failures: a lost append reply, a failed session write after a turn's end ------


class LostReplyStore(FlakyStore):
    """An append that is stored, then gives an error (its reply is lost)."""

    def __init__(self) -> None:
        super().__init__()
        self.lose_reply: Any = None  # (event) -> bool, once

    def append_event(self, event: SessionEvent) -> None:
        super().append_event(event)
        if self.lose_reply and self.lose_reply(event):
            self.lose_reply = None
            raise RuntimeError("timeout waiting for the reply")


def ends_of(service, session_id: str, turn_id: str) -> list[SessionEvent]:
    return [
        e
        for e in of_kind(service, session_id, EventKind.TURN_END)
        if e.data["turn_id"] == turn_id
    ]


def test_a_lost_reply_of_a_turn_start_still_ends_the_turn(make):
    store = LostReplyStore()
    service = make(store=store)
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    store.lose_reply = lambda e: e.kind == EventKind.TURN_START
    turn = service.prompt(session.id, "text")
    wait_state(service, session.id, "stopped")  # the recovery is not fenced
    assert [e.data["stop_reason"] for e in ends_of(service, session.id, turn)] == [
        "error"
    ]
    assert len(of_kind(service, session.id, EventKind.TURN_START)) == 1
    assert_numbered(service, session.id)


def test_a_lost_reply_during_a_turn_does_not_leave_it_running(make):
    store = LostReplyStore()
    service = make(store=store)
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    store.lose_reply = lambda e: e.kind == EventKind.TEXT
    turn = service.prompt(session.id, "text wait")
    wait_state(service, session.id, "stopped")
    stored = service.get(session.id)
    assert stored.runner is None and stored.current_turn_id is None
    assert len(ends_of(service, session.id, turn)) == 1
    assert_numbered(service, session.id)


def test_a_failed_session_write_after_a_turn_end_ends_it_once(make):
    store = FlakyStore()
    service = make(store=store)
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    store.fail_put = lambda s: store.last_kind == EventKind.TURN_END
    turn = service.prompt(session.id, "text")
    wait_state(service, session.id, "stopped")
    time.sleep(0.3)
    assert [e.data["stop_reason"] for e in ends_of(service, session.id, turn)] == [
        "end_turn"
    ]
    assert_numbered(service, session.id)


def test_an_outage_after_a_turn_end_ends_it_once_at_the_next_start(make):
    store = FlakyStore()
    service = make(store=store)
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")

    def go_down(s) -> bool:
        if store.last_kind == EventKind.TURN_END:
            store.down = True
            return True
        return False

    store.fail_put = go_down
    turn = service.prompt(session.id, "text")
    wait_for(lambda: not service.runner._lives, what="the live session to go")
    store.down = False
    assert service.get(session.id).current_turn_id == turn  # left in the store
    assert service.get(session.id).last_stop_reason is None
    # The next start of the agent reads how it ended from its event.
    service.resume(session.id)
    wait_state(service, session.id, "idle")
    assert service.get(session.id).last_stop_reason == "end_turn"
    second = service.prompt(session.id, "text")
    wait_turn_end(service, session.id, second)
    assert [e.data["stop_reason"] for e in ends_of(service, session.id, turn)] == [
        "end_turn"
    ]
    assert service.get(session.id).current_turn_id is None
    assert_numbered(service, session.id)
