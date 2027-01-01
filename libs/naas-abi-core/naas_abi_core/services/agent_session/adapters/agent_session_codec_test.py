"""Sessions, events, prompts and answers round-trip on the wire."""

from __future__ import annotations

from datetime import UTC, datetime

from naas_abi_proto.agent_session.v1 import agent_session_pb2 as pb

from naas_abi_core.services.agent_session.adapters.agent_session_codec import (
    answer_to_pb,
    content_to_pb,
    decode_frame,
    event_to_pb,
    pb_to_answer,
    pb_to_content,
    pb_to_event,
    pb_to_session,
    session_to_pb,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentInfo,
    Answer,
    EventKind,
    ImportMark,
    Session,
    SessionEvent,
    SessionState,
    SessionUsage,
    StartedFor,
    StopReason,
    TerminalLease,
    UsageWait,
)

T0 = datetime(2026, 12, 1, 12, 30, tzinfo=UTC)


def test_a_session_round_trips():
    session = Session(
        id="s-1",
        owner="usr_1",
        workspace_id="ws-1",
        profile_id="fake",
        state=SessionState.WAITING,
        created_at=T0,
        updated_at=T0,
        last_activity_at=T0,
        container="abi:nexus:organization/org-1/nexus:workspace/ws-1",
        title="First",
        acp_session_id="acp-1",
        agent=AgentInfo("fake", "1.0", 1, True),
        mode="default",
        current_turn_id="t-1",
        open_requests=(("r-1", "permission"),),
        last_seq=7,
        runner="engine-1",
        version=3,
    )
    assert pb_to_session(session_to_pb(session)) == session
    bare = session.but(container=None, acp_session_id=None, agent=None, runner=None)
    assert pb_to_session(session_to_pb(bare)) == bare


def test_the_requests_another_service_took_round_trip_with_their_request():
    session = Session(
        id="s-1",
        owner="usr_1",
        workspace_id="ws-1",
        profile_id="fake",
        state=SessionState.WAITING,
        created_at=T0,
        updated_at=T0,
        last_activity_at=T0,
        open_requests=(("r-1", "permission"), ("r-2", "question")),
        taken_requests=("r-2",),
    )
    message = session_to_pb(session)
    assert [r.taken for r in message.open_requests] == [False, True]
    assert pb_to_session(message) == session


def test_a_taken_over_session_carries_its_lease_and_never_its_import_mark():
    lease = TerminalLease(holder="usr_1", since=T0, writer="tab-2", browser_at=T0)
    session = Session(
        id="s-1",
        owner="usr_1",
        workspace_id="ws-1",
        profile_id="fake-tui",
        state=SessionState.TAKEN_OVER,
        created_at=T0,
        updated_at=T0,
        last_activity_at=T0,
        lease=lease,
        import_mark=ImportMark(count=3, digest="d" * 64),
    )
    wire = pb_to_session(session_to_pb(session))
    assert wire.lease == lease
    assert wire.import_mark is None  # the engine's own record
    quiet = lease.__class__(holder="usr_1", since=T0)
    assert pb_to_session(session_to_pb(session.but(lease=quiet))).lease == quiet


def test_a_waiting_session_carries_the_time_it_continues_only():
    session = Session(
        id="s-1",
        owner="usr_1",
        workspace_id="ws-1",
        profile_id="fake",
        state=SessionState.STOPPED,
        created_at=T0,
        updated_at=T0,
        last_activity_at=T0,
        credential="login-1",
        usage_wait=UsageWait(until=T0, continue_turn=True, resend_turn="t-1"),
    )
    wire = pb_to_session(session_to_pb(session))
    assert wire.usage_wait == UsageWait(until=T0)  # what it sends is the engine's
    assert wire.credential == "login-1"
    assert pb_to_session(session_to_pb(session.but(usage_wait=None))).usage_wait is None


def test_a_session_carries_its_usage_its_last_end_and_its_task():
    session = Session(
        id="s-1",
        owner="usr_1",
        workspace_id="ws-1",
        profile_id="fake",
        state=SessionState.IDLE,
        created_at=T0,
        updated_at=T0,
        last_activity_at=T0,
        usage=SessionUsage(0, 200_000, 0.0, "USD"),  # a zero is a value
        last_stop_reason=StopReason.ERROR,
        started_for=StartedFor(7, stage="In progress", agent="Build"),
    )
    assert pb_to_session(session_to_pb(session)) == session
    part = session.but(usage=SessionUsage(context_used=5), started_for=StartedFor(7))
    assert pb_to_session(session_to_pb(part)) == part
    old = session.but(usage=None, last_stop_reason=None, started_for=None)
    assert pb_to_session(session_to_pb(old)) == old


def test_an_event_keeps_its_integers_and_nested_values():
    event = SessionEvent(
        session_id="s-1",
        seq=2**40,
        at=T0,
        kind=EventKind.USAGE,
        data={"tokens": {"input": 2**60, "output": 3}, "cost": {"amount": 0.5}},
        turn_id="t-1",
    )
    assert pb_to_event(event_to_pb(event)) == event
    frame = pb.FollowFrame(events=[event_to_pb(event)], end=True)
    assert decode_frame(frame.SerializeToString()) == ([event], True)


def test_prompts_and_answers():
    assert pb_to_content(content_to_pb("hi")) == [{"type": "text", "text": "hi"}]
    # A block with no text stays without text: the service refuses it.
    assert pb_to_content(content_to_pb([{"type": "image"}])) == [{"type": "image"}]
    for answer in (
        Answer(option_id="allow"),
        Answer(action="accept", content={"question_1": "yes", "n": 2}),
        Answer(action="decline"),
    ):
        assert pb_to_answer(answer_to_pb(answer, pb.AnswerRequest())) == answer
