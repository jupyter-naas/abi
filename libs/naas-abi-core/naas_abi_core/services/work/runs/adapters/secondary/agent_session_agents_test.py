"""The profile a work agent's session starts: the coordinators' or the Masters' when the service names one, else its
provider's."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from naas_abi_core.engine.call_context import CallContext, use_call_context, user
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_agents import (
    AgentSessionAgents,
)
from naas_abi_core.services.work.runs.domain.models import (
    Phase,
    SessionFailure,
    SessionStart,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset


class Sessions:
    def __init__(self) -> None:
        self.profiles: list[str] = []
        self.efforts: list[str | None] = []

    def start(self, *, profile_id: str, effort: str | None, **_: Any) -> Any:
        self.efforts.append(effort)
        self.profiles.append(profile_id)
        return SimpleNamespace(id=f"s{len(self.profiles)}")


def _start(phase: Phase, run_id: str, effort: str | None = None) -> SessionStart:
    return SessionStart(
        run_id=run_id,
        workspace_id="ws-1",
        project_id=7,
        task_id=None,
        agent="coordinator",
        phase=phase,
        preset=AgentPreset("claude", effort=effort),
        label="Coordinator",
        brief="Hello.",
    )


async def _home(organisation: str) -> tuple[str, int] | None:
    return None


def _agents(
    sessions: Sessions,
    coordinator_profile: str | None = None,
    master_profile: str | None = None,
) -> AgentSessionAgents:
    return AgentSessionAgents(
        sessions,
        lambda workspace, project: f"{workspace}/work:project/{project}",
        lambda workspace: workspace,
        _home,
        {"claude": "claude-code"},
        coordinator_profile=coordinator_profile,
        master_profile=master_profile,
    )


@pytest.mark.parametrize(
    "profiles, expected",
    [
        ({}, ["claude-code", "claude-code"]),
        (
            {"coordinator_profile": "coordinator", "master_profile": "master"},
            ["coordinator", "master"],
        ),
        ({"coordinator_profile": "coordinator"}, ["coordinator", "claude-code"]),
    ],
)
def test_a_work_agent_starts_its_phase_s_profile_or_its_provider_s(profiles, expected):
    sessions = Sessions()
    agents = _agents(sessions, **profiles)

    async def both() -> None:
        await agents.start(_start(Phase.COORDINATOR, "c1"))
        await agents.start(_start(Phase.MASTER, "m1"))

    asyncio.run(both())
    assert sessions.profiles == expected


class CloningSessions:
    """What each start was given."""

    def __init__(self) -> None:
        self.starts: list[dict[str, Any]] = []

    def start(self, **kwargs: Any) -> Any:
        self.starts.append(kwargs)
        return SimpleNamespace(id=f"s{len(self.starts)}")


@pytest.mark.parametrize(
    "repository, cloned",
    [("acme/work", {"repository": "acme/work"}), (None, {})],
    ids=["a repository", "no repository"],
)
def test_a_master_s_session_starts_with_its_project_s_clone(repository, cloned):
    """The checkout where a Master's git runs for its project: the project's repository, cloned on its default branch
    in the Master's own sandbox. A coordinator's session starts with no clone."""
    sessions = CloningSessions()
    asked: list[tuple[str, int]] = []

    def repository_of(workspace: str, project: int) -> str | None:
        asked.append((workspace, project))
        return repository

    agents = AgentSessionAgents(
        sessions,
        lambda workspace, project: f"{workspace}/work:project/{project}",
        lambda workspace: workspace,
        _home,
        repository_of=repository_of,
    )

    async def both() -> None:
        await agents.start(_start(Phase.MASTER, "m1"))
        await agents.start(_start(Phase.COORDINATOR, "c1"))

    asyncio.run(both())
    master, coordinator = sessions.starts
    assert {k: master[k] for k in ("repository", "branch") if k in master} == cloned
    assert not {"repository", "branch", "cut_from"} & set(coordinator)
    assert asked == [("ws-1", 7)]


def test_a_coordinator_and_a_master_start_with_their_recipe_s_effort():
    sessions = Sessions()
    agents = _agents(sessions)

    async def starts() -> None:
        await agents.start(_start(Phase.MASTER, "m1", "high"))
        await agents.start(_start(Phase.COORDINATOR, "c1", "max"))
        await agents.start(_start(Phase.COORDINATOR, "c2"))

    with use_call_context(CallContext(principal=user("usr_mia"))):
        asyncio.run(starts())
    assert sessions.efforts == ["high", "max", None]


class Placed:
    """An agent session service where session `s1` exists in a workspace's container: its resume says not found (as
    IAM says to a caller that may not resume it), the work service's account finds none (it reads only under a
    `work:project`), and the agent's account reads it, unless `gone`."""

    def __init__(self, gone: bool) -> None:
        self.gone = gone
        self.readers: list[str] = []

    def resume(self, session_id: str, *, effort: str | None = None) -> None:
        from naas_abi_core.services.agent_session.AgentSessionPorts import (
            SessionNotFoundError,
        )

        raise SessionNotFoundError(session_id)

    def get(self, session_id: str) -> Any:
        from naas_abi_core.engine.call_context import current_call_context
        from naas_abi_core.services.agent_session.AgentSessionPorts import (
            SessionNotFoundError,
        )
        from naas_abi_core.services.iam.roles import WORK_ACCOUNT

        reader = current_call_context().principal.name or ""
        self.readers.append(reader)
        if self.gone or reader == WORK_ACCOUNT:
            raise SessionNotFoundError(session_id)
        return SimpleNamespace(id=session_id)


