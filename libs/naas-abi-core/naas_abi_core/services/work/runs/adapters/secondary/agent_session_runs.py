"""The agent sessions of runs on the `agent_session` service: `Runs` (`AgentSessionRuns`) and what reports their
states (`AgentSessionRunEvents`, the `RunEvents` port's binding).

**Who acts.**

- A start, a resume and a prompt are the caller's, as its `CallContext` gives it: the session belongs to the person
  the run acts for (the call's user), and is placed under the task's project
  (`.../nexus:workspace/W/work:project/P/agent_session:session/<owner>/<id>`). The `agent_session` service checks
  `StartSession`, `UseProfile`, the offer of the project's workspace and that person's own use of the feature
  (`OfferCheck.caller_may_use`) as that person; a resume and a prompt check that use again. A call for no person starts nothing. Only the
  session's owner resumes or prompts it: anyone else's call fails (`SessionFailed`).
- A cancel, a stop, a read of the state and a read of the events (`events`) are the work service's account's (`work`, `builtin.work`): it holds
  `GetSession`, `ReadEvents` and `Cancel` on the sessions under a `work:project`, and no other `agent_session` action.
  A stop ends the session's agent (`AgentSessions.stop`): its place is free at once, its sandbox stays, and it can be
  resumed. A terminal its owner holds goes on. A stop in a process that runs no agent fails with `SessionUnavailable`: nothing was done. So
  does a read of the state that does not reach the service: it is never "nothing to stop". An agent session is never
  deleted, so a stop that the account may not read the session for (a refusal, or "no such session", which is what
  IAM gives a caller that may not see it) fails with `SessionFailed`: it is never "ended already" either. A read of
  the state that is refused is `SessionUnavailable` (no telling); only "no such session" reads None.
- A refusal to a person who does not own the session says so (`NOT_THE_OWNER`) for the caller's own calls. A call as
  the account, and each refusal over NATS (a plain `PermissionDeniedError`), gives the service's own text.

**A full engine.** The `agent_session` service refuses a start or a resume over its limit of live agents: `NoPlace`,
and nothing was made. The stage engine then has the run wait. A read of the work service's own that fails before the
call is `NotAsked`: the call was not made.

**The clone.** With `repository_of` (the project's `source_control` repository id, `<owner>/<name>` or
`<forge>:<owner>/<name>`), a run on a branch starts its session with that repository cloned into its sandbox, on the
run's branch: checked out when the remote has it, else made from the first branch of `cut_points(spec)` that the remote
has (the family branch, then the branch the task is cut from), or the start fails. The sandbox's git credential is the
`coding_environment` service's (see its `AGENTS.md`, "Git on each forge"): the agent commits and pushes the branch from
the sandbox. The reported base is the one asked for: the sandbox cut from it or failed. A subtask's is its family
branch, also while the remote has none (the first subtask that lands makes it), and `family_base` is where that branch
is cut from. A project with no repository starts with no clone and reports no base (`SessionStarted.cloned`).

**The setup command.** The first prompt of a session with a clone asks its agent to run the project's setup command
before anything else (`_first_prompt`): this service runs it nowhere, and a start never waits for it or fails on it.

**Profiles.** A run's agent session starts the `agent_session` profile its agent's provider names in `profiles`
(`claude` -> `claude-code`), else the profile whose id is the provider's. The profile chooses the model: the
workspace's offer is checked by the `agent_session` service.

**The recipient.** `recipient(spec)` says, before a start, whose session it makes and the keys it could give them: the
filled slots of the profile the start names, read as that person where the start reads it, that they may `Use` in the
project's container (`usable`, the check of the delivery). Names only. The start may give fewer: a person's own login
replaces the organisation's key. It also says whether the start would clone the project's repository (`clones`).

**States.** `stopped` (no live agent: it stopped when idle, or the engine restarted) and `closed` are an ended session
to the stage engine (`SessionState.CLOSED`); a resume starts its agent again.

**Reports.** `AgentSessionRunEvents` subscribes once to the `agent_session` bus topic (every routing key) and gives the
session id of each `status` event (a turn started or ended, a request opened, the session stopped or failed) to its
callback. Delivery is at least once and in no set order, and a message can be lost: the reader acts on the state it
reads then, not on the event's, and reads every live session again from time to time (`RunService.follow_up`).
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import re
from collections import OrderedDict
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import AbstractContextManager, nullcontext
from typing import Any

from naas_abi_core.engine.call_context import (
    as_service_account,
    call_subject,
    current_call_context,
    inside,
    vouched_by_first_party,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    TOPIC,
    decode_event,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    CLEAN_STOPS,
    FINAL_STATES,
    START_FAILED,
    AgentSessionError,
    CapacityError,
    EventKind,
    NotOwnerError,
    OfferNotReadError,
    ServiceNotRunningError,
    SessionClosedError,
    SessionEventStream,
    SessionNotFoundError,
    StartedFor,
    TurnRunningError,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    SessionState as AgentState,
)
from naas_abi_core.services.agent_session.SessionCredentials import (
    AskedBy,
    asked_by,
    current_asked,
    follows,
)
from naas_abi_core.services.iam.IAMPorts import IAMError, PermissionDeniedError
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.work.runs.domain.models import (
    Asker,
    NoPlace,
    NotAsked,
    OfferNotRead,
    Phase,
    Recipient,
    SessionBlocked,
    SessionFailed,
    SessionFailure,
    SessionGone,
    SessionStart,
    SessionStarted,
    SessionState,
    SessionUnavailable,
)

log = logging.getLogger(__name__)

NO_PERSON = "A run's agent session starts for a person: this call acts for none."
NOT_THE_OWNER = (
    "Only the person this run's agent session belongs to resumes it or prompts it."
)
NO_TASK = "Only the agent sessions of tasks start here."
NOT_ASKED = "The work service could not read the task's project: {reason}"
RIGHT_NOT_READ = (
    "The work service could not read whether you may start agents on the task: {reason}"
)
MAY_NOT_START_IT = "You may not start agents on this task any more, so the agent you asked for did not start."
MAY_NOT_START = (
    "You may not start agents on this task any more. The next agent starts in your name and on your login, so it did "
    "not start."
)
# The refusals of `agent_session:StartSession` say the action and a container, or that there is no such session.
NO_RIGHT = "You may not start agents on this task, so its agent did not start: ask an administrator of the workspace."
NO_RIGHT_OF_THE_KEY = (
    "The key that asked for this start may not start agents, so the agent did not start: start it with your own "
    "sign-in, or with a key that may."
)
NO_RIGHT_OF_AN_ACCOUNT = "You, or the coordinator that asked for this start, may not start agents on this task, so its agent did not start."
# The last events of a session that ended, where the error it ended on is: an error that ends an agent is followed only
# by the end of its turn, its closed requests and its last status.
FAILURE_EVENTS = 50
NOT_READ = "The work service cannot read this agent session, so it was not stopped."
# The starts a repeat is answered for: a repeat comes soon after its start (a retry).
REMEMBERED_STARTS = 1024

# Before the brief of a run that has a clone, when its project has a setup command. `failed`: `SETUP_FAILED_BUILD` for
# an agent that builds; for any other (a reviewer, the landing agent), whose brief lets it change no file of the work,
# `SETUP_FAILED_READ`.
SETUP_FIRST = """Before any other work, run this project's setup command once, at the top of your checkout:

