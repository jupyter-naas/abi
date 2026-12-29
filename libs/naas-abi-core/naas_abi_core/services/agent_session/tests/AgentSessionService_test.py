"""The service with the in-memory adapters and the fake ACP agent."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from acp.agent.connection import AgentSideConnection
from acp.schema import AgentCapabilities, Implementation, InitializeResponse

from naas_abi_core.services.agent_session.acp_transport import ByteStreamTransport
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
    WaitNotifierRecordingAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Answer,
    CapacityError,
    EventKind,
    InvalidAnswerError,
    ProfileNotFoundError,
    RequestNotOpenError,
    ResumeUnsupportedError,
    ServiceNotRunningError,
    SessionClosedError,
    SessionNotFoundError,
    SessionState,
    TurnRunningError,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import (
    RunnerSettings,
    fit_event_data,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionCancelled,
)
from naas_abi_core.services.agent_session.testing.fake_acp_agent import FakeAcpAgent
from naas_abi_core.services.agent_session.tests.support import (
    assert_numbered,
    build,
    events,
    kinds,
    of_kind,
    wait_for,
    wait_request,
    wait_state,
    wait_turn_end,
)


@pytest.fixture
def service(tmp_path: Path):
    service = build(tmp_path)
    service.start_runner("engine-1")
    yield service
    service.stop_runner()


def started(service, prompt: str | None = None, profile: str = "fake"):
    session = service.start(workspace_id="ws-1", profile_id=profile, prompt=prompt)
    if prompt is None:
        wait_state(service, session.id, "idle")
    return session


def first_turn(service, session_id: str) -> str:
    return wait_for(
        lambda: (of_kind(service, session_id, EventKind.TURN_START) or [None])[0]  # type: ignore[list-item]
    ).data["turn_id"]


def test_start_returns_at_once_then_the_agent_starts_in_its_mode(service):
    session = service.start(workspace_id="ws-1", profile_id="fake", title="First")
    assert session.state == SessionState.STARTING
    assert session.title == "First" and session.runner == "engine-1"
    wait_state(service, session.id, "idle")
    stored = service.get(session.id)
    assert stored.acp_session_id and stored.mode == "default"
    assert stored.agent is not None and stored.agent.name == "fake-acp-agent"
    assert stored.agent.load_session is True
    assert kinds(service, session.id) == [
        "status",
        "mode",
        "agent_settings",
        "status",
    ]
    assert {e.turn_id for e in events(service, session.id)} == {None}


def test_a_turn_gives_each_event_kind(service):
    session = started(service, "text tool diff plan usage")
    turn = first_turn(service, session.id)
    end = wait_turn_end(service, session.id, turn)
    assert end.data["stop_reason"] == "end_turn"
    found = kinds(service, session.id)
    for kind in (
        "status",
        "mode",
        "turn_start",
        "user_message",
        "text",
        "tool_call",
        "diff",
        "plan",
        "usage",
        "turn_end",
    ):
        assert kind in found, kind
    texts = of_kind(service, session.id, EventKind.TEXT)
    # The three chunks of the answer are one event; the thought is its own.
    assert [(e.data["role"], e.data["text"]) for e in texts] == [
        ("thought", "Thinking."),
        ("agent", "Hello from the fake agent."),
    ]
    calls = of_kind(service, session.id, EventKind.TOOL_CALL)
    assert calls[0].data["status"] == "pending" and calls[0].data["input"] == {
        "command": "ls"
    }
    assert calls[1].data == {
        "tool_call_id": calls[0].data["tool_call_id"],
        "update": True,
        "status": "in_progress",
    }
    diffs = of_kind(service, session.id, EventKind.DIFF)
    assert (
        diffs[0].data["old_text"] == "old line\n"
        and diffs[0].data["new_text"] == "new line\n"
    )
    assert diffs[1].data["old_text"] is None  # a new file
    plan = of_kind(service, session.id, EventKind.PLAN)[0]
    assert [e["status"] for e in plan.data["entries"]] == ["completed", "pending"]
    usage = [e.data for e in of_kind(service, session.id, EventKind.USAGE)]
    assert {
        "context": {"used": 1200, "size": 200000},
        "cost": {"amount": 0.01, "currency": "USD"},
    } in usage
    assert any(u.get("tokens", {}).get("input") == 20 for u in usage)
    user = of_kind(service, session.id, EventKind.USER_MESSAGE)[0]
    assert user.data == {
        "content": [{"type": "text", "text": "text tool diff plan usage"}]
    }
    turn_events = [
        e
        for e in events(service, session.id)
        if e.kind not in ("status", "mode", "agent_settings")
    ]
    assert {e.turn_id for e in turn_events} == {turn}
    wait_state(service, session.id, "idle")
    assert_numbered(service, session.id)


def test_a_permission_answer_lets_the_tool_run(service):
    session = started(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)
    assert [o["id"] for o in request.data["options"]] == ["allow", "reject"]
    wait_state(service, session.id, "waiting")
    assert service.get(session.id).open_request_ids == (request.data["request_id"],)
    waits = service.waits
    key = f"agent_session/{session.id}/{request.data['request_id']}"
    assert key in waits.open_keys
    service.answer(session.id, request.data["request_id"], Answer(option_id="allow"))
    wait_turn_end(service, session.id, request.turn_id)
    answer = of_kind(service, session.id, EventKind.PERMISSION_ANSWER)[0]
    assert answer.data["outcome"] == "selected" and answer.data["option_id"] == "allow"
    assert answer.data["by"] == "anonymous"
    last_call = of_kind(service, session.id, EventKind.TOOL_CALL)[-1]
    assert last_call.data["status"] == "completed"
    assert key not in waits.open_keys
    assert service.get(session.id).open_request_ids == ()


def test_a_rejected_permission_stops_the_tool(service):
    session = started(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)
    service.answer(session.id, request.data["request_id"], Answer(option_id="reject"))
    wait_turn_end(service, session.id, request.turn_id)
    assert (
        of_kind(service, session.id, EventKind.TOOL_CALL)[-1].data["status"] == "failed"
    )


def test_an_answer_must_name_an_offered_option_of_an_open_request(service):
    session = started(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)
    request_id = request.data["request_id"]
    with pytest.raises(InvalidAnswerError):
        service.answer(session.id, request_id, Answer(option_id="maybe"))
    with pytest.raises(RequestNotOpenError):
        service.answer(session.id, "no-such-request", Answer(option_id="allow"))
    service.answer(session.id, request_id, Answer(option_id="allow"))
    with pytest.raises(RequestNotOpenError):  # answered already
        service.answer(session.id, request_id, Answer(option_id="allow"))
    wait_turn_end(service, session.id, request.turn_id)


def test_a_question_is_answered_with_the_form_content(service):
    session = started(service, "question")
    question = wait_request(service, session.id, EventKind.QUESTION)
    assert question.data["message"] == "Which colour?"
    assert question.data["schema"]["properties"]["colour"]["type"] == "string"
    with pytest.raises(InvalidAnswerError):
        service.answer(session.id, question.data["request_id"], Answer(action="maybe"))  # type: ignore[arg-type]
    service.answer(
        session.id,
        question.data["request_id"],
        Answer(action="accept", content={"colour": "blue"}),
    )
    wait_turn_end(service, session.id, question.turn_id)
    answer = of_kind(service, session.id, EventKind.QUESTION_ANSWER)[0]
    assert answer.data["action"] == "accept" and answer.data["content"] == {
        "colour": "blue"
    }
    assert (
        of_kind(service, session.id, EventKind.TEXT)[-1].data["text"]
        == 'You chose {"colour": "blue"}.'
    )


def test_a_declined_question(service):
    session = started(service, "question")
    question = wait_request(service, session.id, EventKind.QUESTION)
    service.answer(session.id, question.data["request_id"], Answer(action="decline"))
    end = wait_turn_end(service, session.id, question.turn_id)
    assert end.data["stop_reason"] == "end_turn"
    assert (
        of_kind(service, session.id, EventKind.QUESTION_ANSWER)[0].data["action"]
        == "decline"
    )


def test_cancel_answers_the_open_permission_cancelled(service):
    session = started(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)
    assert service.cancel(session.id) is True
    end = wait_turn_end(service, session.id, request.turn_id)
    assert end.data["stop_reason"] == "cancelled"
    answer = of_kind(service, session.id, EventKind.PERMISSION_ANSWER)
    assert len(answer) == 1
    assert (
        answer[0].data["outcome"] == "cancelled" and answer[0].data["by"] == "anonymous"
    )
    assert not service.waits.open_keys
    wait_state(service, session.id, "idle")
    assert_numbered(service, session.id)


def test_cancel_ends_a_long_wait_and_does_nothing_without_a_turn(service):
    session = started(service, "wait")
    turn = first_turn(service, session.id)
    wait_state(service, session.id, "running")
    with pytest.raises(TurnRunningError):
        service.prompt(session.id, "text")
    assert service.cancel(session.id) is True
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "cancelled"
    wait_state(service, session.id, "idle")
    before = kinds(service, session.id)
    assert service.cancel(session.id) is False
    assert kinds(service, session.id) == before


def test_cancel_emits_its_audit_event_only_when_a_turn_was_cancelled(
    service, monkeypatch
):
    emitted: list[object] = []
    # Over NATS the fixture is a remote facade: patch the service that emits.
    monkeypatch.setattr(getattr(service, "_local", service), "_emit", emitted.append)
    session = started(service)
    assert service.cancel(session.id) is False
    assert not [e for e in emitted if isinstance(e, AgentSessionCancelled)]
    turn = service.prompt(session.id, "wait")
    wait_state(service, session.id, "running")
    assert service.cancel(session.id) is True
    wait_turn_end(service, session.id, turn)
    cancels = [e for e in emitted if isinstance(e, AgentSessionCancelled)]
    assert [c.session_id for c in cancels] == [session.id]


def test_stop_ends_the_agent_and_a_prompt_loads_its_session_again(service, monkeypatch):
    emitted: list[object] = []
    monkeypatch.setattr(getattr(service, "_local", service), "_emit", emitted.append)
    session = started(service)
    turn = service.prompt(session.id, "wait")
    wait_state(service, session.id, "running")
    stopped = service.stop(session.id)
    assert stopped.state == SessionState.STOPPED and stopped.runner is None
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "cancelled"
    assert service.stop(session.id).state == SessionState.STOPPED  # nothing more
    cancels = [e for e in emitted if isinstance(e, AgentSessionCancelled)]
    assert [c.session_id for c in cancels] == [session.id]
    turn = service.prompt(session.id, "text")
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
    assert service.get(session.id).acp_session_id == stopped.acp_session_id


def test_stop_without_the_runner_is_unavailable(tmp_path):
    service = build(tmp_path)
    service.start_runner("engine-1")
    session = started(service)
    service.stop_runner()
    with pytest.raises(ServiceNotRunningError):
        service.stop(session.id)


def test_cancel_without_the_runner_is_unavailable_and_emits_nothing(tmp_path):
    service = build(tmp_path)
    service.start_runner("engine-1")
    session = started(service)
    service.stop_runner()
    emitted: list[object] = []
    service._emit = emitted.append  # type: ignore[method-assign]
    with pytest.raises(ServiceNotRunningError):
        service.cancel(session.id)
    assert emitted == []


def test_an_agent_that_never_asks_for_permission_works(service):
    # Some agents run tools with no permission request at all.
    session = started(service, "tool tool", profile="fake-auto")
    turn = first_turn(service, session.id)
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
    assert not of_kind(service, session.id, EventKind.PERMISSION)
    assert service.get(session.id).mode == "auto"


def test_an_agent_error_ends_the_turn_and_the_agent_lives(service):
    session = started(service, "error")
    turn = first_turn(service, session.id)
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "error"
    error = of_kind(service, session.id, EventKind.ERROR)[0]
    assert error.data["code"] == "acp_error" and "fake failure" in error.data["message"]
    wait_state(service, session.id, "idle")
    turn = service.prompt(session.id, "hello")
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"


def test_an_agent_that_exits_during_a_turn_is_stopped_and_resumes(service):
    session = started(service, "stderr exit")
    turn = first_turn(service, session.id)
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "error"
    error = of_kind(service, session.id, EventKind.ERROR)[0]
    assert (
        error.data["code"] == "agent_exit" and "exit status 3" in error.data["message"]
    )
    assert "a line on stderr" in error.data["stderr"]
    wait_state(service, session.id, "stopped")
    assert service.get(session.id).runner is None
    turn = service.prompt(session.id, "mode")
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
    assert (
        of_kind(service, session.id, EventKind.TEXT)[-1].data["text"] == "mode: default"
    )


def test_close_stops_the_agent_and_can_be_done_again(service):
    session = started(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)
    closed = service.close(session.id)
    assert closed.state == SessionState.CLOSED and closed.runner is None
    assert not service.runner.is_live(session.id)
    assert (
        of_kind(service, session.id, EventKind.TURN_END)[-1].data["stop_reason"]
        == "cancelled"
    )
    assert (
        of_kind(service, session.id, EventKind.PERMISSION_ANSWER)[0].data["outcome"]
        == "cancelled"
    )
    assert not service.waits.open_keys
    count = len(events(service, session.id))
    assert service.close(session.id).state == SessionState.CLOSED
    assert len(events(service, session.id)) == count
    with pytest.raises(SessionClosedError):
        service.prompt(session.id, "text")
    with pytest.raises(RequestNotOpenError):
        service.answer(
            session.id, request.data["request_id"], Answer(option_id="allow")
        )
    assert_numbered(service, session.id)


def test_resume_loads_the_session_without_storing_its_updates_again(tmp_path):
    clock = FakeClock()
    service = build(
        tmp_path,
        clock=clock,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    service.start_runner("engine-1")
    try:
        session = started(service, "text tool")
        wait_turn_end(service, session.id, first_turn(service, session.id))
        wait_state(service, session.id, "idle")
        clock.advance(61)
        assert service.runner.check_idle() == [session.id]
        assert service.get(session.id).state == SessionState.STOPPED
        assert (
            of_kind(service, session.id, EventKind.STATUS)[-1].data["detail"] == "idle"
        )
        before = events(service, session.id)
        assert service.resume(session.id) == SessionState.STARTING
        wait_state(service, session.id, "idle")
        after = events(service, session.id)
        # Only the resume's own status events: the replayed updates are dropped.
        assert [e.kind.value for e in after[len(before) :]] == ["status", "status"]
        assert [e.data["detail"] for e in after[len(before) :]] == ["resume", None]
        # A live agent: resume does nothing.
        assert service.resume(session.id) == SessionState.IDLE
        turn = service.prompt(session.id, "mode")
        wait_turn_end(service, session.id, turn)
        assert (
            of_kind(service, session.id, EventKind.TEXT)[-1].data["text"]
            == "mode: default"
        )
        assert_numbered(service, session.id)
    finally:
        service.stop_runner()


def test_a_prompt_on_a_stopped_session_resumes_it_first(tmp_path):
    clock = FakeClock()
    service = build(
        tmp_path,
        clock=clock,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    service.start_runner("engine-1")
    try:
        session = started(service)
        clock.advance(61)
        service.runner.check_idle()
        assert service.get(session.id).state == SessionState.STOPPED
        turn = service.prompt(session.id, "text")
        assert (
            wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
        )
        assert len(of_kind(service, session.id, EventKind.TEXT)) == 2
    finally:
        service.stop_runner()


class _NoLoadAgent(FakeAcpAgent):
    async def initialize(
        self, protocol_version, client_capabilities=None, client_info=None, **kwargs
    ):
        self.capabilities = client_capabilities
        return InitializeResponse(
            protocol_version=1,
            agent_capabilities=AgentCapabilities(load_session=False),
            agent_info=Implementation(name="no-load", version="1"),
        )


def test_resume_of_an_agent_without_load_session_is_unsupported(tmp_path):
    async def agent(spec, end):
        conn = AgentSideConnection(
            _NoLoadAgent(str(tmp_path / "state")),
            ByteStreamTransport(end),
            listening=False,
        )
        await conn.listen()

    clock = FakeClock()
    service = build(
        tmp_path,
        transport=AgentTransportInMemoryAdapter(agent),
        clock=clock,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    service.start_runner("engine-1")
    try:
        session = started(service)
        assert service.get(session.id).agent.load_session is False
        clock.advance(61)
        service.runner.check_idle()
        with pytest.raises(ResumeUnsupportedError):
            service.resume(session.id)
        with pytest.raises(ResumeUnsupportedError):
            service.prompt(session.id, "text")
        stopped = service.get(session.id)
        assert stopped.state == SessionState.STOPPED  # and still readable
        assert service.events(session.id)
    finally:
        service.stop_runner()


def test_the_live_agent_limit(tmp_path):
    clock = FakeClock()
    service = build(
        tmp_path,
        clock=clock,
        settings=RunnerSettings(
            idle_check_seconds=0, max_live_agents=1, idle_stop_seconds=60
        ),
    )
    service.start_runner("engine-1")
    try:
        first = started(service)
        with pytest.raises(CapacityError) as refused:
            service.start(workspace_id="ws-1", profile_id="fake")
        assert refused.value.status == 503 and refused.value.code == "CAPACITY"
        clock.advance(61)
        service.runner.check_idle()  # the first agent stops: a slot is free
        second = started(service)
        with pytest.raises(CapacityError):
            service.prompt(first.id, "text")  # it would start its agent again
        with pytest.raises(CapacityError):
            service.resume(first.id)
        assert service.get(second.id).state == SessionState.IDLE
    finally:
        service.stop_runner()


def test_a_turn_with_no_event_for_longer_than_600_seconds_ends_normally(tmp_path):
    clock = FakeClock()
    service = build(
        tmp_path, clock=clock, settings=RunnerSettings(idle_check_seconds=0)
    )
    service.start_runner("engine-1")
    try:
        session = started(service, "hold")
        turn = first_turn(service, session.id)
        wait_state(service, session.id, "running")
        clock.advance(601)
        assert service.runner.check_idle() == []
        clock.advance(3 * 3600)  # past the idle stop too: a turn runs
        assert service.runner.check_idle() == []
        assert service.get(session.id).state == SessionState.RUNNING
        release = tmp_path / "agents" / "anonymous" / session.id / "release"
        release.write_text("")
        end = wait_turn_end(service, session.id, turn)
        assert end.data["stop_reason"] == "end_turn"
        assert (
            of_kind(service, session.id, EventKind.TEXT)[-1].data["text"] == "released"
        )
    finally:
        service.stop_runner()


def test_a_start_that_fails_leaves_a_failed_session(tmp_path):
    async def broken(spec, end):
        raise RuntimeError("no such agent")

    service = build(tmp_path, transport=AgentTransportInMemoryAdapter(broken))
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="fake")
        wait_state(service, session.id, "failed")
        error = of_kind(service, session.id, EventKind.ERROR)[0]
        assert error.data["code"] == "start_failed"
        assert "no such agent" in error.data["stderr"]
        assert service.get(session.id).runner is None
        assert not service.runner.is_live(session.id)
        with pytest.raises(SessionClosedError):
            service.prompt(session.id, "text")
    finally:
        service.stop_runner()


def test_unknown_profile_and_session(service):
    with pytest.raises(ProfileNotFoundError):
        service.start(workspace_id="ws-1", profile_id="nope")
    with pytest.raises(SessionNotFoundError):
        service.get("nope")


def test_list_is_newest_first(service):
    first = started(service)
    second = started(service)
    page = service.list(limit=1)
    assert [s.id for s in page.items] == [second.id]
    assert [s.id for s in service.list(cursor=page.cursor).items] == [first.id]
    assert {s.id for s in service.list(state=SessionState.IDLE).items} == {
        first.id,
        second.id,
    }
    assert service.list(workspace_id="ws-2").items == []


def test_a_stream_has_no_gap_and_no_duplicate_when_live_messages_are_lost(tmp_path):
    publisher = LivePublisherInMemoryAdapter()
    dropped = {"n": 0}

    def drop(event):  # every third live message is lost
        dropped["n"] += 1
        return dropped["n"] % 3 == 0

    publisher.drop = drop
    service = build(tmp_path, publisher=publisher, stream_poll_seconds=0.2)
    service.start_runner("engine-1")
    try:
        session = started(service, "text tool diff plan usage")
        received = []
        with service.stream(session.id, after_seq=0) as stream:
            turn = first_turn(service, session.id)
            wait_turn_end(service, session.id, turn)
            wait_state(service, session.id, "idle")
            total = service.get(session.id).last_seq
            while len(received) < total:
                event = stream.read(timeout=5)
                assert event is not None
                received.append(event.seq)
        assert received == list(range(1, total + 1))
        # From a seq, as after a reconnect: the later events only.
        with service.stream(session.id, after_seq=total - 2) as stream:
            assert [stream.read(timeout=2).seq, stream.read(timeout=2).seq] == [
                total - 1,
                total,
            ]
            assert stream.read(timeout=0.3) is None
        service.close(session.id)
        with service.stream(session.id, after_seq=total) as stream:
            assert [e.data["state"] for e in stream] == ["closed"]  # then it ends
    finally:
        service.stop_runner()


def test_a_stream_read_keeps_its_deadline_when_the_store_is_slow(tmp_path):
    """Each store read takes longer than ``stream_poll_seconds``: a read with a
    timeout still returns at its deadline, not after one store read more."""
    import threading

    from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
        SessionStoreInMemoryAdapter,
    )

    class SlowStore(SessionStoreInMemoryAdapter):
        slow = False
        reads = 0

        def read_events(self, session_id, **options):
            if self.slow:
                self.reads += 1
                time.sleep(0.15)
            return super().read_events(session_id, **options)

    store = SlowStore()
    service = build(tmp_path, store=store, stream_poll_seconds=0.05)
    service.start_runner("engine-1")
    try:
        session = started(service)
        with service.stream(session.id) as stream:
            for _ in kinds(service, session.id):
                assert stream.read(timeout=2) is not None
            store.slow = True
            results: list = []
            reader = threading.Thread(
                target=lambda: results.append(stream.read(timeout=0.3)), daemon=True
            )
            began = time.monotonic()
            reader.start()
            reader.join(5)
            assert not reader.is_alive(), "read(timeout) kept reading the store"
            assert results == [None]
            assert time.monotonic() - began < 1.5
            assert store.reads <= 4  # with pauses, not one read after another
    finally:
        service.stop_runner()


def test_a_stream_read_with_timeouts_goes_on_after_a_quiet_period(tmp_path):
    """Short reads, a quiet time longer than ``stream_poll_seconds``, then live
    events: the stream still gives them (it reads the store, and goes on)."""
    service = build(tmp_path, stream_poll_seconds=0.3)
    service.start_runner("engine-1")
    try:
        session = started(service)
        with service.stream(session.id) as stream:
            start = [stream.read(timeout=2) for _ in kinds(service, session.id)]
            assert all(start)
            time.sleep(0.6)  # quiet: two poll periods
            assert stream.read(timeout=0.1) is None
            turn = service.prompt(session.id, "text")
            got: list = []
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                event = stream.read(timeout=0.1)
                if event is None:
                    continue
                got.append(event)
                if event.kind == EventKind.TURN_END:
                    break
        assert got and got[0].kind == EventKind.TURN_START
        assert got[-1].data == {"turn_id": turn, "stop_reason": "end_turn"}
        assert [e.seq for e in start + got] == list(range(1, len(start + got) + 1))
    finally:
        service.stop_runner()


def test_a_large_field_is_cut_and_marked(tmp_path):
    data = fit_event_data(
        {"tool_call_id": "t", "output": "x" * 10_000, "small": "y"}, 2_000
    )
    assert data["truncated"] is True and data["small"] == "y"
    assert len(data["output"]) < 2_000
    assert fit_event_data({"text": "ok"}, 2_000) == {"text": "ok"}
    assert fit_event_data({"t": "a\x00b", "n": 2**70}, 2_000) == {
        "t": "ab",
        "n": str(2**70),
    }

    service = build(
        tmp_path, settings=RunnerSettings(idle_check_seconds=0, max_event_bytes=300)
    )
    service.start_runner("engine-1")
    try:
        session = started(service, "diff")
        wait_turn_end(service, session.id, first_turn(service, session.id))
        user = of_kind(service, session.id, EventKind.USER_MESSAGE)[0]
        assert "truncated" not in user.data
    finally:
        service.stop_runner()


def test_waits_close_on_cancel_and_the_notifier_keys(tmp_path):
    waits = WaitNotifierRecordingAdapter()
    service = build(tmp_path, waits=waits)
    service.start_runner("engine-1")
    try:
        session = started(service, "question")
        question = wait_request(service, session.id, EventKind.QUESTION)
        key = f"agent_session/{session.id}/{question.data['request_id']}"
        assert waits.open_keys == {key}
        service.cancel(session.id)
        end = wait_turn_end(service, session.id, question.turn_id)
        assert end.data["stop_reason"] == "cancelled"
        assert waits.open_keys == set() and ("close", key) in waits.history
        answer = of_kind(service, session.id, EventKind.QUESTION_ANSWER)[0]
        assert answer.data["action"] == "cancel"
    finally:
        service.stop_runner()