@pytest.mark.parametrize("gone", [False, True])
def test_a_workspace_coordinator_s_session_not_found_is_gone_only_when_its_account_finds_none(
    gone,
):
    """The work service's account does not read a session in a workspace's container: its "not found" alone never
    drops a workspace coordinator's live conversation. Gone only when the agent's account finds none either."""
    from naas_abi_core.engine.call_context import (
        CallContext,
        Principal,
        use_call_context,
    )
    from naas_abi_core.services.work.runs.domain.models import (
        SessionFailed,
        SessionGone,
    )

    sessions = Placed(gone)
    agents = _agents(sessions)  # type: ignore[arg-type]
    account = CallContext(
        principal=Principal(id="sa_agent", kind="service_account", name="agent"),
        on_behalf_of=Principal(id="usr_mia", kind="user"),
    )
    with use_call_context(account), pytest.raises(SessionFailed) as refused:
        asyncio.run(agents.resume("s1", ""))
    assert isinstance(refused.value, SessionGone) is gone
    assert "agent" in sessions.readers


class FailedSessions:
    """A session whose agent never started: its last `error` event says why, as the agent session service writes it.
    `readable` False: the caller may not read it."""

    def __init__(self, events: list[Any], readable: bool = True) -> None:
        self._events = events
        self._readable = readable

    def get(self, session_id: str) -> Any:
        if not self._readable:
            from naas_abi_core.services.agent_session.AgentSessionPorts import (
                SessionNotFoundError,
            )

            raise SessionNotFoundError(session_id)
        return SimpleNamespace(id=session_id, last_seq=len(self._events))

    def events(self, session_id: str, after_seq: int = 0, limit: int = 0) -> Any:
        return [e for e in self._events if e.seq > after_seq][:limit]


def _event(seq: int, kind: Any, **data: Any) -> Any:
    from datetime import UTC, datetime

    from naas_abi_core.services.agent_session.AgentSessionPorts import SessionEvent

    return SessionEvent("s1", seq, datetime.now(UTC), kind, data)


@pytest.mark.parametrize(
    ("code", "lasting"),
    [
        ("no_credential", True),
        ("login_not_offered", True),
        ("login_not_usable", True),
        # It says who made the call (a recovery not in person), not what the person has: the next start may work.
        ("login_not_in_person", False),
        ("sandbox_failed", False),
        (None, False),
    ],
)
def test_only_a_refusal_no_retry_clears_is_lasting(code, lasting):
    assert SessionFailure("It couldn't start", code).lasting is lasting


def test_why_a_work_agent_s_session_failed_is_its_last_error():
    """A coordinator or a Master that cannot start shows why: the message of its session's last `error` event (a
    start refused for want of a login names it). None with no error, or for a session the caller can't read."""
    from naas_abi_core.services.agent_session.AgentSessionPorts import EventKind

    why = "No login of yours can run this profile."
    events = [
        _event(1, EventKind.STATUS, state="starting"),
        _event(2, EventKind.ERROR, code="no_credential", message=why),
        _event(3, EventKind.STATUS, state="failed"),
    ]
    failure = asyncio.run(_agents(FailedSessions(events)).failure("s1"))  # type: ignore[arg-type]
    assert failure is not None
    assert (failure.reason, failure.code, failure.lasting) == (
        why,
        "no_credential",
        True,
    )
    assert (
        asyncio.run(_agents(FailedSessions(events[:1])).failure("s1")) is None  # type: ignore[arg-type]
    )
    assert (
        asyncio.run(
            _agents(FailedSessions(events, readable=False)).failure("s1")  # type: ignore[arg-type]
        )
        is None
    )


def test_a_session_that_clones_a_repository_makes_its_person_s_forge_user_first():
    """The clone's git token is the person's forge user's: the work service makes it before a Master's session that
    clones the project's repository starts, for the person the agent acts for. A session with no clone makes none.
    When it can't be made, nothing starts, and the start says why."""
    import dataclasses

    from naas_abi_core.engine.call_context import (
        current_call_context,
        service_account,
        use_call_context,
        user,
    )
    from naas_abi_core.services.work.runs.domain.models import SessionFailed

    made: list[tuple[str, str]] = []
    sessions = CloningSessions()

    def make(person: str, repository: str) -> None:
        made.append((person, repository))

    def agents(forge_user: Any) -> AgentSessionAgents:
        return AgentSessionAgents(
            sessions,
            lambda workspace, project: f"{workspace}/work:project/{project}",
            lambda workspace: workspace,
            _home,
            repository_of=lambda workspace, project: "acme/work",
            forge_user=forge_user,
        )

    context = dataclasses.replace(
        current_call_context(),
        principal=service_account("work-agent-master"),
        on_behalf_of=user("usr_mia"),
    )
    with use_call_context(context):
        asyncio.run(agents(make).start(_start(Phase.MASTER, "m1")))
        asyncio.run(agents(make).start(_start(Phase.COORDINATOR, "c1")))
    assert made == [("usr_mia", "acme/work")]  # with its access to the repository
    assert len(sessions.starts) == 2

    def refused(person: str, repository: str) -> None:
        raise ValueError("your account has no email")

    with use_call_context(context), pytest.raises(SessionFailed, match="no email"):
        asyncio.run(agents(refused).start(_start(Phase.MASTER, "m2")))
    assert len(sessions.starts) == 2
