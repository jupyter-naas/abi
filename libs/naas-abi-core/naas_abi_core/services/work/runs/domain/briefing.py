"""The join brief: what an agent session you linked to a task by hand is told about the work service and the task."""

import asyncio
import dataclasses
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import cast

from naas_abi_core.services.work.runs.domain.briefs import (
    TaskBrief,
    join_brief,
    join_context,
)
from naas_abi_core.services.work.runs.domain.family import family_of
from naas_abi_core.services.work.runs.domain.models import (
    Availability,
    Brief,
    BriefStatus,
    RunChanged,
    RunRefused,
    SessionBlocked,
    SessionFailed,
    TaskInfo,
    availability,
)
from naas_abi_core.services.work.runs.domain.moves import Stay
from naas_abi_core.services.work.runs.ports import (
    BriefRepository,
    LandingRepository,
    ProjectSource,
    RunRepository,
    Runs,
    SecretSource,
    TaskSource,
)

log = logging.getLogger(__name__)

RESTARTED = "The work service restarted while sending it: read its agent session before briefing it again."


class _NoRuns:
    async def of_task(self, task_id: int) -> list:
        return []


class BriefingService:
    """Tells a running agent session about the work service and the task it is linked to, with the join brief.

    An idle agent gets it at once. A working one gets it as soon as its turn ends, with the task as it is then; the
    agent session service is only ever asked to prompt an agent that is idle. An agent waiting for an answer to a
    request is refused until someone answers it. Each agent of a task has at most one brief waiting: asking again
    replaces it. A waiting brief fails when its agent leaves the task. `recheck()` on every change of the agent sessions
    or the board, and once at startup.

    A brief is recorded as sending before the agent session is prompted: from then on it is never sent again. One a
    process stopped in the middle of fails at the next start, and asking again meanwhile is refused. Sending one holds
    up no other brief. Waiting briefs are read project by project, never every brief of the platform.
    """

    def __init__(
        self,
        tasks: TaskSource,
        projects: ProjectSource,
        sessions: Runs,
        briefs: BriefRepository,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        runs: RunRepository | None = None,
        landings: LandingRepository | None = None,
        secrets: SecretSource | None = None,
    ) -> None:
        """`runs` and `landings` say how far a split task's subtasks got, for the brief of an agent in that family.
        `secrets` are what the project's agents may use, named in the brief unless the task is in the column that
        lands: its agents get none there."""
        self._secrets = secrets
        self._tasks = tasks
        self._runs = runs
        self._landings = landings
        self._projects = projects
        self._sessions = sessions
        self._briefs = briefs
        self._clock = clock
        self._listeners: list[Callable[[], None]] = []
        # One check at a time: a brief asked for while a recheck picks the waiting one up must not go out twice. Sending
        # happens outside it; the agents whose brief is on its way, by task and session, are refused meanwhile.
        self._lock = asyncio.Lock()
        self._sending: set[tuple[int, str]] = set()
        self._adopted: set[int] = (
            set()
        )  # projects whose briefs left sending by a stopped process were failed
        self._pending: set[asyncio.Task] = set()
        self._rechecking = False
        self._again = False

    def on_change(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    async def briefs(self, task_id: int) -> list[Brief]:
        """The latest brief of every agent session of the task ever briefed, oldest first."""
        return await self._briefs.of_task(task_id)

    async def brief(self, task_id: int, session_id: str) -> Brief:
        """Briefs an agent session of the task now, or as soon as its turn ends. Raises RunRefused, or LookupError."""
        async with self._lock:
            task = await self._tasks.task(task_id)
            if session_id not in task.agents:
                raise RunRefused("This agent isn't linked to the task.")
            if task.project_id not in self._adopted:
                # Before the first recheck after a restart: a brief the last process was sending fails first, and
                # this request says so rather than send it again at once (its agent may have it already).
                left = [
                    b
                    for b in await self._briefs.sending(task.project_id)
                    if (b.task_id, b.session_id) == (task_id, session_id)
                    and _key(b) not in self._sending
                ]
                await self._adopt(task.project_id)
                if left:
                    raise RunRefused(f"{RESTARTED} Ask again to brief it anyway.")
            state = await self._availability(session_id)
            if state is Availability.GONE:
                raise RunRefused("The agent is gone.")
            if state is Availability.BLOCKED:
                raise RunRefused(
                    "The agent is waiting for an answer. Answer its request first."
                )
            if (task_id, session_id) in self._sending:
                raise RunRefused("A brief is already on its way to this agent.")
            brief = await self._current(
                Brief(
                    task_id,
                    task.project_id,
                    session_id,
                    BriefStatus.WAITING,
                    self._clock(),
                )
            )
            if state is not Availability.READY:
                return await self._save(brief)
            brief, text = await self._sending_out(brief, task)
        return await self._deliver(brief, text)

    def recheck(self) -> None:
        """Something changed: waiting briefs go out, keep waiting, or fail. Bursts of changes make one more pass."""
        if self._rechecking:
            self._again = True
            return
        self._rechecking = True
        task = asyncio.create_task(self._recheck_until_quiet())
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def settled(self) -> None:
        """Waits for rechecks in flight (tests)."""
        while pending := [task for task in self._pending if not task.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    async def close(self, grace: float = 5.0) -> None:
        """Lets a brief being sent finish, then gives up on it: it fails at the next start, as its agent may have taken
        it. A brief left waiting goes out after the restart."""
        try:
            await asyncio.wait_for(self.settled(), grace)
        except TimeoutError:
            for task in list(self._pending):
                task.cancel()
            await asyncio.gather(*self._pending, return_exceptions=True)

    async def _recheck_until_quiet(self) -> None:
        try:
            while True:
                self._again = False
                await self._recheck()
                if not self._again:
                    return
        except Exception:
            log.exception("could not recheck waiting briefs")
        finally:
            self._rechecking = False

    async def _recheck(self) -> None:
        outgoing = []
        async with self._lock:
            for project_id in await self._tasks.project_ids():
                if project_id not in self._adopted:
                    await self._adopt(project_id)
                for brief in await self._briefs.waiting(project_id):
                    try:
                        if (out := await self._follow(brief)) is not None:
                            outgoing.append(out)
                    except Exception:
                        log.exception(
                            "could not brief the agent of task %s", brief.task_id
                        )
        await asyncio.gather(*(self._deliver(brief, text) for brief, text in outgoing))

    async def _adopt(self, project_id: int) -> None:
        """Briefs the last process was sending when it stopped: their agent may have taken them, so they fail."""
        for brief in await self._briefs.sending(project_id):
            if _key(brief) not in self._sending:
                await self._fail(brief, RESTARTED)
        self._adopted.add(project_id)

    async def _follow(self, brief: Brief) -> tuple[Brief, str] | None:
        """A waiting brief to send now, with its text; or None, once it is failed or while it keeps waiting."""
        try:
            task = await self._tasks.task(brief.task_id)
        except LookupError:
            await self._fail(brief, "The task was deleted.")
            return None
        if task.archived:
            await self._fail(brief, "The task was archived.")
            return None
        state = await self._availability(brief.session_id)
        # Before the link: the work service unlinks an agent once its session ends.
        if state is Availability.GONE:
            await self._fail(
                brief, "The agent's session ended before it could be briefed."
            )
            return None
        if brief.session_id not in task.agents:
            await self._fail(
                brief, "The agent was unlinked before it could be briefed."
            )
            return None
        if state is Availability.READY and _key(brief) not in self._sending:
            return await self._sending_out(brief, task)
        # Working, waiting for an answer, or starting: it may still take it later.
        return None

    async def _sending_out(self, brief: Brief, task: TaskInfo) -> tuple[Brief, str]:
        """Records the brief as sending, with the text it sends: from now on it is never sent again."""
        text = await self._text(task)
        sending = await self._save(
            dataclasses.replace(brief, status=BriefStatus.SENDING)
        )
        self._sending.add(_key(sending))
        return sending, text

    async def _deliver(self, brief: Brief, text: str) -> Brief:
        """Prompts the agent session, then records how it went. Cut off (the process stopping), it stays sending."""
        try:
            done = await self._send(brief, text)
        except Exception as error:
            log.exception("could not brief the agent of task %s", brief.task_id)
            done = dataclasses.replace(
                brief, status=BriefStatus.FAILED, error=str(error)
            )
        finally:
            self._sending.discard(_key(brief))
        return await self._save(done)

    async def _text(self, task: TaskInfo) -> str:
        project = await self._projects.project(task.project_id)
        secrets = []
        # An agent you link follows its task: its column is the one the task is in.
        if self._secrets is not None and task.workflow.gives_secrets(
            task.stage, task.stage
        ):
            secrets = await self._secrets.secrets(task.project_id)
        about = TaskBrief(
            task.id,
            task.title,
            task.description,
            project.workspace,
            project.name,
            project.instructions,
            await self._tasks.files(task.id),
            secrets,
            task.summary,
            task.workflow_open,
        )
        family = (
            await family_of(
                task,
                self._tasks,
                self._runs
                if self._runs is not None
                else cast(RunRepository, _NoRuns()),
                self._landings,
                project.default_branch,
            )
            if task.parent_id or task.subtasks
            else None
        )
        # Where it is in the task's own workflow: its columns, and the moves agents may make from the one it is in.
        stay = Stay(task.workflow, task.stage, subtask=task.parent_id is not None)
        return join_brief(
            about,
            stay,
            await self._tasks.notes(task.id),
            join_context(family, task.id) if family else "",
        )

    async def _send(self, brief: Brief, text: str) -> Brief:
        """The brief once its agent session was prompted: sent, failed, or waiting again if the agent stopped at a
        request meanwhile (the session refuses the prompt before the agent reads anything)."""
        try:
            await self._sessions.prompt(brief.session_id, text)
        except SessionBlocked:
            return dataclasses.replace(brief, status=BriefStatus.WAITING)
        except SessionFailed as error:
            return dataclasses.replace(
                brief, status=BriefStatus.FAILED, error=str(error)
            )
        return dataclasses.replace(
            brief, status=BriefStatus.SENT, sent_at=self._clock()
        )

    async def _availability(self, session_id: str) -> Availability:
        return availability(await self._sessions.state(session_id))

    async def _current(self, brief: Brief) -> Brief:
        """The brief to save over the session's latest one: with the version that one is stored at."""
        latest = next(
            (
                b
                for b in await self._briefs.of_task(brief.task_id)
                if b.session_id == brief.session_id
            ),
            None,
        )
        return dataclasses.replace(brief, version=latest.version if latest else 0)

    async def _fail(self, brief: Brief, reason: str) -> None:
        await self._save(
            dataclasses.replace(brief, status=BriefStatus.FAILED, error=reason)
        )

    async def _save(self, brief: Brief) -> Brief:
        """Saves the brief by CAS on the version it was read at. Lost to another process's save of the same session's
        brief, it saves over the latest one: the briefs of one session are told apart by the lock and `_sending`."""
        try:
            saved = await self._briefs.save(brief)
        except RunChanged:
            saved = await self._briefs.save(await self._current(brief))
        for listener in self._listeners:
            listener()
        return saved


def _key(brief: Brief) -> tuple[int, str]:
    return brief.task_id, brief.session_id
