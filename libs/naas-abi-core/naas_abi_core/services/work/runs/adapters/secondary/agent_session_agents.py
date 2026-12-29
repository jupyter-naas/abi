"""The agent sessions of the work agents (a coordinator, a thread's agent, a Master) on the `agent_session` service:
`Runs` for the sessions of `Phase.COORDINATOR` and `Phase.MASTER`, which work on no task (`AgentSessionAgents`), and
what the coordinators read of their person's run sessions (`AgentSessionRequests`, `AgentSessionOwners`).

**Who acts.** Every call of `AgentSessionAgents` is the caller's, as its `CallContext` gives it: the work host makes
each one as the agent's account on behalf of its person (`host/agent_accounts.py`, `AgentAccounts.acting`). So the
session belongs to the person, the `agent_session` service records the account as its starter, and IAM checks both the
account's policy and the person's rights. A read of the state, a stop and a cancel are the caller's too: the account
reads and cancels its own sessions in its reach, where the work service's account reads only the sessions under a
`work:project`.

**Where.** A project coordinator's session is placed in its project; a workspace coordinator's in its workspace; an
organisation coordinator's in the home project of Settings › Coordinators (`home(organisation)`); a Master's in its
project (the Masters' project, the home project). The offer of that place's workspace applies: the `agent_session`
service checks it at the start.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any

from naas_abi_core.engine.call_context import as_service_account, inside
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    CLEAN_STOPS,
    FINAL_STATES,
    Answer,
    EventKind,
    SessionNotFoundError,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    SessionState as AgentState,
)
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    AgentSessionRuns,
    _as_account,
    _as_caller,
    _failing,
    _not_found,
    run_state,
)
from naas_abi_core.services.work.runs.domain.models import (
    Phase,
    SessionFailed,
    SessionFailure,
    SessionStart,
    SessionStarted,
    SessionState,
    SessionUnavailable,
)

log = logging.getLogger(__name__)

NOT_AN_AGENT = "Only the agent sessions of coordinators and Masters start here."
NO_HOME = (
    "The organisation coordinators run in the home project of Settings › Coordinators: an Org Admin chooses it "
    "first."
)
NO_PLACE = "A coordinator's agent session starts in a project or a workspace: this start names neither."
NOT_THE_AGENTS = "This agent session is not one the work agent's account reads."
NO_REQUEST = "The agent session has no open request to answer."
NOT_OPEN = (
    "Request {request} is not open any more: it was answered or closed. Read the session again with "
    "`coordinator_session` before you answer."
)
UNCLEAR = "The answer names none of the request's options: {options}."
REQUESTS = (EventKind.PERMISSION, EventKind.QUESTION)
# The events of a run session that `session` reads at most, newest last.
MAX_EVENTS = 200
# The last events of a session that ended, where the error it ended on is: an error that ends an agent is followed only
# by the end of its turn, its closed requests and its last status.
FAILURE_EVENTS = 50
# The states of a `status` event that say the agent is up: an error before it is over.
UP_STATES = frozenset(
    state.value
    for state in (
        AgentState.IDLE,
        AgentState.RUNNING,
        AgentState.WAITING,
        AgentState.TAKEN_OVER,
    )
)
# How long a session that was just resumed may still show as stopped, with nothing new written: the service answers a
# resume before it writes that the agent starts.
RESUME_GRACE = 60.0


class AgentSessionAgents(AgentSessionRuns):
    """`Runs` for the work agents' own sessions. `project_container(workspace_id, project_id)` and
    `workspace_container(workspace_id)`: the IAM containers where sessions are placed (sync, read in a worker thread).
    `home(organisation_id)`: the workspace and the project of the organisation's home project, None while none is
    chosen. `profiles`: the profile of each agent provider. `coordinator_profile` and `master_profile`: the profile every
    coordinator's (a thread's too) or Master's session starts, whatever its provider; when None, its provider's. Such a
    profile names the tool group `coordinator` or `master`: its agent then calls its operations as MCP tools.
    `repository_of(workspace_id, project_id)`: the project's `source_control` repository (sync, read in the worker
    thread). A Master's session starts with its project's repository cloned on its default branch: the checkout where
    `master.git` runs for a project (`SandboxMasterGit`). A coordinator's starts with no clone."""

    def __init__(
        self,
        sessions: Any,
        project_container: Callable[[str, int], str],
        workspace_container: Callable[[str], str],
        home: Callable[[str], Awaitable[tuple[str, int] | None]],
        profiles: Mapping[str, str] | None = None,
        *,
        coordinator_profile: str | None = None,
        master_profile: str | None = None,
        repository_of: Callable[[str, int], str | None] | None = None,
        forge_user: Callable[[str, str], None] | None = None,
    ) -> None:
        super().__init__(
            sessions,
            project_container,
            profiles,
            repository_of=repository_of,
            forge_user=forge_user,
        )
        self._workspace_container = workspace_container
        self._home = home
        self._phase_profiles = {
            Phase.COORDINATOR: coordinator_profile,
            Phase.MASTER: master_profile,
        }
        # The sessions resumed here: their newest event at that time, and when.
        self._resumed: dict[str, tuple[int, float]] = {}

    async def start(self, spec: SessionStart) -> SessionStarted:
        if (known := self._by_run.get(spec.run_id)) is not None:
            return known
        if spec.task_id is not None or spec.phase not in (
            Phase.COORDINATOR,
            Phase.MASTER,
        ):
            raise SessionFailed(NOT_AN_AGENT)
        workspace_id, container_of = await self._place(spec)
        profile = self._phase_profiles[spec.phase] or self.profile_of(
            spec.preset.provider
        )

        def start() -> Any:
            clone: dict[str, Any] = {}
            if (
                spec.phase is Phase.MASTER
                and self._repository_of is not None
                and spec.project_id is not None
                and spec.workspace_id is not None
            ):
                repository = self._repository_of(spec.workspace_id, spec.project_id)
                if repository:
                    clone = {"repository": repository}
                    self._ensure_forge_user(repository)
            with inside(container_of()):
                return self._sessions.start(
                    workspace_id=workspace_id,
                    profile_id=profile,
                    title=spec.label,
                    prompt=_first_prompt(spec),
                    effort=spec.preset.effort or None,
                    **clone,
                )

        session = await _as_caller(start)
        started = SessionStarted(session.id)
        self._remember(spec.run_id, started)
        return started

    async def resume(
        self,
        session_id: str,
        prompt: str,
        task_id: int | None = None,
        effort: str | None = None,
    ) -> SessionStarted:
        try:
            before = await self._session(session_id)
        except SessionUnavailable:
            before = None  # no telling: the resume says it itself
        if before is not None and before.state == AgentState.STOPPED:
            self._resumed[session_id] = (before.last_seq, time.monotonic())
        try:
            return await super().resume(session_id, prompt, task_id, effort)
        except SessionFailed:
            self._resumed.pop(session_id, None)
            raise

    def _starting(self, session: Any) -> bool:
        """A stopped session just resumed here, whose start is not written yet: its last error is the one before."""
        if (resumed := self._resumed.get(session.id)) is None:
            return False
        seq, at = resumed
        if (
            session.state == AgentState.STOPPED
            and session.last_seq <= seq
            and time.monotonic() - at < RESUME_GRACE
        ):
            return True
        del self._resumed[session.id]
        return False

    async def _gone(self, session_id: str) -> bool:
        """A work agent's session may be in a workspace's container (a workspace coordinator's), which the work
        service's account does not read: it is gone only when the account and the caller (the agent's account, which
        reads its own sessions in its reach) both find no such session. Any other answer keeps the conversation.

        The caller's read is made in the same context as the resume that failed: it tells a transient "not found"
        from a lasting one, not a missing right from a missing session. A caller that lacks the read right for longer
        (its account's reach narrowed, its person's rights gone) gets "gone", and its next start is a fresh
        conversation. That case is accepted: the rights check halts such a coordinator (`check_rights`), so nothing
        starts it until its person switches it on again."""
        read = lambda: self._sessions.get(session_id)
        return await _not_found(_as_account, read) and await _not_found(
            _as_caller, read
        )

    async def _place(self, spec: SessionStart) -> tuple[str, Callable[[], str]]:
        """The workspace whose offer applies, and the container the session is placed in."""
        if spec.project_id is not None and spec.workspace_id is not None:
            workspace_id, project_id = spec.workspace_id, spec.project_id
            return workspace_id, lambda: self._project_container(
                workspace_id, project_id
            )
        if spec.workspace_id is not None:
            workspace_id = spec.workspace_id
            return workspace_id, lambda: self._workspace_container(workspace_id)
        if spec.organisation_id is None:
            raise SessionFailed(NO_PLACE)
        home = await self._home(spec.organisation_id)
        if home is None:
            raise SessionFailed(NO_HOME)
        workspace_id, project_id = home
        return workspace_id, lambda: self._project_container(workspace_id, project_id)

    async def cancel(self, session_id: str) -> None:
        await _as_caller(lambda: self._sessions.cancel(session_id))

    async def stop(self, session_id: str) -> None:
        """Its turn cancelled: the session stays open until the `agent_session` service stops its idle agent, and a
        start resumes it. One ended already is nothing to stop; one that is gone too."""
        state = await self.state(session_id)
        if state is None or state.ended:
            return
        await self.cancel(session_id)

    async def close(self, session_id: str) -> bool:
        """Its agent stops, its waits close and its sandbox is removed (`AgentSessions.close`): it never resumes.
        Whether it closed one still open. Read as the service reads it, not as `state` does: one it stopped when idle
        (`stopped`, which `state` reads `CLOSED`) keeps its sandbox for a resume, so it closes too. One closed already,
        failed, or gone, is nothing to close."""
        session = await self._session(session_id)
        if session is None or session.state in FINAL_STATES:
            return False
        await _as_caller(lambda: self._sessions.close(session_id))
        return True

    async def _session(self, session_id: str) -> Any:
        """The session, read as the caller; None when the service doesn't know it."""
        try:
            return await _as_caller(lambda: self._sessions.get(session_id))
        except SessionUnavailable:
            raise
        except SessionFailed as failed:
            if isinstance(failed.__cause__, SessionNotFoundError):
                return None
            raise SessionUnavailable(str(failed)) from failed.__cause__

    async def state(self, session_id: str) -> SessionState | None:
        session = await self._session(session_id)
        if session is None:
            return None
        if self._starting(session):
            return SessionState.STARTING
        return run_state(session.state)

    async def failure(self, session_id: str) -> SessionFailure | None:
        """Why the session failed or stopped: the message and the code of its last `error` event after its agent was
        last up (a start refused for want of a login says why), read as the caller. None for a session that runs, one
        closed, and one that stopped with no error since (an idle stop, a restart). What its last stop says decides
        first (`CLEAN_STOPS`): a prompt that the offer refuses writes an error with no status, its agent stays up, and
        the idle stop that comes later is no stop on that error. Raises SessionUnavailable when it can't be read."""

        def read() -> SessionFailure | None:
            session = self._sessions.get(session_id)
            if session.state not in (AgentState.STOPPED, AgentState.FAILED):
                return None
            events = self._sessions.events(
                session_id,
                after_seq=max(0, session.last_seq - FAILURE_EVENTS),
                limit=FAILURE_EVENTS,
            )
            for event in reversed(list(events)):
                if event.kind is EventKind.STATUS and (
                    event.data.get("state") in UP_STATES
                    or event.data.get("detail") in CLEAN_STOPS
                ):
                    return None
                if event.kind is EventKind.ERROR:
                    return SessionFailure(
                        str(event.data.get("message") or "").strip() or None,
                        str(event.data.get("code") or "") or None,
                        str(event.data.get("sandbox") or "") or None,
                    )
            return None

        try:
            return await _as_caller(read)
        except SessionUnavailable:
            raise
        except SessionFailed as failed:
            raise SessionUnavailable(
                f"Why agent session {session_id} ended was not read: {failed}"
            ) from failed


