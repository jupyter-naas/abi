"""A task and its agents as coordinators act on them, through the work service's own domains in-process: the board
(notes, subtasks in the owner's place, moves along agents' edges, tasks created at once), the runs (remind, start,
resume, as the web's buttons do; a landing retried as the owner's Retry does and the task's pull request reopened), and
the agent sessions (`coordinator_session` reads one's open requests, each with its id, and latest events,
`coordinator_answer` answers the request it names, `coordinator_tell` prompts it). Each refusal comes back as ActionRefused, saying why."""

import contextlib
from collections.abc import Awaitable, Callable, Iterator
from typing import Protocol

from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import (
    AfterKind,
    TaskError,
    TaskNotFound,
    UnknownProject,
)
from naas_abi_core.services.work.board.domain.workflow import agent_moves
from naas_abi_core.services.work.coordinators.domain.models import (
    NOT_ITS_RUN,
    ActionRefused,
    ColumnView,
    CreatedTask,
    SessionView,
    TaskView,
)
from naas_abi_core.services.work.runs.domain.models import (
    PullStatus,
    Run,
    RunError,
    SessionBlocked,
    TaskLanding,
)
from naas_abi_core.services.work.runs.ports import Runs
from naas_abi_core.services.work.workflows.domain.models import Workflow as Graph


class RunActions(Protocol):
    """The runs' own buttons, as the web's routes call them (`runs.domain.service.RunService`), and the task a run works
    for (`task_of`, None for no such run)."""

    async def task_of(self, run_id: str) -> int | None: ...

    async def remind(self, run_id: str) -> Run: ...

    async def resume(self, run_id: str, *, lift_hold: bool = True) -> Run: ...

    async def start(
        self, task_id: int, agent: str, *, lift_hold: bool = True
    ) -> Run: ...


class SessionRequests(Protocol):
    """An agent session's open request and latest events, and the answer to that request: what the agent session
    service shows the owner. Raises LookupError for a session it doesn't know, ValueError for an answer it refuses."""

    async def session(self, session_id: str, events: int) -> str: ...

    async def answer(self, session_id: str, request_id: str, answer: str) -> None: ...


class LandingActions(Protocol):
    """The owner's Retry of a failed landing."""

    async def land(self, task_id: int, *, allow_held: bool = True) -> TaskLanding: ...


class PullActions(Protocol):
    """The task's pull request, which the work service opened."""

    async def reopen(self, task_id: int) -> PullStatus: ...


class LinkActions(Protocol):
    """Tasks that come after other tasks (`board.domain.task_order.TaskOrder`)."""

    async def link(
        self,
        task_id: int,
        other_id: int,
        kind: AfterKind = AfterKind.STARTS,
        by: str = "you",
    ) -> bool: ...

    async def remove(self, task_id: int, other_id: int, by: str = "you") -> bool: ...