{command}

If it fails, {failed} Then do the work below."""
SETUP_FAILED_BUILD = "correct the cause if you can, and say in a note on the task that it failed and what you did."
SETUP_FAILED_READ = "change no file of the repository to correct it: say in a note on the task that it failed, and how."

_STATES: dict[AgentState, SessionState] = {
    AgentState.STARTING: SessionState.STARTING,
    AgentState.IDLE: SessionState.IDLE,
    AgentState.RUNNING: SessionState.RUNNING,
    AgentState.WAITING: SessionState.WAITING,
    # The owner works in the agent's own TUI: busy, not ended. A prompt waits
    # for the give-back (the agent session refuses it with TAKEN_OVER).
    AgentState.TAKEN_OVER: SessionState.RUNNING,
    AgentState.STOPPED: SessionState.CLOSED,
    AgentState.CLOSED: SessionState.CLOSED,
    AgentState.FAILED: SessionState.FAILED,
}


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
# The states of a session that runs no agent: its place is free.
FREED = frozenset(
    state.value for state in (AgentState.STOPPED, AgentState.CLOSED, AgentState.FAILED)
)


def run_state(state: AgentState) -> SessionState:
    """An agent session's state, as the stage engine reads it."""
    return _STATES[state]


class AgentSessionRuns:
    """`Runs` on the `agent_session` service (`AgentSessions`: the service in process, or its client).
    `project_container(workspace_id, project_id)`: the IAM container of a project, where its runs' sessions are
    placed. `profiles`: the profile of each agent provider. `forge_user(person, repository)`: makes the person's forge
    user, which the clone of a repository needs, and gives it the access to `repository` IAM lets the person have,
    before a session that clones one starts (sync, in the worker thread; it raises why it can't).
    `usable(person, container, keys)`: the keys of these the person may `Use` in the container now (sync, in a worker
    thread; it raises when it can't tell); None: each counts (no secret service to ask). `may_start(task_id)`: whether
    the caller's person may start runs on the task now (sync, in a worker thread; it raises when it can't tell): asked
    for a start that an agent's move caused on that person's login, and for one by hand that waited (`ask_right`);
    None: not asked."""

    def __init__(
        self,
        sessions: Any,
        project_container: Callable[[str, int], str],
        profiles: Mapping[str, str] | None = None,
        repository_of: Callable[[str, int], str | None] | None = None,
        forge_user: Callable[[str, str], None] | None = None,
        usable: Callable[[str, str, Sequence[str]], Collection[str]] | None = None,
        may_start: Callable[[int], bool] | None = None,
    ) -> None:
        self._sessions = sessions
        self._project_container = project_container
        self._profiles = dict(profiles or {})
        self._repository_of = repository_of
        self._forge_user = forge_user
        self._usable = usable
        self._may_start = may_start
        # What each run started here lately gave: a repeat of a start gives it again.
        self._by_run: OrderedDict[str, SessionStarted] = OrderedDict()

    def profile_of(self, provider: str) -> str:
        return self._profiles.get(provider, provider)

    async def start(self, spec: SessionStart) -> SessionStarted:
        if (known := self._by_run.get(spec.run_id)) is not None:
            return known
        if spec.task_id is None or spec.project_id is None or spec.workspace_id is None:
            raise SessionFailed(NO_TASK)
        if current_call_context().user is None:
            raise SessionFailed(NO_PERSON)
        workspace_id, project_id = spec.workspace_id, spec.project_id
        profile = self.profile_of(spec.preset.provider)

        def start() -> tuple[Any, bool, tuple[str, ...] | None]:
            try:
                repository = self._repository(spec)
                container = self._project_container(workspace_id, project_id)
            except Exception as error:
                raise NotAsked(NOT_ASKED.format(reason=error)) from error
            clone: dict[str, Any] = (
                {
                    "repository": repository,
                    "branch": spec.branch,
                    "cut_from": cut_points(spec),
                }
                if repository
                else {}
            )
            if repository:
                self._ensure_forge_user(repository)
            with inside(container), _asked(spec.asker):
                self._check_right(spec.task_id, spec.ask_right)
                with _no_right_in_words():
                    session = self._sessions.start(
                        workspace_id=workspace_id,
                        profile_id=profile,
                        title=spec.label,
                        prompt=_first_prompt(spec, cloned=bool(repository)),
                        effort=spec.preset.effort or None,
                        started_for=_started_for(spec),
                        **clone,
                    )
                keys = self._secret_keys(session, profile, workspace_id)
            return session, bool(clone), keys

        session, cloned, keys = await _as_caller(start)
        started = _started(session.id, spec) if cloned else SessionStarted(session.id)
        started = dataclasses.replace(started, secret_keys=keys)
        self._remember(spec.run_id, started)
        return started

    async def recipient(self, spec: SessionStart) -> Recipient:
        person = current_call_context().user
        if person is None or spec.workspace_id is None or spec.project_id is None:
            return Recipient(person.id if person is not None else None, None)
        clones = await asyncio.to_thread(self._clones, spec)
        owner, workspace_id, project_id = person.id, spec.workspace_id, spec.project_id
        profile = self.profile_of(spec.preset.provider)

        def keys() -> tuple[str, ...]:
            container = self._project_container(workspace_id, project_id)
            with inside(container):
                view = self._sessions.get_profile(profile, workspace_id=workspace_id)
            slots = _filled(view.profile.spec.secrets.values())
            if not slots or self._usable is None:
                return slots
            may = set(self._usable(owner, container, slots))
            return tuple(key for key in slots if key in may)

        try:
            return Recipient(owner, await asyncio.to_thread(keys), clones)
        except Exception:  # not read: recorded as not known, and the landing decides
            log.warning(
                "work: the secrets that the start of %s could give were not read",
                spec.run_id,
                exc_info=True,
            )
            return Recipient(owner, None, clones)

    def _repository(self, spec: SessionStart) -> str | None:
        """The repository a start clones: its project's, for a run on a branch. None: it clones none."""
        if self._repository_of is None or not spec.branch:
            return None
        assert spec.workspace_id is not None and spec.project_id is not None
        return self._repository_of(spec.workspace_id, spec.project_id)

    def _clones(self, spec: SessionStart) -> bool:
        """Whether a start would clone a repository. One that can't be read counts as one it clones: the landing never
        takes work that may be on a branch for work that is nowhere else."""
        try:
            return bool(self._repository(spec))
        except Exception:
            log.warning(
                "work: the repository that %s would clone was not read",
                spec.run_id,
                exc_info=True,
            )
            return True

    async def asker(self, workspace_id: str, project_id: int) -> Asker | None:
        """None too when the service runs in another process: a start that waited can't tell it who asked. A project
        that can't be read is an error: its person's logins would count as not offered there."""
        read = getattr(self._sessions, "who_asks", None)
        if read is None:
            return None

        def asks() -> Asker | None:
            try:
                container = self._project_container(workspace_id, project_id)
            except Exception as error:
                raise NotAsked(NOT_ASKED.format(reason=error)) from error
            asked = read(container)
            if asked is None:
                return None
            return Asker(asked.logins, asked.account, asked.account_name, asked.login)

        return await asyncio.to_thread(asks)

    def follows(self, session_id: str) -> AbstractContextManager[None]:
        """Nothing when the service runs in another process: an agent's call then asks for no login, as its session is
        served there too (ABI's MCP route runs on the engine that serves both services)."""
        read = getattr(self._sessions, "agent_asks", None)
        return follows(None if read is None else read(session_id))

    def _check_right(self, task_id: int | None, ask_right: bool) -> None:
        """A start that the move of a task's agent asked for, on its person's login, and one by hand that waited
        (`ask_right`) need that person's right to start runs on the task, as it is now (sync, in the call's context)."""
        asked = current_asked()
        followed = asked is not None and asked.login is not None
        if not (followed or ask_right):
            return
        if self._may_start is None or task_id is None:
            return
        try:
            allowed = self._may_start(task_id)
        except Exception as error:
            raise NotAsked(RIGHT_NOT_READ.format(reason=error)) from error
        if not allowed:
            raise SessionFailed(MAY_NOT_START_IT if ask_right else MAY_NOT_START)

    def _ensure_forge_user(self, repository: str) -> None:
        """The caller's person's forge user and its access to `repository`, before their session clones it: its git
        token is that forge user's. Raises SessionFailed saying why it can't be made."""
        person = call_subject()
        if self._forge_user is None or person is None:
            return
        try:
            self._forge_user(person, repository)
        except Exception as error:
            raise SessionFailed(str(error)) from error

    def _remember(self, run_id: str, started: SessionStarted) -> None:
        """What a start gave: a repeat of that start gives it again."""
        self._by_run[run_id] = started
        while len(self._by_run) > REMEMBERED_STARTS:
            self._by_run.popitem(last=False)

    def _secret_keys(
        self, session: Any, profile: str, workspace_id: str
    ) -> tuple[str, ...] | None:
        """The names of the secrets the session got: its copy of the profile when the service gives it (in process),
        else the profile as the person who started it reads it now. None when neither is read: the scan of its branch
        then reads its profile at the landing."""
        copy = getattr(session, "profile", None)
        if copy is not None:
            return _filled(key for _env, _kind, key in copy.secrets)
        try:
            view = self._sessions.get_profile(profile, workspace_id=workspace_id)
        except Exception:  # noqa: BLE001 - not read: the landing reads it, and stops by its name if it can't
            log.warning(
                "work: the secrets of profile %s were not read at a start", profile
            )
            return None
        return _filled(view.profile.spec.secrets.values())

    async def resume(
        self,
        session_id: str,
        prompt: str,
        task_id: int | None = None,
        effort: str | None = None,
        asker: Asker | None = None,
        ask_right: bool = False,
    ) -> SessionStarted:
        with _asked(asker):
            await asyncio.to_thread(self._check_right, task_id, ask_right)
            return await self._resume(session_id, prompt, effort)

    async def _resume(
        self, session_id: str, prompt: str, effort: str | None
    ) -> SessionStarted:
        try:
            chosen = {} if effort is None else {"effort": effort}
            if prompt and not chosen:
                # A prompt starts a stopped session's agent again first.
                await self.prompt(session_id, prompt)
                return SessionStarted(session_id)
            state = await _as_caller(
                lambda: self._sessions.resume(session_id, **chosen)
            )
            if prompt:
                await self.prompt(session_id, prompt)
                return SessionStarted(session_id)
        except SessionFailed as failed:
            # Closed or failed: the service answered, and this session never runs again.
            if isinstance(failed.__cause__, SessionClosedError):
                raise SessionGone(str(failed)) from failed.__cause__
            # Not found is no proof alone: IAM says so too to a caller who may not read the session (a right missing,
            # or a check that failed). The account reads every session under a project: when it finds none either,
            # the session is gone (a store reset, a move to another store).
            if isinstance(failed.__cause__, SessionNotFoundError) and await self._gone(
                session_id
            ):
                raise SessionGone(str(failed)) from failed.__cause__
            if _refuses(failed.__cause__) or (
                isinstance(failed.__cause__, SessionNotFoundError)
                and current_call_context().scope is not None
            ):
                raise SessionFailed(_no_right()) from failed.__cause__
            raise
        return SessionStarted(session_id, waiting=state == AgentState.WAITING)

    async def _gone(self, session_id: str) -> bool:
        """Whether the account finds no such session either: a run's session is always under a `work:project`, where
        the account reads every one. Any other answer (it reads it, a refusal, no service) is not proof: False."""
        return await _not_found(_as_account, lambda: self._sessions.get(session_id))

    async def prompt(self, session_id: str, text: str) -> None:
        try:
            await _as_caller(lambda: self._sessions.prompt(session_id, text))
        except SessionFailed as failed:
            if isinstance(failed.__cause__, TurnRunningError):
                try:
                    waiting = await self.state(session_id) is SessionState.WAITING
                except SessionUnavailable:
                    raise failed from failed.__cause__  # "a turn runs" is the answer: no telling more
                if waiting:
                    raise SessionBlocked(
                        "The agent waits for an answer to a request."
                    ) from failed.__cause__
            raise

    async def cancel(self, session_id: str) -> None:
        await _as_account(lambda: self._sessions.cancel(session_id))

    async def stop(self, session_id: str) -> None:
        try:
            session = await _as_account(lambda: self._sessions.get(session_id))
        except SessionUnavailable:
            raise  # no telling: never read as "nothing to stop"
        except SessionFailed as failed:
            # A run's session is never deleted: one the account cannot read is not stopped, and is not "ended".
            if isinstance(failed.__cause__, SessionNotFoundError):
                raise SessionFailed(NOT_READ) from failed.__cause__
            raise
        if run_state(session.state).ended and session.usage_wait is None:
            return  # ended already: nothing to stop. One that waits for a usage limit would start again by itself
        await _as_account(lambda: self._sessions.stop(session_id))

    async def close(self, session_id: str) -> bool:
        try:
            session = await _as_account(lambda: self._sessions.get(session_id))
        except SessionUnavailable:
            raise
        except SessionFailed as failed:
            # As in `stop`: a run's session is never deleted, so one that is not read is not known to be closed.
            if isinstance(failed.__cause__, SessionNotFoundError):
                raise SessionFailed(NOT_READ) from failed.__cause__
            raise
        if session.state in FINAL_STATES:
            return False
        await _as_account(lambda: self._sessions.close(session_id))
        return True

    async def state(self, session_id: str) -> SessionState | None:
        try:
            session = await _as_account(lambda: self._sessions.get(session_id))
        except SessionUnavailable:
            raise  # no telling: never read as "nothing to stop"
        except SessionFailed as failed:
            if isinstance(failed.__cause__, SessionNotFoundError):
                return None
            # A refusal tells nothing of the state: never read as "gone".
            raise SessionUnavailable(str(failed)) from failed.__cause__
        return run_state(session.state)

    async def taken(self, session_id: str) -> bool:
        try:
            session = await _as_account(lambda: self._sessions.get(session_id))
        except SessionUnavailable:
            raise
        except SessionFailed as failed:
            if isinstance(failed.__cause__, SessionNotFoundError):
                return False
            raise SessionUnavailable(str(failed)) from failed.__cause__
        open_ids = set(session.open_request_ids)
        return bool(open_ids) and open_ids <= set(session.taken_requests)

    async def failure(self, session_id: str) -> SessionFailure | None:
        try:
            return await _as_account(lambda: _last_failure(self._sessions, session_id))
        except Exception:  # noqa: BLE001 - the run then says that its agent did not start
            log.warning("Why agent session %s ended was not read", session_id)
            return None

    def events(self, session_id: str, after_seq: int = 0) -> SessionEventStream:
        """The session's events after `after_seq`, stored then live, opened as the work service's account (a
        blocking stream: read it in a thread of its own). `SessionFailed` for a session it may not read or that is
        gone; `SessionUnavailable` when the service does not run here. The caller checks the run first: the stream
        gives every event of the session (`host/run_events.py` keeps those of the run)."""

        def opened() -> SessionEventStream:
            with as_service_account(WORK_ACCOUNT):
                return self._sessions.stream(session_id, after_seq=after_seq)

        return _failing(opened)


