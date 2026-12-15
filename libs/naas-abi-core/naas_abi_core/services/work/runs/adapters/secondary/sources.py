"""How the runs domain reads the other domains: the board's tasks with the workflow each follows, and the catalog's
projects."""

import dataclasses
from collections.abc import Iterable
from datetime import datetime

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import (
    WORK,
    YOU,
    AgentLink,
    CommentSide,
    EventKind,
    LineComment,
    LinkView,
    Task,
    TaskArchived,
)
from naas_abi_core.services.work.board.domain.models import Workflow as BoardWorkflow
from naas_abi_core.services.work.board.domain.task_order import TaskOrder
from naas_abi_core.services.work.board.domain.workflow import hold_reason
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog
from naas_abi_core.services.work.runs.domain.models import (
    NO_WORKFLOW,
    CommentInfo,
    FileInfo,
    ForgeInfo,
    InstructionLayer,
    InstructionLevel,
    LinkInfo,
    MovedIn,
    NoteInfo,
    ProjectInfo,
    Summary,
    TaskInfo,
    Workflow,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.runs.ports import InFlight, WorkflowSource


class BoardTasks:
    def __init__(
        self,
        board: TaskBoard,
        workflows: WorkflowSource,
        order: TaskOrder | None = None,
    ) -> None:
        """Each task comes with the workflow it follows, as the board resolves it, read from `workflows`, and what its
        links to other tasks hold back, from `order`: without it, nothing."""
        self._board = board
        self._workflows = workflows
        self._order = order

    async def task(self, task_id: int) -> TaskInfo:
        task = await self._board.view(task_id)
        [(followed, workflow)] = (await self._workflows_of([task])).values()
        info = _info(task, hold_reason(task, followed), workflow, task.subtask_ids)
        info = dataclasses.replace(
            info, workflow_open=await self._board.fixed(task) is None
        )
        if self._order is None:
            return info
        waits = await self._order.waits(task)
        return dataclasses.replace(
            info,
            starts_after=waits.starts,
            lands_after=waits.lands,
            linked=tuple(_link_info(link, task.project_id) for link in waits.links),
            linked_before=tuple(
                _link_info(link, task.project_id) for link in waits.before
            ),
        )

    async def project_ids(self) -> list[int]:
        return await self._board.project_ids()

    async def begin(
        self,
        task_id: int,
        waiting: str,
        column: str,
        by: Actor | None = None,
        in_flight: InFlight | None = None,
    ) -> datetime:
        try:
            moved = await self._board.begin(task_id, waiting, column, by, in_flight)
        except TaskArchived as archived:
            raise LookupError(str(archived)) from archived
        assert moved.stage_since is not None
        return moved.stage_since

    async def take_over(self, task_id: int) -> None:
        await self._board.take_over(task_id)

    async def tasks_in(self, project_id: int) -> list[TaskInfo]:
        return await self._infos(
            [
                task
                for task in await self._board.tasks()
                if task.project_id == project_id
            ]
        )

    async def archived_in(self, project_id: int) -> list[TaskInfo]:
        return await self._infos(
            [
                task
                for task in await self._board.archived()
                if task.project_id == project_id
            ]
        )

    async def _infos(self, tasks: list[Task]) -> list[TaskInfo]:
        """Held as their workflows say now: whether the work service starts agents on a task follows them."""
        workflows = await self._workflows_of(tasks)
        infos = []
        for task in tasks:
            followed, workflow = workflows[task.id]
            infos.append(
                _info(task, hold_reason(task, followed), workflow, task.subtask_ids)
            )
        return infos

    async def _workflows_of(
        self, tasks: Iterable[Task]
    ) -> dict[int, tuple[BoardWorkflow, Workflow]]:
        """Each task's workflow as the board resolves it, by task id, with the board's workflows read once: as the
        board runs it (for its holds), and as runs read it, each one read once."""
        followed = await self._board.workflows_of(tasks)
        read: dict[int, Workflow] = {}
        for workflow_id in {workflow.id for workflow in followed.values()}:
            try:
                read[workflow_id] = await self._workflows.workflow(workflow_id)
            except LookupError:
                read[workflow_id] = NO_WORKFLOW
        return {
            task_id: (workflow, read[workflow.id])
            for task_id, workflow in followed.items()
        }

    async def link_agent(
        self,
        task_id: int,
        session_id: str,
        stage: str | None = None,
        since: datetime | None = None,
        agent: str | None = None,
    ) -> None:
        try:
            await self._board.link_agent(
                task_id, AgentLink(session_id), stage, since, as_agent=agent or None
            )
        except TaskArchived as archived:
            # Off the board, as good as gone for its agents.
            raise LookupError(str(archived)) from archived

    async def unlink_agent(self, task_id: int, session_id: str) -> None:
        await self._board.unlink_agent(task_id, AgentLink(session_id))

    async def send_back(self, task_id: int, column: str) -> None:
        try:
            await self._board.system_move(task_id, column)
        except TaskArchived as archived:
            raise LookupError(str(archived)) from archived

    async def land_merged(
        self,
        task_id: int,
        column: str,
        expect: str,
        entered: datetime | None,
        note: str,
    ) -> None:
        await self._noted_move(task_id, column, expect, entered, note)

    async def conflict_back(
        self,
        task_id: int,
        column: str,
        expect: str,
        entered: datetime | None,
        note: str,
    ) -> None:
        await self._noted_move(task_id, column, expect, entered, note)

    async def _noted_move(
        self,
        task_id: int,
        column: str,
        expect: str,
        entered: datetime | None,
        note: str,
    ) -> None:
        try:
            await self._board.system_move(
                task_id, column, expect=expect, entered=entered, note=note
            )
        except TaskArchived as archived:
            raise LookupError(str(archived)) from archived

    async def hold_merged(
        self,
        task_id: int,
        number: int,
        note: str,
        expect: str,
        entered: datetime | None,
    ) -> None:
        try:
            await self._board.pull_merged(
                task_id, number, note, expect=expect, entered=entered
            )
        except TaskArchived as archived:
            raise LookupError(str(archived)) from archived

    async def landing_refused(self, task_id: int) -> None:
        await self._board.landing_refused(task_id)

    async def task_landed(self, task_id: int) -> None:
        await self._board.landed(task_id)

    async def moved_in(self, task_id: int) -> MovedIn | None:
        task = await self._board.task(task_id)
        # A move within its column (a new place on the board) enters nothing: it is not a move into it.
        moves = [
            event
            for event in await self._board.history(task_id)
            if event.kind is EventKind.MOVED
            and event.target == task.stage
            and event.source != task.stage
        ]
        if not moves:
            return None
        newest = moves[-1]
        by_hand = newest.author == YOU and newest.by is not None
        # The earlier of the event's time and the card's: two reads of the clock, the card's first.
        at = min(newest.at, task.stage_since) if task.stage_since else newest.at
        return MovedIn(at, newest.by.id if by_hand and newest.by else None)

    async def notes(self, task_id: int) -> list[NoteInfo]:
        await self._board.task(task_id)
        return [
            NoteInfo(
                n.author,
                n.body,
                n.created_at,
                n.from_task_id,
                tuple(_comment(c) for c in n.comments),
                n.by.name if n.by is not None else None,
            )
            for n in await self._board.notes(task_id)
        ]

    async def files(self, task_id: int) -> list[FileInfo]:
        return [
            FileInfo(file.name, file.size, file.added_at, file.added_by)
            for file in await self._board.files(task_id)
        ]

    async def add_note(self, task_id: int, body: str) -> None:
        try:
            await self._board.add_note(task_id, body, author=WORK)
        except TaskArchived as archived:
            raise LookupError(str(archived)) from archived

    async def record_base(
        self,
        task_id: int,
        base: str | None,
        family_base: str | None = None,
        made_from: str | None = None,
        base_remote: str | None = None,
        family_base_remote: str | None = None,
    ) -> None:
        await self._board.record_base(
            task_id, base, family_base, made_from, base_remote, family_base_remote
        )

    async def fix_family_branch(self, task_id: int) -> str | None:
        return await self._board.fix_family_branch(task_id)


def _link_info(link: LinkView, project_id: int) -> LinkInfo:
    """A link as the task's agents read it: a task of another project by its number, kind and whether it landed
    alone, as an agent reads only its own project's tasks."""
    if link.project_id != project_id:
        return LinkInfo(link.other_id, link.kind.value, link.landed)
    return LinkInfo(
        link.other_id, link.kind.value, link.landed, link.title, link.project
    )


def _comment(comment: LineComment) -> CommentInfo:
    return CommentInfo(
        comment.path,
        comment.line,
        comment.end_line,
        comment.text,
        comment.body,
        comment.side is CommentSide.OLD,
    )


def _info(
    task: Task, held: str | None, workflow: Workflow, subtasks: tuple[int, ...] = ()
) -> TaskInfo:
    choices = {
        stage: AgentPreset(c.provider, c.model, c.effort)
        for stage, c in task.choices.items()
    }
    return TaskInfo(
        task.id,
        task.project_id,
        task.title,
        task.description,
        tuple(agent.session_id for agent in task.agents),
        choices,
        task.stage,
        held,
        archived=task.archived,
        stage_since=task.stage_since,
        parent_id=task.parent_id,
        subtasks=subtasks,
        after=task.after,
        target=task.effective_target,
        base=task.effective_base,
        base_remote=task.effective_base_remote,
        family_branch=task.effective_family_branch,
        new_branch=task.effective_new_branch,
        new_from=task.effective_new_from,
        made_from=task.effective_made_from,
        lands=task.lands,
        landed=task.landed,
        workflow=workflow,
        summary=Summary(task.summary, task.summary_by, task.summary_at)
        if task.summary.strip()
        else None,
        votes=dict(task.votes),
        updated_at=task.updated_at,
        owner_id=task.owner_id,
        version=task.version,
        stage_ops=tuple(task.stage_ops),
    )


class CatalogProjects:
    def __init__(self, catalog: ProjectCatalog, workspace_name: str = "") -> None:
        """`workspace_name` names the catalog's workspace in briefs."""
        self._catalog = catalog
        self._workspace_name = workspace_name

    async def project(self, project_id: int) -> ProjectInfo:
        """Read afresh on every start, resume and brief: edited instructions reach the next agent."""
        project = await self._catalog.project(project_id)
        layers = await self._catalog.instructions_for(project_id)
        return ProjectInfo(
            project.id,
            project.name,
            self._workspace_name or project.workspace,
            tuple(
                InstructionLayer(
                    InstructionLevel(layer.level.value), layer.name, layer.text
                )
                for layer in layers
            ),
            project.setup,
            project.workflow_id,
            workspace_id=project.workspace,
            forge=ForgeInfo(project.repository) if project.repository else None,
            pull_requests=project.pull_requests,
            default_branch=project.default_branch,
        )