class BoardTaskAgents:
    def __init__(
        self,
        board: TaskBoard,
        graph: Callable[[int], Awaitable[Graph]],
        sessions: Callable[[int], Awaitable[list[Run]]],
        landing: Callable[[int], Awaitable[TaskLanding | None]],
        runs: RunActions,
        agent_sessions: Runs,
        requests: SessionRequests | None = None,
        landings: LandingActions | None = None,
        pulls: PullActions | None = None,
        order: LinkActions | None = None,
        first_owner: Callable[[int], Awaitable[str | None]] | None = None,
        session_owners: Callable[[set[str]], Awaitable[dict[str, str]]] | None = None,
    ) -> None:
        """`graph`: a workflow by id, with its agents' labels (LookupError when it is gone); `sessions`: a task's runs,
        newest first; `landing`: a task's latest landing. One task's alone are read for each view. `agent_sessions`:
        the `Runs` port, which `tell` prompts. `requests`: what reads and answers a session's open request; refused
        without it. `landings` and `pulls`: the owner's Retry and the task's pull request; refused without them.
        `order`: the tasks' links, which a coordinator sets on the owner's behalf; none without it.
        `first_owner(project_id)`: whose a task a coordinator creates is when it names no owner; without it, no one's.
        `session_owners(ids)`: the person each agent session belongs to (its principal id), by session id, one left out
        when not known; without it none is known, and a coordinator acts on no agent session of the task."""
        self._board = board
        self._graph = graph
        self._sessions = sessions
        self._landing = landing
        self._runs = runs
        self._agent_sessions = agent_sessions
        self._requests = requests
        self._landings = landings
        self._pulls = pulls
        self._order = order
        self._first_owner = first_owner
        self._session_owners = session_owners

    async def _owners(self, session_ids: set[str]) -> dict[str, str]:
        if self._session_owners is None or not session_ids:
            return {}
        return await self._session_owners(session_ids)

    async def task(self, task_id: int) -> TaskView | None:
        try:
            task = await self._board.task(task_id)
        except TaskNotFound:
            return None
        workflow = await self._board.workflow_of(task)
        try:
            graph: Graph | None = await self._graph(workflow.id)
        except LookupError:
            graph = None
        columns_of = graph.columns if graph is not None else ()
        labels = {(c.id, a.id): a.label for c in columns_of for a in c.agents}
        # An agent linked by hand in another column is named as the workflow names that agent anywhere.
        anywhere = {a.id: a.label for c in columns_of for a in c.agents}
        columns = tuple(
            ColumnView(c.id, c.label, c.lands, c.final, c.split, c.pull_request)
            for c in workflow.columns
        )
        runs = await self._sessions(task.id)
        owners = await self._owners(
            {run.session_id for run in runs if run.session_id is not None}
            | {link.session_id for link in task.agents}
        )
        sessions = tuple(
            SessionView(
                run.id,
                run.agent,
                labels.get((run.column, run.agent))
                or anywhere.get(run.agent)
                or run.agent
                or "agent you linked",
                run.column,
                run.shown.value,
                run.session_id,
                run.error,
                run.ended_at,
                run.end_reason,
                run.origin.value,
                run.role.value,
                owners.get(run.session_id) if run.session_id is not None else None,
            )
            for run in runs
        )
        landing = await self._landing(task.id)
        return TaskView(
            task.id,
            task.project_id,
            task.title,
            task.stage,
            columns,
            agent_moves(workflow, task.stage),
            sessions,
            tuple(link.session_id for link in task.agents),
            task.archived,
            await self._board.held(task) if not task.archived else None,
            landing.error
            if landing is not None and landing.status.value == "failed"
            else None,
            task.lands,
            landing.status.value if landing is not None else None,
            landing.started_at if landing is not None else None,
            landing.nothing if landing is not None else None,
            parent_id=task.parent_id,
            owner_id=task.owner_id,
            linked_owners=tuple(owners.get(link.session_id) for link in task.agents),
        )

    async def session(self, session_id: str, events: int) -> str:
        requests = self._session_requests()
        try:
            return await requests.session(session_id, events)
        except LookupError as error:
            raise ActionRefused(f"No agent session {session_id}.") from error

    async def answer(self, session_id: str, request_id: str, answer: str) -> None:
        requests = self._session_requests()
        try:
            await requests.answer(session_id, request_id, answer)
        except LookupError as error:
            raise ActionRefused(f"No agent session {session_id}.") from error
        except ValueError as error:
            raise ActionRefused(str(error)) from error

    async def tell(self, session_id: str, text: str) -> bool:
        """Prompts the session: False while it waits for an answer to a request, as it takes nothing then."""
        try:
            await self._agent_sessions.prompt(session_id, text)
        except SessionBlocked:
            return False
        except RunError as error:
            raise ActionRefused(str(error)) from error
        return True

    async def remind(self, task_id: int, run_id: str) -> None:
        await self._its_run(task_id, run_id)
        with _refused():
            await self._runs.remind(run_id)

    async def restart(self, task_id: int, agent: str) -> None:
        with _refused():
            await self._runs.start(
                task_id, agent, lift_hold=False
            )  # only the owner lifts a hold

    async def resume(self, task_id: int, run_id: str) -> None:
        await self._its_run(task_id, run_id)
        with _refused():
            await self._runs.resume(
                run_id, lift_hold=False
            )  # only the owner lifts a hold

    async def _its_run(self, task_id: int, run_id: str) -> None:
        """Refuses a run of another task, or none: the caller's rights were checked on the task it named."""
        if await self._runs.task_of(run_id) != task_id:
            raise ActionRefused(NOT_ITS_RUN.format(run=run_id, task=task_id))

    async def note(self, task_id: int, author: str, body: str) -> None:
        with _refused():
            await self._board.add_note(task_id, body, author)

    async def subtask(
        self,
        parent_id: int,
        title: str,
        description: str,
        after: tuple[int, ...],
        who: str,
    ) -> int:
        with _refused():
            return (
                await self._board.add_subtask(
                    parent_id, title, description, after, who=who
                )
            ).id

    async def move(self, task_id: int, column: str, expect: str, who: str) -> None:
        with _refused():
            await self._board.steer(task_id, column, expect, who)

    async def new_task(
        self,
        project_id: int,
        title: str,
        description: str,
        column: str | None,
        who: str,
        idempotency_key: str | None = None,
        owner: str | None = None,
    ) -> CreatedTask:
        with _refused():
            try:
                owner_id = owner
                if owner_id is None and self._first_owner is not None:
                    owner_id = await self._first_owner(project_id)
                task, label = await self._board.coordinator_create_task(
                    project_id,
                    title,
                    description,
                    column,
                    who,
                    owner_id,
                    idempotency_key=idempotency_key,
                )
            except UnknownProject as error:
                raise ActionRefused(f"No project {project_id}.") from error
        return CreatedTask(task.id, task.title, label)

    async def made_with(self, idempotency_key: str) -> tuple[int, CreatedTask] | None:
        task = await self._board.with_key(idempotency_key)
        if task is None:
            return None
        column = (await self._board.workflow_of(task)).column(task.stage)
        label = column.label if column is not None else task.stage
        return task.project_id, CreatedTask(task.id, task.title, label)

    async def retry_landing(self, task_id: int) -> None:
        if self._landings is None:
            raise ActionRefused("Landings aren't retried here.")
        with _refused(), _gone(task_id):
            await self._landings.land(
                task_id, allow_held=False
            )  # only the owner lifts a hold

    async def reopen_pull(self, task_id: int) -> int:
        if self._pulls is None:
            raise ActionRefused("The work service opens no pull requests here.")
        with _refused(), _gone(task_id):
            return (await self._pulls.reopen(task_id)).number

    async def link(self, task_id: int, other_id: int, lands: bool, who: str) -> bool:
        order = self._links()
        with _refused():
            return await order.link(
                task_id,
                other_id,
                AfterKind.LANDS if lands else AfterKind.STARTS,
                by=who,
            )

    async def unlink(self, task_id: int, other_id: int, who: str) -> bool:
        order = self._links()
        with _refused():
            return await order.remove(task_id, other_id, by=who)

    def _links(self) -> LinkActions:
        if self._order is None:
            raise ActionRefused("Tasks don't come after other tasks here.")
        return self._order

    def _session_requests(self) -> SessionRequests:
        if self._requests is None:
            raise ActionRefused("Agent sessions' requests aren't read here.")
        return self._requests


@contextlib.contextmanager
def _gone(task_id: int) -> Iterator[None]:
    """The runs' LookupError: the task was deleted since the op read it."""
    try:
        yield
    except LookupError as error:
        raise ActionRefused(f"No task #{task_id}.") from error


@contextlib.contextmanager
def _refused() -> Iterator[None]:
    """What the board or the runs refused, as ActionRefused saying why."""
    try:
        yield
    except TaskNotFound as error:
        raise ActionRefused(f"No task #{error}.") from error
    except (TaskError, RunError) as error:
        raise ActionRefused(str(error)) from error
