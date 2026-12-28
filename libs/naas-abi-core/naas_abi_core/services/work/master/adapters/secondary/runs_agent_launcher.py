"""The Masters started, stopped and prompted through the stage engine's `Runs` port: an agent session of its own kind
(phase `master`), on no task, in its project's sandbox."""

import asyncio
import dataclasses
import time
from collections.abc import Callable

from naas_abi_core.services.work.master.domain.models import (
    IDLE_STOP_MINUTES,
    MAX_OUTCOME,
    AgentState,
    Launched,
    MasterLaunch,
    SeenAgent,
    StartRefused,
)
from naas_abi_core.services.work.runs.domain.briefs import (
    StartedFor,
    instructions_text,
    master_brief,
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
from naas_abi_core.services.work.runs.ports import (
    ProjectSource,
    Runs,
    SessionCloser,
    SessionFailures,
)

AGENT = "master"
LABEL = "Master"


class RunsAgentLauncher:
    """The `Runs` port tells a session's state, not since when: this adapter keeps when it first saw each state, and a
    prompt starts a turn (RUNNING, now). `reported` takes a state the agent session service pushed, with the time it
    came. A session that ended is seen with why (`failures`; by default `runs`, when it tells it): the error it failed
    or stopped on, if any."""

    def __init__(
        self,
        runs: Runs,
        projects: ProjectSource,
        clock: Callable[[], float] = time.time,
        failures: SessionFailures | None = None,
        person_name: Callable[[str], str] = lambda person: "",
        workspace_name: Callable[[str, str], str | None] = lambda person, workspace: (
            None
        ),
    ) -> None:
        """For a fresh brief, read on a worker thread, and never raising: `person_name`, the name a person's messages
        come marked with ("From <name>:"), "" for none; `workspace_name(person, workspace_id)`, the name the brief gives
        the project's workspace: None keeps the project's own (the work service gives a name only where the person has
        a role)."""
        self._runs = runs
        self._projects = projects
        self._person_name = person_name
        self._workspace_name = workspace_name
        self._clock = clock
        self._failures = failures or (
            runs if isinstance(runs, SessionFailures) else None
        )
        self._seen: dict[str, SeenAgent] = {}

    def reported(self, session_id: str, state: SessionState) -> SeenAgent:
        """The state the service reports for a session: its time is now when it changed, else when it was first seen."""
        agent_state = AgentState(state.value)
        last = self._seen.get(session_id)
        if last is None or last.state is not agent_state:
            last = self._seen[session_id] = SeenAgent(agent_state, self._clock())
        return last

    async def launch(self, launch: MasterLaunch) -> Launched:
        """A fresh Master gets its brief as its first prompt, a coordinator's with who it is for and why, and the
        instructions of its project's organisation, workspace and project; a resumed one, nothing: its conversation has
        them. `Runs.resume` takes no actor: the agent asks for a resume only for the admin the conversation runs for
        (`MasterSession.by`), and starts afresh for any other. A conversation that never runs again (the service says
        its session is closed or failed: `SessionGone`) is left: a fresh one starts in the same call."""
        try:
            if launch.resume is not None:
                try:
                    # Its settings' effort may have changed since: it is given again.
                    started = await self._runs.resume(
                        launch.resume, "", effort=launch.effort or ""
                    )
                except SessionGone:
                    started = await self._runs.start(
                        await self._start(dataclasses.replace(launch, resume=None))
                    )
            else:
                started = await self._runs.start(await self._start(launch))
        except SessionFailed as failed:
            raise StartRefused(f"It couldn't start: {failed}") from None
        self.reported(
            started.session_id,
            SessionState.WAITING if started.waiting else SessionState.RUNNING,
        )
        return Launched(started.session_id, started.waiting)

    async def _start(self, launch: MasterLaunch) -> SessionStart:
        try:
            project = await self._projects.project(launch.project_id)
        except LookupError:
            raise StartRefused(
                "The Master's project is gone: choose another in Settings."
            ) from None
        started_for = None
        if (coordinator := launch.coordinator) is not None:
            started_for = StartedFor(
                coordinator.label,
                coordinator.sender,
                coordinator.target,
                launch.request_id,
                launch.reason or "",
                MAX_OUTCOME,
                IDLE_STOP_MINUTES,
            )
        # Its person: the coordinator's, else the one it was started by and runs for.
        person = (
            launch.coordinator.person
            if launch.coordinator is not None
            else launch.by.id
            if launch.by is not None
            else None
        )
        name, workspace = (
            await asyncio.to_thread(self._names, person, project.workspace_id)
            if person
            else ("", project.workspace)
        )
        return SessionStart(
            run_id=launch.run_id,
            workspace_id=project.workspace_id,
            project_id=project.id,
            task_id=None,
            agent=AGENT,
            phase=Phase.MASTER,
            on_behalf_of=launch.by.id if launch.by is not None else None,
            preset=AgentPreset(launch.provider, launch.model, launch.effort),
            # A coordinator's Master's session names its coordinator.
            label=LABEL if coordinator is None else f"{LABEL} for {coordinator.label}",
            brief=master_brief(
                project.id,
                project.name,
                workspace or project.workspace,
                project.instructions,
                started_for,
                person=name,
            ),
            instructions=instructions_text(project.instructions),
        )

    async def close(self, session_id: str) -> bool:
        if not isinstance(self._runs, SessionCloser):
            raise StartRefused("It couldn't be closed: its sessions don't close.")
        try:
            closed = await self._runs.close(session_id)
        except SessionFailed as failed:
            raise StartRefused(f"It couldn't be closed: {failed}") from None
        self._seen.pop(session_id, None)
        return closed

    def _names(self, person: str, workspace_id: str | None) -> tuple[str, str]:
        """The person's name and how they name the workspace ("": the project's own), for the brief."""
        workspace = self._workspace_name(person, workspace_id) if workspace_id else None
        return self._person_name(person), workspace or ""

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
            raise StartRefused(f"It didn't take the prompt: {failed}") from None
        self._seen[session_id] = SeenAgent(AgentState.RUNNING, self._clock())
        return True

    async def seen(self, session_id: str) -> SeenAgent | None:
        state = await self._runs.state(session_id)
        if state is None:
            self._seen.pop(session_id, None)
            return None
        seen = self.reported(session_id, state)
        if seen.ended and self._failures is not None:
            # A read that fails raises: the caller's next look reads again.
            failure = await self._failures.failure(session_id)
            if failure is not None:
                seen = dataclasses.replace(
                    seen,
                    error=failure.reason if seen.failed else failure.said,
                    lasting=failure.lasting,
                    lost=failure.lost and not seen.failed,
                    replaced=failure.replaced and not seen.failed,
                )
        return seen
