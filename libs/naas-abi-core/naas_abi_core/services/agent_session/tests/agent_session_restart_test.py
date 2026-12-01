"""Engine restarts: a shutdown interrupts a running turn, a new engine cleans a
crashed runner's sessions, and the next prompt resumes the session. Two
engines share one document store (SQLite) and the fake agents' folders."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    SessionStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    WaitNotifierRecordingAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    SessionState,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import _Fenced
from naas_abi_core.services.agent_session.tests.support import (
    assert_numbered,
    build,
    events,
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


@pytest.fixture
def shared(tmp_path: Path):
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    root = DocumentService._for_engine(adapter)
    yield SimpleNamespace(root=root, tmp_path=tmp_path)
    adapter.close()


def engine(shared, waits=None):
    """One engine's service: its own runner, the shared store and agent folders."""
    store = SessionStoreDocumentAdapter()
    store.wire_services(SimpleNamespace(document=shared.root))
    return build(
        shared.tmp_path,
        store=store,
        transport=AgentTransportInMemoryAdapter(
            state_root=str(shared.tmp_path / "agents")
        ),
        waits=waits or WaitNotifierRecordingAdapter(),
    )


def crash(service) -> None:
    """The engine stops with no shutdown: its loop ends, nothing is written."""
    runner = service.runner
    loop = runner._loop
    loop.call_soon_threadsafe(loop.stop)
    runner._thread.join(timeout=5)
    runner._loop = None
    runner.instance_id = None


def test_a_shutdown_ends_the_running_turn_interrupted_and_the_next_prompt_resumes(
    shared,
):
    first = engine(shared)
    first.start_runner("engine-1")
    session = first.start(workspace_id="ws-1", profile_id="fake", prompt="hold")
    wait_state(first, session.id, "running")
    turn = of_kind(first, session.id, EventKind.TURN_START)[0].data["turn_id"]
    first.stop_runner()

    end = of_kind(first, session.id, EventKind.TURN_END)[-1]
    assert end.data == {"turn_id": turn, "stop_reason": "interrupted"}
    stopped = first.store.get_session(session.id)
    assert stopped.state == SessionState.STOPPED and stopped.runner is None
    assert stopped.current_turn_id is None
    assert (
        of_kind(first, session.id, EventKind.STATUS)[-1].data["detail"]
        == "engine shutdown"
    )

    second = engine(shared)
    second.start_runner("engine-2")
    try:
        count = len(events(second, session.id))
        assert count == stopped.last_seq  # nothing to clean
        turn = second.prompt(session.id, "mode")
        assert wait_turn_end(second, session.id, turn).data["stop_reason"] == "end_turn"
        assert second.store.get_session(session.id).runner == "engine-2"
        later = [e.kind.value for e in events(second, session.id)[count:]]
        # The resume, then the turn: the replayed history is not stored again.
        assert later[:2] == ["status", "status"]
        assert later.count("user_message") == 1
        assert (
            of_kind(second, session.id, EventKind.TEXT)[-1].data["text"]
            == "mode: default"
        )
        assert_numbered(second, session.id)
    finally:
        second.stop_runner()


def test_a_new_engine_cleans_a_crashed_runner_s_session(shared):
    waits = WaitNotifierRecordingAdapter()
    first = engine(shared, waits)
    first.start_runner("engine-1")
    session = first.start(workspace_id="ws-1", profile_id="fake", prompt="permission")
    request = wait_request(first, session.id, EventKind.PERMISSION)
    wait_state(first, session.id, "waiting")
    crash(first)

    left = first.store.get_session(session.id)
    assert left.state == SessionState.WAITING and left.runner == "engine-1"

    second = engine(shared, waits)
    second.start_runner("engine-2")
    try:
        cleaned = second.store.get_session(session.id)
        assert cleaned.state == SessionState.STOPPED and cleaned.runner is None
        assert cleaned.open_requests == () and cleaned.current_turn_id is None
        answer = of_kind(second, session.id, EventKind.PERMISSION_ANSWER)[-1]
        assert answer.data["request_id"] == request.data["request_id"]
        assert answer.data["outcome"] == "cancelled" and answer.data["by"] == "service"
        end = of_kind(second, session.id, EventKind.TURN_END)[-1]
        assert end.data["stop_reason"] == "interrupted"
        assert (
            of_kind(second, session.id, EventKind.STATUS)[-1].data["detail"]
            == "engine restart"
        )
        assert waits.open_keys == set()
        turn = second.prompt(session.id, "text")
        assert wait_turn_end(second, session.id, turn).data["stop_reason"] == "end_turn"
        assert_numbered(second, session.id)
    finally:
        second.stop_runner()


def test_an_engine_that_lost_its_session_writes_nothing_more(shared):
    first = engine(shared)
    first.start_runner("engine-1")
    session = first.start(workspace_id="ws-1", profile_id="fake")
    wait_state(first, session.id, "idle")
    # A second engine takes over while the first one only paused.
    second = engine(shared)
    second.start_runner("engine-2")
    try:
        assert second.store.get_session(session.id).state == SessionState.STOPPED
        count = len(events(second, session.id))
        first.prompt(session.id, "text")  # its runner still holds the agent
        wait_for(
            lambda: not first.runner.is_live(session.id),
            what="the fenced session to drop",
        )
        assert len(events(second, session.id)) == count
        assert second.store.get_session(session.id).runner is None
        assert_numbered(second, session.id)
    finally:
        first.stop_runner()
        second.stop_runner()


def test_an_engine_still_running_is_fenced_by_the_adoption(shared):
    """The engine that lost the lease still runs its runner: when the new
    engine adopts its session, its next write is refused, never mixed in."""
    first = engine(shared)
    first.start_runner("engine-1")
    session = first.start(workspace_id="ws-1", profile_id="fake", prompt="hold")
    wait_state(first, session.id, "running")
    held = first.runner._lives[session.id]
    store = SessionStoreDocumentAdapter()
    store.wire_services(SimpleNamespace(document=shared.root))
    original = store.append_event
    armed = {"on": True}

    def append_event(event):
        original(event)
        if armed["on"] and event.kind == EventKind.TURN_END:
            armed["on"] = False

            async def late_write():
                first.runner._emit(
                    held,
                    EventKind.TEXT,
                    {"role": "agent", "text": "late"},
                    turn_id=held.active_turn,
                )

            with pytest.raises(_Fenced):  # its write is refused
                first.runner._call(late_write())

    store.append_event = append_event
    second = build(
        shared.tmp_path,
        store=store,
        transport=AgentTransportInMemoryAdapter(
            state_root=str(shared.tmp_path / "agents")
        ),
    )
    second.start_runner("engine-2")  # adopts engine-1's session
    try:
        assert held.fenced
        assert all(e.data.get("text") != "late" for e in events(second, session.id))
        assert [e.kind.value for e in events(second, session.id)][-2:] == [
            "turn_end",
            "status",
        ]
        stored = second.store.get_session(session.id)
        assert stored.state == SessionState.STOPPED and stored.runner is None
        assert_numbered(second, session.id)
    finally:
        store.append_event = original
        second.stop_runner()
        first.stop_runner()