def _first_prompt(spec: SessionStart) -> str:
    return f"{spec.instructions}\n\n{spec.brief}" if spec.instructions else spec.brief


class AgentSessionRequests:
    """A run session's open request and its latest events, and the answer to that request, as the coordinator reads
    and answers them (`board_task_agents.SessionRequests`): as the caller, the coordinator's account on behalf of its
    person, who owns the session. LookupError for a session the caller does not see; ValueError for an answer the
    request does not take."""

    def __init__(self, sessions: Any) -> None:
        self._sessions = sessions

    async def session(self, session_id: str, events: int) -> str:
        def read() -> str:
            session = self._sessions.get(session_id)
            after = max(0, session.last_seq - min(max(events, 1), MAX_EVENTS))
            read_events = self._sessions.events(
                session_id, after_seq=after, limit=MAX_EVENTS
            )
            return _described(session, read_events)

        return await _reading(read)

    async def answer(self, session_id: str, request_id: str, answer: str) -> None:
        """Answers the open request `request_id`, the one the coordinator read: never another one that opened since."""

        def answered() -> None:
            session = self._sessions.get(session_id)
            if not session.open_requests:
                raise ValueError(NO_REQUEST)
            kind = dict(session.open_requests).get(request_id)
            if kind is None:
                raise ValueError(NOT_OPEN.format(request=request_id))
            asked = _request_event(
                self._sessions.events(
                    session_id,
                    after_seq=max(0, session.last_seq - MAX_EVENTS),
                    limit=MAX_EVENTS,
                ),
                request_id,
            )
            self._sessions.answer(session_id, request_id, _answer(kind, asked, answer))

        await _reading(answered)


