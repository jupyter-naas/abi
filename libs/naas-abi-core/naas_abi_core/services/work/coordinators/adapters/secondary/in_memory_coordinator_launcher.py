import itertools

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorLaunch,
    Launched,
    NotDelivered,
    ResumeRefused,
    SeenAgent,
    StartRefused,
)
from naas_abi_core.services.work.runs.domain.models import (
    SessionState,
    SessionUnavailable,
)


class InMemoryCoordinatorLauncher:
    """Starts coordinators' agent sessions `session-<n>`, from `first`, each RUNNING its brief once started (IDLE once
    resumed). A test moves a session's state on as the agent session service would report it (`report`). A session
    that failed (`FAILED`), or that someone closed (`close`), is never resumed: ResumeRefused. With `refusing`, each new
    session fails at once, saying it, in a way a retry cannot clear (no login of its person can run it)."""

    def __init__(self, first: int = 5, waiting: bool = False, clock=None) -> None:
        self.waiting = waiting  # a start stops at a request before it takes its brief
        self.answers = True  # False: the service doesn't answer
        self.unreadable = False  # True: a read of a session (`seen`) fails
        # What a resumed session reports first: STARTING, as the service does, for a resume that fails later.
        self.resumes_to = SessionState.IDLE
        self.failure: str | None = None  # what the service answers to the next start
        self.refusing: str | None = None  # why each new session fails at once
        self.sends = True  # False: prompts wait at a request and take nothing
        self.launches: list[CoordinatorLaunch] = []
        self.stops: list[str] = []
        self.briefs: list[tuple[str, str]] = []
        self.states: dict[str, SeenAgent] = {}
        self.closed: set[str] = set()  # closed by hand, on the agent sessions page
        self.closes: list[str] = []  # closed by the work service (`close_session`)
        # Reported CLOSED and still open, as the service's stop and idle stop leave a session: a close ends them.
        self.still_open: set[str] = set()
        self._ids = itertools.count(first)
        self._by_run: dict[str, str] = {}
        self._clock = clock or (lambda: 0.0)

    def report(
        self,
        session_id: str,
        state: SessionState,
        since: float | None = None,
        error: str | None = None,
        lasting: bool = False,
        lost: bool = False,
        replaced: bool = False,
    ) -> None:
        """What the agent session service reports next: a turn ended (`IDLE`), a request opened (`WAITING`), a failure
        and why (`FAILED`, `error`), a stop on an error (`CLOSED`, `error`), its conversation `lost` or not..."""
        self.states[session_id] = SeenAgent(
            state,
            self._clock() if since is None else since,
            error,
            lasting,
            lost,
            replaced,
        )

    async def launch(self, launch: CoordinatorLaunch) -> Launched:
        self._answer(StartRefused)
        self.launches.append(launch)
        if self.failure is not None:
            failure, self.failure = self.failure, None
            raise StartRefused(failure)
        if launch.resume is not None:
            seen = self.states.get(launch.resume)
            if launch.resume in self.closed or (
                seen is not None and seen.state is SessionState.FAILED
            ):
                raise ResumeRefused(f"Session {launch.resume} is closed or failed.")
            self.report(
                launch.resume,
                SessionState.WAITING if self.waiting else self.resumes_to,
            )
            return Launched(launch.resume, self.waiting)
        if (known := self._by_run.get(launch.run_id)) is not None:
            return Launched(known, self.states[known].blocked)
        session_id = f"session-{next(self._ids)}"
        self._by_run[launch.run_id] = session_id
        if self.refusing is not None:
            self.report(
                session_id, SessionState.FAILED, error=self.refusing, lasting=True
            )
            return Launched(session_id, False)
        self.report(
            session_id, SessionState.WAITING if self.waiting else SessionState.RUNNING
        )
        return Launched(session_id, self.waiting)

    def close(self, session_id: str) -> None:
        """Someone closes the session on the agent sessions page: it never runs again."""
        self.closed.add(session_id)
        self.report(session_id, SessionState.CLOSED)

    async def stop(self, session_id: str) -> None:
        self._answer(StartRefused)
        self.stops.append(session_id)
        if session_id in self.states:
            self.still_open.add(session_id)
            self.report(session_id, SessionState.CLOSED)

    async def close_session(self, session_id: str) -> bool:
        self._answer(StartRefused)
        self.closes.append(session_id)
        if session_id not in self.states or session_id in self.closed:
            return False
        was_open = (
            not self.states[session_id].state.ended or session_id in self.still_open
        )
        self.still_open.discard(session_id)
        self.closed.add(session_id)
        self.report(session_id, SessionState.CLOSED)
        return was_open

    def idle_stop(self, session_id: str) -> None:
        """The service stops the idle agent: reported CLOSED, still open for a resume."""
        self.still_open.add(session_id)
        self.report(session_id, SessionState.CLOSED)

    def resume_outside(self, session_id: str) -> None:
        """Someone prompts the stopped session on the agent sessions page: the service resumes it."""
        self.still_open.discard(session_id)
        self.report(session_id, SessionState.STARTING)

    async def brief(self, session_id: str, text: str) -> bool:
        self._answer(NotDelivered)
        if not self.sends:
            return False
        self.briefs.append((session_id, text))
        self.report(session_id, SessionState.RUNNING)
        return True

    async def seen(self, session_id: str) -> SeenAgent | None:
        if self.unreadable:
            raise SessionUnavailable("The agent session service did not answer.")
        return self.states.get(session_id)

    def _answer(self, error: type[Exception]) -> None:
        if not self.answers:
            raise error("The agent session service did not answer.")