def _last_failure(sessions: Any, session_id: str) -> SessionFailure | None:
    """Why the session failed or stopped: its last `error` event after its agent was last up. None for a session that
    runs, one closed, and one that stopped with no error since (an idle stop, a restart). What its last stop says
    decides first (`CLEAN_STOPS`): a prompt that the offer refuses writes an error with no status, its agent stays up,
    and the stop that comes later is no stop on that error."""
    session = sessions.get(session_id)
    if session.state not in (AgentState.STOPPED, AgentState.FAILED):
        return None
    events = sessions.events(
        session_id,
        after_seq=max(0, session.last_seq - FAILURE_EVENTS),
        limit=FAILURE_EVENTS,
    )
    # What the last status says: a start that failed writes one after its error.
    ended_as: str | None = None
    for event in reversed(list(events)):
        if event.kind is EventKind.STATUS and (
            event.data.get("state") in UP_STATES
            or event.data.get("detail") in CLEAN_STOPS
        ):
            return None
        if event.kind is EventKind.STATUS and ended_as is None:
            ended_as = str(event.data.get("detail") or "")
        if event.kind is EventKind.ERROR:
            return SessionFailure(
                str(event.data.get("message") or "").strip() or None,
                str(event.data.get("code") or "") or None,
                str(event.data.get("sandbox") or "") or None,
                # An offer that refuses a stopped session's start writes no status after its error.
                at_start=ended_as in (None, START_FAILED),
            )
    return None


