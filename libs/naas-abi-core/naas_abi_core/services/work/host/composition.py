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
  (`SchedulesSchedulePlaces`);
- the operations of a run's agent on its own task (`AgentTaskOps`, which `WorkService.agent_task` calls) go through the
  board, take its files through `AgentUploads`, read the links (`TaskOrder`) and where the work stands
  (`RunsLandingStatus`), and land nothing: landing is not an agent's operation yet (`RefusingLandings`).

The ports of later phases stay on in-memory or refusing adapters (the work service's `AGENTS.md`, "Host").
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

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
from naas_abi_core.services.work.board.domain.agent_ops import AgentTaskOps
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import (
    AfterKind,
    AgentLink,
    InvalidTask,
    Task,
)
from naas_abi_core.services.work.board.domain.task_order import TaskOrder
from naas_abi_core.services.work.board.domain.uploads import IDLE, AgentUploads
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
from naas_abi_core.services.work.runs.adapters.secondary.profile_offered_models import (
    ProfileOfferedModels,
)
from naas_abi_core.services.work.runs.adapters.secondary.sources import (
    BoardTasks,
    CatalogProjects,
)
from naas_abi_core.services.work.runs.domain.providers import PROVIDERS as AGENTS
from naas_abi_core.services.work.runs.domain.service import RunService
from naas_abi_core.services.work.runs.ports import (
    LandingRepository,
    OfferedModels,
    Runs,
)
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
    PROVIDERS,
    InMemoryRecipeCheck,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_seed_source import (
    InMemorySeedSource,
)
from naas_abi_core.services.work.workflows.adapters.secondary.schedules_schedule_places import (
    SchedulesSchedulePlaces,
)
from naas_abi_core.services.work.workflows.domain.catalog import WorkflowCatalog
from naas_abi_core.services.work.workflows.domain.models import SeedData
from naas_abi_core.services.work.workflows.domain.recipes import (
    ProfileNames,
    ProfileRecipeCheck,
)
from naas_abi_core.services.work.workflows.domain.standard import CLAUDE
from naas_abi_core.services.work.workflows.ports import AgentProfiles, RecipeCheck

log = logging.getLogger(__name__)


def profile_names(profiles: Mapping[str, str] | None = None) -> ProfileNames:
    """The engine's map from agent providers to `agent_session` profiles (`services.work.profiles`), with the efforts
    each provider takes."""
    return ProfileNames(
        dict(profiles or {}),
        {provider.id: provider.efforts for provider in AGENTS.values()},
    )


@dataclass(frozen=True)
class RecipeBinding:
    """How the workspaces' recipes are checked. `names`: the profile a recipe's provider names. `profiles`: the agent
    profiles of a workspace, as the caller reads them (`AgentSessionProfiles`); without them (no `agent_session`
    service), a recipe names an agent provider or a profile the map gives, and no model is offered."""

    names: ProfileNames = field(default_factory=profile_names)
    profiles: Callable[[str], AgentProfiles] | None = None

    def check(self, workspace: str) -> RecipeCheck:
        if self.profiles is None:
            return InMemoryRecipeCheck(
                providers=(*PROVIDERS, *self.names.profiles.values())
            )
        return ProfileRecipeCheck(self.profiles(workspace), self.names)

    def offered_models(self) -> OfferedModels | None:
        """`runs.OfferedModels` on the same profiles; None without them."""
        if self.profiles is None:
            return None
        return ProfileOfferedModels(self.profiles, self.names)

    @property
    def seed_agent(self) -> str:
        """The profile Standard's agents start: the one the engine maps Claude Code to."""
        return self.names.profile_of(CLAUDE)


# Why an agent's `land` is refused: landing is not an operation of agents yet.
NO_AGENT_LANDING = "An agent does not land its task here: the work service lands it."


class RefusingLandings:
    """`Landings` that land nothing: an agent's `land` is refused."""

    async def land(self, task_id: int, agent: AgentLink) -> None:
        raise InvalidTask(NO_AGENT_LANDING)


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
    seed_agent: str = CLAUDE
    landings: LandingRepository | None = None
    # The operations of the agents of the workspace's runs on their own tasks (`WorkService.agent_task`).
    agent_ops: AgentTaskOps | None = None
    _project_locks: dict[int, asyncio.Lock] = field(default_factory=dict)
    # The adapters that join this board to the coordinators, the waits and the Masters of its organisation, made at
    # their first use (`organisation_adapters.py`).
    joined: dict[str, Any] = field(default_factory=dict)

    def project_lock(self, project_id: int) -> asyncio.Lock:
        """Held by a task's create and a project's delete: no task is added to a project between the check that it
        has none and its delete."""
        return self._project_locks.setdefault(project_id, asyncio.Lock())

    async def adopt(self) -> None:
        """Before the workspace serves: its Standard workflows are seeded once, then the stage engine adopts what a
        stopped process left (`RunService.adopt`) and the links let go of the tasks that landed meanwhile."""
        await self.workflows.seed(InMemorySeedSource(SeedData(agent=self.seed_agent)))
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
    recipes: RecipeBinding | None = None,
    owners: OwnerAccess | None = None,
) -> WorkspaceWork:
    """`sessions`: the agent sessions runs start (`AgentSessionRuns`, or `RefusingRuns` without the `agent_session`
    service).
    `labels`: the names of the projects the board's links reach, in every workspace.
    `recipes`: how its workflows' recipes are checked (the agent providers alone by default).
    `owners`: whether a schedule's owner works on its project (`IAMOwnerAccess`); None: they always do."""
    recipes = recipes or RecipeBinding()
    workflow_catalog: list[
        WorkflowCatalog
    ] = []  # built after the board, which it reads

    def workflows() -> WorkflowCatalog:
        return workflow_catalog[0]

    projects = ProjectCatalog(
        DocumentProjectRepository(store, workspace, organisation),
        workflows=CatalogWorkflowDefaults(workflows),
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
            recipes.check(workspace),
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
        profiles=recipes.names.profiles,
    )
    _follow(board, order, engine)
    agent_ops = AgentTaskOps(
        board,
        RefusingLandings(),
        RunsLandingStatus(run_repository, landings),
        uploads=AgentUploads(board, files, clock=clock),
        order=order,
    )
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
        recipes.seed_agent,
        landings,
        agent_ops,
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
