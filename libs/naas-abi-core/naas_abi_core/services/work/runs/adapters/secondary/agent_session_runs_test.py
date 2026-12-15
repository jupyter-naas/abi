"""`AgentSessionRuns.taken`: what the agent sessions recorded with each open request of a session, read from their
store (the same on every engine, and after a restart)."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Session,
    SessionNotFoundError,
    SessionState,
)
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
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
