import itertools
from collections.abc import Callable

from naas_abi_core.services.work.master.domain.models import (
    AgentState,
    Launched,
    MasterLaunch,
    SeenAgent,
    StartRefused,
)
from naas_abi_core.services.work.runs.domain.models import SessionUnavailable


class InMemoryAgentLauncher:
    """Starts the Masters' agent sessions `session-<n>`, from `first`, each RUNNING its brief once started (IDLE once
    resumed). A test moves a session's state on as the agent session service would report it (`report`)."""

    def __init__(
        self,
        first: int = 5,
        waiting: bool = False,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.waiting = waiting  # a start stops at a request before it takes its brief
        self.answers = True  # False: the service doesn't answer
        self.unreadable = False  # True: a read of a session (`seen`) fails
        # What a fresh session reports first: STARTING, as the service does, for a start that fails later.
        self.starts_as = AgentState.RUNNING
        self.resumes_to = AgentState.IDLE  # and what a resumed one does
        self.failure: str | None = None  # what the service answers to the next start
        self.sends = True  # False: prompts wait at a request and take nothing
        self.launches: list[MasterLaunch] = []
        self.stops: list[str] = []
        self.closes: list[str] = []
        # Reported CLOSED and still open, as the service's stop and idle stop leave a session: a close ends them.
        self.still_open: set[str] = set()
        self.briefs: list[tuple[str, str]] = []
        self.states: dict[str, SeenAgent] = {}
        self._ids = itertools.count(first)
        self._by_run: dict[str, str] = {}
        self._clock = clock or (lambda: 0.0)

    def report(
        self,
        session_id: str,
        state: AgentState,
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

    def forget(self, session_id: str) -> None:
        """The service no longer knows the session."""
        self.states.pop(session_id, None)

    async def launch(self, launch: MasterLaunch) -> Launched:
        self._answer()
        self.launches.append(launch)
        if self.failure is not None:
            failure, self.failure = self.failure, None
            raise StartRefused(failure)
        if (known := self._by_run.get(launch.run_id)) is not None:
            return Launched(known, self.states[known].state is AgentState.WAITING)
        if launch.resume is not None:
            session_id = launch.resume
            self.report(
                session_id, AgentState.WAITING if self.waiting else self.resumes_to
            )
        else:
            session_id = f"session-{next(self._ids)}"
            self.report(
                session_id, AgentState.WAITING if self.waiting else self.starts_as
            )
        self._by_run[launch.run_id] = session_id
        return Launched(session_id, self.waiting)

    async def stop(self, session_id: str) -> None:
        self._answer()
        self.stops.append(session_id)
        if session_id in self.states:
            self.still_open.add(session_id)
            self.report(session_id, AgentState.CLOSED)

    async def close(self, session_id: str) -> bool:
        """Closes it, as `stop` does here (it reports `CLOSED`); whether it closed one not closed before
        (`still_open`: sessions whose service stopped them when idle, reported `CLOSED` and still open)."""
        self._answer()
        self.closes.append(session_id)
        if session_id not in self.states:
            return False
        was_open = (
            self.states[session_id].state is not AgentState.CLOSED
            or session_id in self.still_open
        )
        self.still_open.discard(session_id)
        self.report(session_id, AgentState.CLOSED)
        return was_open

    async def brief(self, session_id: str, text: str) -> bool:
        self._answer()
        if not self.sends:
            return False
        self.briefs.append((session_id, text))
        self.report(session_id, AgentState.RUNNING)
        return True

    async def seen(self, session_id: str) -> SeenAgent | None:
        if self.unreadable:
            raise SessionUnavailable("The agent session service did not answer.")
        return self.states.get(session_id)

    def _answer(self) -> None:
        if not self.answers:
            raise StartRefused("The agent session service did not answer.")