def _asked(asker: Asker | None) -> AbstractContextManager[None]:
    """The call is the start or the resume that `asker` asked for before, for the caller's person."""
    person = current_call_context().user
    if asker is None or person is None:
        return nullcontext()
    return asked_by(
        AskedBy(person.id, asker.logins, asker.account, asker.account_name, asker.login)
    )


def _filled(keys: Iterable[str | None]) -> tuple[str, ...]:
    """The key of each filled secret slot, once."""
    return tuple(dict.fromkeys(key for key in keys if key))


def cut_points(spec: SessionStart) -> tuple[str, ...]:
    """Where the sandbox cuts a run's branch from when the remote does not have it: a subtask's family branch first
    (itself cut from where the parent lands), then the branch the task is made from (`new_from`) or cut from (`base`).
    An agent that reads a branch built before says itself where it was cut from (`cut_from`). None: the remote's default
    branch."""
    if spec.cut_from:
        return spec.cut_from
    points = [spec.family] if spec.family else []
    start = spec.new_from if spec.new_branch else spec.base
    if start:
        points.append(start)
    return tuple(dict.fromkeys(points))


def _started(session_id: str, spec: SessionStart) -> SessionStarted:
    """A start with a clone: the sandbox cut the branch from what it was asked for, or the start failed. A subtask's
    base is its family branch, where it lands, with no remote branch of its own; `family_base` is that branch's."""
    return SessionStarted(
        session_id,
        base=spec.family or spec.base,
        base_remote=spec.base_remote if spec.base and not spec.family else None,
        family_base=spec.base if spec.family else None,
        made_from=spec.new_from if spec.new_branch else None,
        cloned=True,
    )


