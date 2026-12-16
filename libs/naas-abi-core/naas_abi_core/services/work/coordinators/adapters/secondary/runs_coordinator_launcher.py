"""Coordinators started, stopped and prompted through the stage engine's `Runs` port: an agent session of its own kind
(phase `coordinator`), on no task, its scope a project, a workspace or an organisation."""

import dataclasses
import time
from collections.abc import Callable

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorLaunch,
    Kind,
    Launched,
    NotDelivered,
    ResumeRefused,
    SeenAgent,
    StartRefused,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    MASTER_IDLE_MINUTES,
)
from naas_abi_core.services.work.runs.domain.briefs import (
    coordinator_brief,
    organisation_coordinator_brief,
    thread_brief,
)
from naas_abi_core.services.work.runs.domain.models import (
    Phase,
    SessionBlocked,
    SessionFailed,
    SessionGone,
    SessionStart,
    SessionState,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.runs.ports import Runs, SessionFailures

AGENT = "coordinator"


class RunsCoordinatorLauncher:
    """The `Runs` port tells a session's state, not since when: this adapter keeps when it first saw each state, and a
    prompt starts a turn (RUNNING, now). `reported` takes a state the agent session service pushed, with the time it
    came. A failed session is seen with why it failed (`failures`; by default `runs`, when it tells it)."""

    def __init__(
        self,
        runs: Runs,
        clock: Callable[[], float] = time.time,
        failures: SessionFailures | None = None,
    ) -> None:
        self._runs = runs
        self._clock = clock
        self._failures = failures or (
            runs if isinstance(runs, SessionFailures) else None
        )
        self._seen: dict[str, SeenAgent] = {}

    def reported(self, session_id: str, state: SessionState) -> SeenAgent:
        """The state the service reports for a session: its time is now when it changed, else when it was first seen."""
        last = self._seen.get(session_id)
        if last is None or last.state is not state:
            last = self._seen[session_id] = SeenAgent(state, self._clock())
        return last

    async def launch(self, launch: CoordinatorLaunch) -> Launched:
        """A fresh coordinator gets its brief as its first prompt, and the instructions that apply; a resumed one,
        nothing: its conversation has them."""
        try:
            if launch.resume is not None:
                started = await self._runs.resume(launch.resume, "")
            else:
                started = await self._runs.start(_start(launch))
        except SessionGone as gone:
            raise ResumeRefused(
                f"It couldn't resume its conversation: {gone}"
            ) from None
        except SessionFailed as failed:
            raise StartRefused(f"It couldn't start: {failed}") from None
        self.reported(
            started.session_id,
            SessionState.WAITING if started.waiting else SessionState.RUNNING,
        )
        return Launched(started.session_id, started.waiting)

    async def stop(self, session_id: str) -> None:
        try:
            await self._runs.stop(session_id)
        except SessionFailed as failed:
            raise StartRefused(f"It couldn't be stopped: {failed}") from None
        self._seen.pop(session_id, None)

    async def brief(self, session_id: str, text: str) -> bool:
        try:
            await self._runs.prompt(session_id, text)
        except SessionBlocked:
            self.reported(session_id, SessionState.WAITING)
            return False
        except SessionFailed as failed:
            raise NotDelivered(f"It didn't take the prompt: {failed}") from None
        self._seen[session_id] = SeenAgent(SessionState.RUNNING, self._clock())
        return True

    async def seen(self, session_id: str) -> SeenAgent | None:
        state = await self._runs.state(session_id)
        if state is None:
            self._seen.pop(session_id, None)
            return None
        seen = self.reported(session_id, state)
        if seen.failed and self._failures is not None:
            failure = await self._failures.failure(session_id)
            if failure is not None:
                seen = dataclasses.replace(
                    seen, error=failure.reason, lasting=failure.lasting
                )
        return seen


def _start(launch: CoordinatorLaunch) -> SessionStart:
    place = launch.place
    key = place.key
    return SessionStart(
        run_id=launch.run_id,
        workspace_id=place.workspace_id,
        project_id=key.project_id if key.kind is Kind.PROJECT else None,
        task_id=None,
        agent=AGENT,
        phase=Phase.COORDINATOR,
        preset=AgentPreset(launch.provider, launch.model, launch.effort),
        label=launch.label,
        brief=_brief(launch),
        instructions=place.instructions,
        organisation_id=place.organisation_id,
    )


def _brief(launch: CoordinatorLaunch) -> str:
    place = launch.place
    if launch.thread is not None:
        # A thread's agent: its coordinator's limits and operations, on the thread's projects.
        thread = launch.thread.thread
        whose = (
            "the organisation coordinator"
            if place.key.kind is Kind.ORGANISATION
            else f"the coordinator of {place.workspace}"
            + (f" / {place.project}" if place.project is not None else "")
        )
        # Opened by its coordinator when my message asked: "the organisation coordinator", mid-sentence.
        opener = thread.opener.name
        if thread.opener.coordinator:
            opener = opener[:1].lower() + opener[1:]
        return thread_brief(
            whose,
            place.key.kind.value,
            thread.title,
            thread.opening,
            opener,
            [(p.workspace or place.workspace, p.name) for p in launch.thread.projects],
            thread.tasks,
            place.instructions,
        )
    if place.key.kind is Kind.ORGANISATION:
        return organisation_coordinator_brief(
            [w.name for w in place.workspaces],
            [(p.workspace, p.name) for p in place.projects],
            launch.on,
            place.instructions,
            master_idle_minutes=MASTER_IDLE_MINUTES,
            threads=launch.threads,
        )
    return coordinator_brief(
        place.workspace,
        place.project,
        [p.name for p in place.projects],
        place.instructions,
        organisation_on=launch.organisation_on,
        master_idle_minutes=MASTER_IDLE_MINUTES,
        threads=launch.threads,
    )
