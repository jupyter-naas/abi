"""The domains of one workspace, assembled on the document adapters (namespace `naas_abi_core.services.work`) and
object storage, with the adapters that join two domains. One per workspace, in the process that holds the work lease.

What a domain hears from another:

- the board's creates, moves, links, deletes, archives and halts start and stop the stage engine's sessions
  (`RunService`), and a link that no longer holds a task's build starts its column's agents;
- a run written with a stage change is marked real before its entry leaves the task's card
  (`TaskBoard.on_stage_ops_leaving(RunService.mark_real)`), and the board reads a build's hold on the task's branch
  from the runs and the cards (`RunsTargetRules(tasks=)`);
- the workflows tasks follow come from the workflows catalog, the one a project's new tasks follow from the projects
  catalog;
- the schedules make their tasks on the board (`BoardTaskMaker`), register their jobs in the due index
  (`DocumentScheduleJobs`, read by the tick), and the workflows catalog reads where they start
  (`SchedulesSchedulePlaces`).

The ports of later phases stay on in-memory or refusing adapters (the work service's `AGENTS.md`, "Host").
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.work.board.adapters.secondary.catalog_project_directory import (
    CatalogProjectDirectory,
)
from naas_abi_core.services.work.board.adapters.secondary.catalog_workflow_source import (
    CatalogWorkflowSource,
)
from naas_abi_core.services.work.board.adapters.secondary.document_board_settings import (
    DocumentBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_event_repository import (
    DocumentTaskEventRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_file_repository import (
    DocumentTaskFileRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_links import (
    DocumentTaskLinks,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_note_repository import (
    DocumentTaskNoteRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_repository import (
    DocumentTaskRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_column_sessions import (
    RunsColumnSessions,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_landing_status import (
    RunsLandingStatus,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_target_rules import (
    RunsTargetRules,
)
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import AfterKind, Task
from naas_abi_core.services.work.board.domain.task_order import TaskOrder
from naas_abi_core.services.work.board.domain.uploads import IDLE
from naas_abi_core.services.work.board.ports import ProjectLabels
from naas_abi_core.services.work.projects.adapters.secondary.catalog_workflow_defaults import (
    CatalogWorkflowDefaults,
)
from naas_abi_core.services.work.projects.adapters.secondary.document_project_repository import (
    DocumentProjectRepository,
)
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog
from naas_abi_core.services.work.runs.adapters.secondary.catalog_run_workflows import (
    CatalogRunWorkflows,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_landing_repository import (
    DocumentLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_run_repository import (
    DocumentRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.sources import (
    BoardTasks,
    CatalogProjects,
)
from naas_abi_core.services.work.runs.domain.service import RunService
from naas_abi_core.services.work.runs.ports import Runs
from naas_abi_core.services.work.schedules.adapters.secondary.board_task_maker import (
    BoardTaskMaker,
)
from naas_abi_core.services.work.schedules.adapters.secondary.document_schedule_jobs import (
    DocumentScheduleJobs,
)
from naas_abi_core.services.work.schedules.adapters.secondary.document_schedule_repository import (
    DocumentScheduleRepository,
)
from naas_abi_core.services.work.schedules.adapters.secondary.native_cron import (
    NativeCron,
)
from naas_abi_core.services.work.schedules.domain.schedules import Schedules
from naas_abi_core.services.work.schedules.ports import OwnerAccess
from naas_abi_core.services.work.store.documents import WorkStore
from naas_abi_core.services.work.workflows.adapters.secondary.board_task_places import (
    BoardTaskPlaces,
)
from naas_abi_core.services.work.workflows.adapters.secondary.catalog_project_workflows import (
    CatalogProjectWorkflows,
)
from naas_abi_core.services.work.workflows.adapters.secondary.document_workflow_repository import (
    DocumentWorkflowRepository,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_recipe_check import (
    InMemoryRecipeCheck,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_seed_source import (
    InMemorySeedSource,
)
from naas_abi_core.services.work.workflows.adapters.secondary.schedules_schedule_places import (
    SchedulesSchedulePlaces,
)
from naas_abi_core.services.work.workflows.domain.catalog import WorkflowCatalog

log = logging.getLogger(__name__)


@dataclass
class WorkspaceWork:
    """The domains of one workspace."""

    workspace: str
    organisation: str
    projects: ProjectCatalog
    workflows: WorkflowCatalog
    board: TaskBoard
    order: TaskOrder
    runs: RunService
    tasks: DocumentTaskRepository
    files: DocumentTaskFileRepository
    schedules: Schedules
    _project_locks: dict[int, asyncio.Lock] = field(default_factory=dict)

    def project_lock(self, project_id: int) -> asyncio.Lock:
        """Held by a task's create and a project's delete: no task is added to a project between the check that it
        has none and its delete."""
        return self._project_locks.setdefault(project_id, asyncio.Lock())

    async def adopt(self) -> None:
        """Before the workspace serves: its Standard workflows are seeded once, then the stage engine adopts what a
        stopped process left (`RunService.adopt`) and the links let go of the tasks that landed meanwhile."""
        await self.workflows.seed(InMemorySeedSource())
        await self.runs.adopt()
        await self.order.adopt()

    async def sweep(self, now: datetime) -> int:
        """The sweep rules of the workspace's projects: what stopped writes left in the cards, bodies and
        reservations (`DocumentTaskRepository.sweep`), idle uploads and orphan bytes (`DocumentTaskFileRepository
        .sweep`), and the events of stage changes (`TaskBoard.sweep_history`). How many documents it changed."""
        changed = 0
        for project_id in await self.board.project_ids():
            changed += await self.tasks.sweep(project_id, now)
            changed += await self.files.sweep(project_id, now - IDLE)
            changed += await self.board.sweep_history(project_id, now)
        return changed

    async def follow_up(self) -> tuple[dict[str, int], bool]:
        """Each live agent session of the workspace's runs, its state read again and acted on as a report
        (`RunService.follow_up`): a report the bus lost is late, not lost. The live sessions, by id, with their task's
        id, and whether every project was read (a project whose runs could not be read is logged, and the others are
        read still)."""
        live: dict[str, int] = {}
        complete = True
        for project_id in await self.board.project_ids():
            try:
                live.update(await self.runs.follow_up(project_id))
            except Exception:
                complete = False
                log.exception(
                    "work: the runs of project %s were not followed up", project_id
                )
        return live, complete

    async def settled(self) -> None:
        """Waits for the work the domains started in the background (tests, shutdown)."""
        await self.runs.settled()
        await self.order.settled()


def compose(
    store: WorkStore,
    objects: ObjectStorageService,
    workspace: str,
    organisation: str,
    sessions: Runs,
    labels: ProjectLabels,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    owners: OwnerAccess | None = None,
) -> WorkspaceWork:
    """`sessions`: the agent sessions runs start (`AgentSessionRuns`, or `RefusingRuns` without the `agent_session`
    service).
    `labels`: the names of the projects the board's links reach, in every workspace.
    `owners`: whether a schedule's owner works on its project (`IAMOwnerAccess`); None: they always do."""
    workflow_catalog: list[
        WorkflowCatalog
    ] = []  # built after the board, which it reads

    def workflows() -> WorkflowCatalog:
        return workflow_catalog[0]

    projects = ProjectCatalog(
        DocumentProjectRepository(store, workspace, organisation),
        workflows=CatalogWorkflowDefaults(workflows),
        clock=clock,
        workspace_name=workspace,
    )
    tasks = DocumentTaskRepository(store, clock)
    files = DocumentTaskFileRepository(store, objects, clock)
    run_repository = DocumentRunRepository(store)
    landings = DocumentLandingRepository(store)
    column_sessions = RunsColumnSessions(run_repository)
    board = TaskBoard(
        tasks,
        DocumentTaskNoteRepository(store),
        CatalogProjectDirectory(projects),
        InMemoryArchiveRules(),
        DocumentBoardSettings(store, workspace),
        CatalogWorkflowSource(workflows, projects),
        clock=clock,
        target_rules=RunsTargetRules(run_repository, tasks=tasks),
        files=files,
        sessions=column_sessions,
        events=DocumentTaskEventRepository(store),
    )
    schedules = Schedules(
        DocumentScheduleRepository(
            store, objects, CatalogProjectDirectory(projects), clock
        ),
        NativeCron(),
        BoardTaskMaker(board),
        clock=clock,
        owners=owners,
        jobs=DocumentScheduleJobs(store, workspace, clock),
    )
    workflow_catalog.append(
        WorkflowCatalog(
            DocumentWorkflowRepository(store, workspace),
            CatalogProjectWorkflows(projects),
            InMemoryRecipeCheck(),
            tasks=BoardTaskPlaces(board),
            schedules=SchedulesSchedulePlaces(schedules),
        )
    )
    order = TaskOrder(
        board,
        DocumentTaskLinks(store),
        RunsLandingStatus(run_repository, landings),
        labels,
        clock=clock,
        sessions=column_sessions,
    )
    engine = RunService(
        BoardTasks(board, CatalogRunWorkflows(workflows), order),
        CatalogProjects(projects, workspace),
        sessions,
        run_repository,
        clock=clock,
    )
    _follow(board, order, engine)
    return WorkspaceWork(
        workspace,
        organisation,
        projects,
        workflows(),
        board,
        order,
        engine,
        tasks,
        files,
        schedules,
    )


def _follow(board: TaskBoard, order: TaskOrder, engine: RunService) -> None:
    """The stage engine hears the board and the links."""

    def moved(task: Task, before: Task) -> None:
        engine.task_moved(task.id, task.stage, before.stage, before.stage_since)

    def workflow_changed(task: Task, before: Task) -> None:
        engine.workflow_changed(task.id, moved=task.stage != before.stage)

    def lifted(task: Task, kind: AfterKind) -> None:
        if kind is AfterKind.STARTS:
            engine.links_lifted(task.id)

    board.on_create(lambda task: engine.task_created(task.id))
    board.on_move(moved)
    board.on_workflow(workflow_changed)
    board.on_link(lambda task, agent: engine.agent_linked(task.id, agent.session_id))
    board.on_unlink(
        lambda task, agent: engine.agent_unlinked(task.id, agent.session_id)
    )
    board.on_delete(lambda task: engine.task_deleted(task.id))
    board.on_archive(lambda task: engine.task_archived(task.id))
    board.on_halt(lambda task: engine.task_halted(task.id))
    board.on_stage_ops_leaving(engine.mark_real)
    order.on_lift(lifted)