def _started_for(spec: SessionStart) -> StartedFor | None:
    """What the session's readers see of its task."""
    if spec.task_id is None:
        return None
    return StartedFor(
        spec.task_id,
        stage=spec.stage_label[: StartedFor.MAX_NAME],
        agent=spec.agent_label[: StartedFor.MAX_NAME],
    )


def _first_prompt(spec: SessionStart, cloned: bool) -> str:
    """The brief, which ends with the instructions of the run's organisation, workspace and project. In a clone, after
    what asks the agent to run the project's setup command first, and says what it may do when that fails."""
    command = spec.setup.strip()
    if not cloned or not command:
        return spec.brief
    builds = spec.phase is Phase.BUILD
    asked = SETUP_FIRST.format(
        command=_fenced(command),
        failed=SETUP_FAILED_BUILD if builds else SETUP_FAILED_READ,
    )
    return f"{asked}\n\n{spec.brief}"


def _fenced(text: str) -> str:
    """`text` in a code block that no line of it can close: its fence is longer than each run of backticks in it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}\n{text}\n{fence}"


async def _not_found(
    reader: Callable[[Callable[[], Any]], Awaitable[Any]], read: Callable[[], Any]
) -> bool:
    """Whether `read`, by `reader` (`_as_account`, `_as_caller`), answers that there is no such session. Any other
    answer (the session, a refusal, no service) is not proof: False."""
    try:
        await reader(read)
    except SessionFailed as failed:
        return isinstance(failed.__cause__, SessionNotFoundError)
    except Exception:  # unavailable, or any other failure: no telling
        log.warning("A session was not read again", exc_info=True)
        return False
    return False


def _no_right() -> str:
    """Why the current call may not start agents, for the person who reads the run."""
    context = current_call_context()
    if context.scope is not None:
        return NO_RIGHT_OF_THE_KEY
    if context.principal.kind == "service_account" and not vouched_by_first_party(
        context
    ):
        return NO_RIGHT_OF_AN_ACCOUNT
    return NO_RIGHT


def _refuses(error: BaseException | None) -> bool:
    """Whether IAM refused an action on agent sessions, with no text of its own: "<action> is not allowed on <name>"."""
    return isinstance(error, PermissionDeniedError) and bool(
        re.match(r"agent_session:\w+ is not allowed on ", str(error))
    )


@contextlib.contextmanager
def _no_right_in_words() -> Iterator[None]:
    """A start that IAM refuses, in words a person can use. It answers "no such session" to a caller who may see none
    there, and names the action and the container to another. The service's own texts stay."""
    try:
        yield
    except SessionNotFoundError as exc:
        raise SessionFailed(_no_right()) from exc
    except PermissionDeniedError as exc:
        if _refuses(exc):
            raise SessionFailed(_no_right()) from exc
        raise


