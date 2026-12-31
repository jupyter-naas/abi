"""Agent sessions held in memory, for tests of the stage engine: what was started, prompted, resumed, cancelled and
stopped, and each session's state, which a test moves on as the `agent_session` service would report it."""

import contextlib
import dataclasses
import itertools
from dataclasses import dataclass, field

from naas_abi_core.services.work.runs.domain.models import (
    Asker,
    NoPlace,
    Recipient,
    SessionBlocked,
    SessionFailed,
    SessionFailure,
    SessionGone,
    SessionStart,
    SessionStarted,
    SessionState,
)


@dataclass
class Session:
    id: str
    spec: SessionStart
    state: SessionState
    prompts: list[str] = field(
        default_factory=list
    )  # the brief first, then each prompt and resume note


class InMemoryRuns:
    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}
        # The sessions whose open requests the work service took (`Runs.taken`).
        self.taken_sessions: set[str] = set()
        self.started: list[SessionStart] = []
        self.resumed: list[tuple[str, str]] = []
        self.resumed_efforts: list[str | None] = []  # of each resume, in order
        self.prompted: list[tuple[str, str]] = []
        self.cancelled: list[str] = []
        self.stopped: list[str] = []
        self.closed: list[str] = []
        # Stopped (read CLOSED) and still open, as the service's stop and idle stop leave a session: a close ends them.
        self.still_open: set[str] = set()
        # What the next calls do instead: an error raised, by operation ("start", "resume", "prompt", "stop",
        # "cancel"), once each. A start or resume that stops at a request first (`waiting`).
        self.failures: dict[str, Exception] = {}
        # Why a session failed or stopped, as the agent session service says it (`fail_session`, `stop_session`).
        self.reasons: dict[str, SessionFailure] = {}
        self.waiting = False
        # How many live agents run at the same time (None: no limit): a start or a resume over it finds no place.
        self.places: int | None = None
        # The state a new session reports first, when not RUNNING (or WAITING with `waiting`): STARTING, as the
        # service reports an agent still coming up.
        self.start_state: SessionState | None = None
        # What a build's sandbox says it cut the task's branch from, when not what it was asked for.
        self.cut: SessionStarted | None = None
        # Whether the projects name a repository: a session on a branch clones it, and reports what it cut from.
        self.repository = True
        # Whom the next sessions start for, and the secrets they could get (`recipient`).
        self.starts_for = Recipient("ada", ())
        self._ids = itertools.count(1)
        self._by_run: dict[str, str] = {}
        # The sessions whose agents' calls the changes followed from (`follows`).
        self.followed_calls: list[str] = []
        # Who asks (`asker`), and who asked for each resume, as it was told.
        self.asks: Asker | None = None
        self.resumed_for: list[Asker | None] = []

    def set_state(self, session_id: str, state: SessionState) -> None:
        """What the agent session service reports next: a turn ended (`IDLE`), a request opened (`WAITING`)…"""
        self.sessions[session_id].state = state

    def fail_session(
        self, session_id: str, reason: str | None = None, code: str | None = None
    ) -> None:
        """The session failed (its agent never started), saying `reason` with its `code`, as the service reports it."""
        self.sessions[session_id].state = SessionState.FAILED
        if reason is not None or code is not None:
            self.reasons[session_id] = SessionFailure(reason, code)

    def stop_session(
        self,
        session_id: str,
        reason: str | None = None,
        code: str | None = None,
        sandbox: str | None = None,
    ) -> None:
        """The service stopped the session's agent, on an error (`code`) or not (an idle stop)."""
        self.sessions[session_id].state = SessionState.CLOSED
        self.still_open.add(session_id)
        self.reasons.pop(session_id, None)
        if code is not None:
            self.reasons[session_id] = SessionFailure(reason, code, sandbox)

    def fail(self, operation: str, error: Exception | str) -> None:
        self.failures[operation] = (
            SessionFailed(error) if isinstance(error, str) else error
        )

    @property
    def live(self) -> list[str]:
        return [s.id for s in self.sessions.values() if not s.state.ended]

    def _take_place(self) -> None:
        if self.places is not None and len(self.live) >= self.places:
            raise NoPlace("No free agent slot.")

    def _raise(self, operation: str) -> None:
        if (error := self.failures.pop(operation, None)) is not None:
            raise error

    def _session(self, session_id: str) -> Session:
        if (session := self.sessions.get(session_id)) is None:
            raise SessionFailed(f"There is no agent session {session_id}.")
        return session

    async def start(self, spec: SessionStart) -> SessionStarted:
        if (known := self._by_run.get(spec.run_id)) is not None:
            return self._started(self.sessions[known], spec)
        self._raise("start")
        self._take_place()
        session_id = f"session-{next(self._ids)}"
        state = SessionState.WAITING if self.waiting else SessionState.RUNNING
        if self.start_state is not None:
            state = self.start_state
        self.sessions[session_id] = Session(session_id, spec, state, [spec.brief])
        self._by_run[spec.run_id] = session_id
        self.started.append(spec)
        return self._started(self.sessions[session_id], spec)

    async def recipient(self, spec: SessionStart) -> Recipient:
        self._raise("recipient")
        return dataclasses.replace(self.starts_for, clones=self._clones(spec))

    def _clones(self, spec: SessionStart) -> bool:
        return self.repository and bool(spec.branch)

    async def asker(self, workspace_id: str, project_id: int) -> Asker | None:
        return self.asks

    def follows(self, session_id: str) -> contextlib.AbstractContextManager[None]:
        self.followed_calls.append(session_id)
        return contextlib.nullcontext()

    def _started(self, session: Session, spec: SessionStart) -> SessionStarted:
        if self.cut is not None and spec.branch:
            return SessionStarted(
                session.id,
                session.state is SessionState.WAITING,
                self.cut.base,
                self.cut.base_remote,
                self.cut.family_base,
                self.cut.family_base_remote,
                self.cut.made_from,
                cloned=True,
            )
        waiting = session.state is SessionState.WAITING
        if not self._clones(spec):
            return SessionStarted(session.id, waiting)
        return SessionStarted(
            session.id,
            waiting,
            base=spec.family or spec.base,
            base_remote=spec.base_remote if spec.base and not spec.family else None,
            family_base=spec.base if spec.family else None,
            made_from=spec.new_from if spec.new_branch else None,
            cloned=True,
        )

    async def resume(
        self,
        session_id: str,
        prompt: str,
        task_id: int | None = None,
        effort: str | None = None,
        asker: Asker | None = None,
        ask_right: bool = False,
    ) -> SessionStarted:
        session = self._session(session_id)
        self._raise("resume")
        if session.state is SessionState.FAILED:
            # As the service says it: a failed session never runs again.
            raise SessionGone(f"Session {session_id} is failed")
        if session_id in self.closed:
            raise SessionGone(f"Session {session_id} is closed")
        if session.state.ended:
            self._take_place()
        session.state = (
            SessionState.WAITING
            if self.waiting
            else (SessionState.RUNNING if prompt else SessionState.IDLE)
        )
        if prompt:
            session.prompts.append(prompt)
        self.resumed.append((session_id, prompt))
        self.resumed_efforts.append(effort)
        self.resumed_for.append(asker)
        return SessionStarted(session_id, session.state is SessionState.WAITING)

    async def prompt(self, session_id: str, text: str) -> None:
        session = self._session(session_id)
        self._raise("prompt")
        if session.state is SessionState.WAITING:
            raise SessionBlocked("The agent waits for an answer to a request.")
        if session.state.ended:
            raise SessionFailed("The agent session has ended.")
        session.prompts.append(text)
        session.state = SessionState.RUNNING
        self.prompted.append((session_id, text))

    async def cancel(self, session_id: str) -> None:
        session = self._session(session_id)
        self._raise("cancel")
        if session.state.ended:
            raise SessionFailed("The agent session has ended.")
        session.state = SessionState.IDLE
        self.cancelled.append(session_id)

    async def stop(self, session_id: str) -> None:
        session = self._session(session_id)
        self._raise("stop")
        if not session.state.ended:
            session.state = SessionState.CLOSED
            self.still_open.add(session_id)
            self.stopped.append(session_id)

    async def close(self, session_id: str) -> bool:
        """Its agent and its sandbox stop, for good: it never resumes. Whether it closed one still open."""
        session = self._session(session_id)
        self._raise("close")
        if session.state is SessionState.CLOSED and session_id not in self.still_open:
            return False
        session.state = SessionState.CLOSED
        self.still_open.discard(session_id)
        self.closed.append(session_id)
        return True

    async def state(self, session_id: str) -> SessionState | None:
        session = self.sessions.get(session_id)
        return session.state if session is not None else None

    async def taken(self, session_id: str) -> bool:
        return session_id in self.taken_sessions

    async def failure(self, session_id: str) -> SessionFailure | None:
        self._raise("failure")
        return self.reasons.get(session_id)