async def _reading(call: Callable[[], Any]) -> Any:
    """`call` as the caller, in a worker thread: a session it does not see is LookupError; a refusal of an answer is
    ValueError."""

    def run() -> Any:
        try:
            return _failing(call)
        except SessionFailed as failed:
            if isinstance(failed.__cause__, SessionNotFoundError):
                raise LookupError(str(failed)) from failed.__cause__  # noqa: TRY004
            raise ValueError(str(failed)) from failed.__cause__

    return await asyncio.to_thread(run)


def _request_event(events: Iterable[Any], request_id: str) -> Any | None:
    for event in events:
        if event.kind in REQUESTS and event.data.get("request_id") == request_id:
            return event
    return None


def _answer(kind: str, asked: Any | None, answer: str) -> Answer:
    """A permission takes one of its options: its number (from 1), its id or its name. A question takes the text as
    its answer (`{"answer": text}`), or declines with "decline"."""
    text = answer.strip()
    if kind == EventKind.PERMISSION.value:
        options = list(asked.data.get("options") or []) if asked is not None else []
        if text.isdigit() and 1 <= int(text) <= len(options):
            return Answer(option_id=str(options[int(text) - 1]["id"]))
        for option in options:
            if text.lower() in (str(option["id"]).lower(), str(option["name"]).lower()):
                return Answer(option_id=str(option["id"]))
        raise ValueError(
            UNCLEAR.format(
                options=", ".join(
                    f"{n}. {o['name']}" for n, o in enumerate(options, start=1)
                )
                or "none"
            )
        )
    if text.lower() in ("decline", "cancel"):
        return Answer(action="decline" if text.lower() == "decline" else "cancel")
    return Answer(action="accept", content={"answer": text})