async def _as_caller(call: Callable[[], Any]) -> Any:
    """`call` in a worker thread, with the caller's `CallContext`; its refusals as `SessionFailed`. A refusal to a
    person who does not own the session says so (`NOT_THE_OWNER`). Over NATS that refusal comes as a plain
    `PermissionDeniedError`, with the service's own text ("Only the owner of a session acts on it")."""
    return await asyncio.to_thread(_failing, call, NOT_THE_OWNER)


async def _as_account(call: Callable[[], Any]) -> Any:
    """`call` in a worker thread, as the work service's account; its refusals as `SessionFailed`."""

    def as_account() -> Any:
        with as_service_account(WORK_ACCOUNT):
            return call()

    return await asyncio.to_thread(_failing, as_account)


def _failing(call: Callable[[], Any], not_the_owner: str | None = None) -> Any:
    """`not_the_owner`: what a refusal to a non-owner says (else the service's own text)."""
    try:
        return call()
    except OfferNotReadError as exc:
        raise OfferNotRead(str(exc)) from exc
    except ServiceNotRunningError as exc:
        raise SessionUnavailable(str(exc)) from exc
    except CapacityError as exc:
        raise NoPlace(str(exc)) from exc
    except SessionNotFoundError as exc:
        raise SessionFailed("There is no such agent session.") from exc
    except NotOwnerError as exc:
        raise SessionFailed(not_the_owner or str(exc)) from exc
    except PermissionDeniedError as exc:
        raise SessionFailed(str(exc)) from exc
    except (AgentSessionError, IAMError) as exc:
        raise SessionFailed(str(exc)) from exc


