"""`AgentSessionRuns.taken`: what the agent sessions recorded with each open request of a session, read from their
store (the same on every engine, and after a restart). `AgentSessionRunEvents`: the events that report a change."""

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    encode_event,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    Session,
    SessionEvent,
    SessionNotFoundError,
    SessionState,
)
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    AgentSessionRunEvents,
    AgentSessionRuns,
)

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 12, 1, tzinfo=UTC)


class Sessions:
    def __init__(self, *sessions: Session) -> None:
        self.sessions = {session.id: session for session in sessions}

    def get(self, session_id: str) -> Session:
        try:
            return self.sessions[session_id]
        except KeyError:
            raise SessionNotFoundError(session_id) from None


def a_session(**values) -> Session:
    return Session(
        id="s1",
        owner="usr_mia",
        workspace_id="ws-1",
        profile_id="fake",
        state=SessionState.WAITING,
        created_at=NOW,
        updated_at=NOW,
        last_activity_at=NOW,
        **values,
    )


def runs(*sessions: Session) -> AgentSessionRuns:
    return AgentSessionRuns(Sessions(*sessions), lambda w, p: f"{w}/{p}")


async def test_a_session_is_taken_when_each_of_its_open_requests_is():
    one = a_session(open_requests=(("r1", "permission"),), taken_requests=("r1",))

    assert await runs(one).taken("s1")


async def test_a_request_that_was_not_taken_keeps_the_session_the_agent_sessions():
    """The work service did not take the first request (no coordinator on then), then took the second: the first
    one's item is the agent sessions', so the session's wait is no item of the work service's."""
    two = a_session(
        open_requests=(("r1", "permission"), ("r2", "permission")),
        taken_requests=("r2",),
    )

    assert not await runs(two).taken("s1")
    # Its first request answered: the wait is the second one's, which the work service took.
    answered = replace(two, open_requests=(("r2", "permission"),))
    assert await runs(answered).taken("s1")


async def test_no_open_request_or_no_session_is_not_taken():
    assert not await runs(a_session()).taken("s1")
    assert not await runs().taken("s1")


class Bus:
    def __init__(self) -> None:
        self.handler: Any = None

    def subscribe(self, topic: str, key: str, handler: Any) -> None:
        self.handler = handler


@pytest.mark.parametrize(
    ("kind", "reported"),
    [
        (EventKind.STATUS, True),
        # A request that opens or is answered changes the open requests, and which of them were taken, also when the
        # session's state stays `waiting`.
        (EventKind.PERMISSION, True),
        (EventKind.QUESTION, True),
        (EventKind.PERMISSION_ANSWER, True),
        (EventKind.QUESTION_ANSWER, True),
        (EventKind.TEXT, False),
        (EventKind.TOOL_CALL, False),
    ],
)
def test_the_events_that_report_a_change_of_a_session(kind, reported):
    bus = Bus()
    heard: list[str] = []
    AgentSessionRunEvents(bus).follow(heard.append)

    bus.handler(encode_event(SessionEvent("s1", 3, NOW, kind, {"request_id": "r1"})))

    assert heard == (["s1"] if reported else [])