def _described(session: Any, events: Iterable[Any]) -> str:
    """The open request first (its title and options), then the events, one line each."""
    events = list(events)
    lines: list[str] = []
    for request_id, kind in session.open_requests:
        asked = _request_event(events, request_id)
        title = asked.data.get("title") or asked.data.get("message") if asked else ""
        lines.append(f"Asks ({kind}, request {request_id}): {title or 'a request'}")
        for number, option in enumerate(
            (asked.data.get("options") or []) if asked else [], start=1
        ):
            lines.append(f"  {number}. {option.get('name')}")
    lines.append(f"State: {session.state.value}")
    for event in events:
        text = event.data.get("text") or event.data.get("title") or ""
        lines.append(f"{event.seq} {event.kind.value}: {str(text)[:300]}".rstrip(": "))
    return "\n".join(lines)


class AgentSessionOwners:
    """The person each agent session belongs to, read once as the work service's account (a session's owner never
    changes): for the coordinators, whose operations act only on their person's sessions. A session it may not read,
    or one that is gone, is left out."""

    def __init__(self, sessions: Any) -> None:
        self._sessions = sessions
        self._known: dict[str, str] = {}

    async def owners(self, session_ids: set[str]) -> dict[str, str]:
        missing = [s for s in session_ids if s not in self._known]
        if missing:

            def read() -> dict[str, str]:
                found: dict[str, str] = {}
                with as_service_account(WORK_ACCOUNT):
                    for session_id in missing:
                        try:
                            found[session_id] = self._sessions.get(session_id).owner
                        except Exception as unknown:  # noqa: BLE001 - not known: left out
                            log.debug(
                                "work: no owner read for %s: %r", session_id, unknown
                            )
                return found

            self._known.update(await asyncio.to_thread(read))
        return {s: self._known[s] for s in session_ids if s in self._known}

    async def owner(self, session_id: str) -> str | None:
        return (await self.owners({session_id})).get(session_id)
