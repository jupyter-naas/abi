"""Coordinators started, stopped and prompted through the stage engine's `Runs` port: an agent session of its own kind
(phase `coordinator`), on no task, its scope a project, a workspace or an organisation."""

import asyncio
import dataclasses
import time
from collections.abc import Callable

from naas_abi_core.services.work.coordinators.domain.models import (
    COULD_NOT_START,
    CoordinatorLaunch,
    Kind,
    Launched,
    NotDelivered,
    ResumeRefused,
    ScopeProject,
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
from naas_abi_core.services.work.runs.ports import Runs, SessionCloser, SessionFailures

AGENT = "coordinator"


class RunsCoordinatorLauncher:
    """The `Runs` port tells a session's state, not since when: this adapter keeps when it first saw each state, and a
    prompt starts a turn (RUNNING, now). `reported` takes a state the agent session service pushed, with the time it
    came. A session that ended is seen with why (`failures`; by default `runs`, when it tells it): the error it failed
    or stopped on, if any."""

    def __init__(
        self,
        runs: Runs,
        clock: Callable[[], float] = time.time,
        failures: SessionFailures | None = None,
        person_name: Callable[[str], str] = lambda person: "",
        workspace_name: Callable[[str, str], str | None] = lambda person, workspace: (
            None
        ),
    ) -> None:
        """For a fresh brief, read on a worker thread, and never raising: `person_name`, the name a person's messages
        come marked with ("From <name>:"), "" for none; `workspace_name(person, workspace_id)`, the name the brief gives
        a workspace: None keeps the place's own (the work service gives a name only where the person has a role)."""
        self._runs = runs
        self._person_name = person_name
        self._workspace_name = workspace_name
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
                # Its recipe's effort may have changed since: it is given again.
                started = await self._runs.resume(
                    launch.resume, "", effort=launch.effort or ""
                )
            else:
                named, person = await asyncio.to_thread(self._named, launch)
                started = await self._runs.start(_start(launch, person, named))
        except SessionGone as gone:
            raise ResumeRefused(
                f"It couldn't resume its conversation: {gone}"
            ) from None
        except SessionFailed as failed:
            raise StartRefused(f"{COULD_NOT_START}{failed}") from None
        self.reported(
            started.session_id,
            SessionState.WAITING if started.waiting else SessionState.RUNNING,
        )
        return Launched(started.session_id, started.waiting)

    def _named(self, launch: CoordinatorLaunch) -> tuple[CoordinatorLaunch, str]:
        """The launch as its brief names it: each workspace by `workspace_name` for its person, and the person's
        name."""
        person = launch.place.person
        names: dict[str, str | None] = {}
        place = launch.place
        known = {place.workspace_id: place.workspace} if place.workspace_id else {}
        known.update({w.id: w.name for w in place.workspaces})
        known.update(
            {p.workspace_id: p.workspace for p in place.projects if p.workspace_id}
        )

        def name(workspace_id: str | None, current: str) -> str:
            if not workspace_id:
                return current
            if workspace_id not in names:
                names[workspace_id] = self._workspace_name(person, workspace_id)
            return names[workspace_id] or current

        def project(p: ScopeProject) -> ScopeProject:
            return dataclasses.replace(p, workspace=name(p.workspace_id, p.workspace))

        place = dataclasses.replace(
            place,
            workspace=name(place.workspace_id, place.workspace),
            projects=tuple(project(p) for p in place.projects),
            workspaces=tuple(
                dataclasses.replace(w, name=name(w.id, w.name))
                for w in place.workspaces
            ),
        )
        # `on` names each workspace as the place did: its new name, by its id.
        by_name = {current: workspace_id for workspace_id, current in known.items()}
        thread = launch.thread
        if thread is not None:
            thread = dataclasses.replace(
                thread, projects=tuple(project(p) for p in thread.projects)
            )
        named = dataclasses.replace(
            launch,
            place=place,
            on=tuple((name(by_name.get(w), w), p) for w, p in launch.on),
            thread=thread,
        )
        return named, self._person_name(person)

    async def stop(self, session_id: str) -> None:
        try:
            await self._runs.stop(session_id)
        except SessionFailed as failed:
            raise StartRefused(f"It couldn't be stopped: {failed}") from None
        self._seen.pop(session_id, None)

    async def close_session(self, session_id: str) -> bool:
        if not isinstance(self._runs, SessionCloser):
            raise StartRefused("It couldn't be closed: its sessions don't close.")
        try:
            closed = await self._runs.close(session_id)
        except SessionFailed as failed:
            raise StartRefused(f"It couldn't be closed: {failed}") from None
        self._seen.pop(session_id, None)
        return closed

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


def _start(
    launch: CoordinatorLaunch,
    person: str = "",
    named: CoordinatorLaunch | None = None,
) -> SessionStart:
    """`named`: the launch as its brief names it (`RunsCoordinatorLauncher._named`); its label stays the launch's."""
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
        brief=_brief(named or launch, person),
        instructions=place.instructions,
        organisation_id=place.organisation_id,
    )


def _brief(launch: CoordinatorLaunch, person: str = "") -> str:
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
            person=person,
        )
    if place.key.kind is Kind.ORGANISATION:
        return organisation_coordinator_brief(
            [w.name for w in place.workspaces],
            [(p.workspace, p.name) for p in place.projects],
            launch.on,
            place.instructions,
            master_idle_minutes=MASTER_IDLE_MINUTES,
            threads=launch.threads,
            person=person,
        )
    return coordinator_brief(
        place.workspace,
        place.project,
        [p.name for p in place.projects],
        place.instructions,
        organisation_on=launch.organisation_on,
        master_idle_minutes=MASTER_IDLE_MINUTES,
        threads=launch.threads,
        person=person,
    )