# The events that report a change of a session for the work service: its state (`status`), and each request that
# opens or is answered. A request on a session that already waits, and an answer that leaves another request open,
# change no state but change its open requests, and which of them the work service took (`Runs.taken`).
REPORTED = frozenset(
    {
        EventKind.STATUS,
        EventKind.PERMISSION,
        EventKind.QUESTION,
        EventKind.PERMISSION_ANSWER,
        EventKind.QUESTION_ANSWER,
    }
)


class AgentSessionRunEvents:
    """The changes of agent sessions as their events report them (`REPORTED`: each `status`, each request and each
    answer), from the `agent_session` bus topic: one subscription in this process, made by `follow`. The agent
    session service stores the session before it publishes an event: a read after the report reads the change."""

    def __init__(self, bus: Any) -> None:
        self._bus = bus
        self._callback: Callable[[str], None] | None = None
        self._freed: Callable[[], None] | None = None

    def follow(
        self, callback: Callable[[str], None], freed: Callable[[], None] | None = None
    ) -> None:
        """Gives `callback` the session id of each `REPORTED` event, from the bus's thread, and calls `freed` when any
        session, also one of no run, runs no agent any more: its place is free. Once per process: a bus subscription
        has no end; a later call only replaces the callbacks."""
        first = self._callback is None
        self._callback, self._freed = callback, freed
        if first:
            self._bus.subscribe(TOPIC, "#", self._on_message)

    def _on_message(self, payload: bytes) -> None:
        try:
            event = decode_event(payload)
        except Exception as exc:  # noqa: BLE001 - one bad message never stops the others
            log.warning("work: an unreadable agent session event: %s", exc)
            return
        callback = self._callback
        if event.kind in REPORTED and callback is not None:
            try:
                callback(event.session_id)
            except Exception:
                log.exception("work: an agent session report failed")
        if (
            event.kind is EventKind.STATUS
            and event.data.get("state") in FREED
            and self._freed is not None
        ):
            try:
                self._freed()
            except Exception:
                log.exception("work: a free place was not told")
