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
- with a `LandingBinding` (the engine's `source_control` service), the landing: a move into the column that opens a
  pull request (QA, on Standard) opens or updates it (`PullRequestService`), a move into the column that lands (Done)
  lands the task (`LandingService`, through `PullLanding`), a change of a started task's branch is checked on the forge
  and moves its pull request (`RunsRetargets`), and the board archives what landed (`LandingArchiveRules`). The landing
  tells the stage engine when it starts and when git refuses it, and the links when a task landed.
- with it too, the protection of the branches where tasks land (`LandingBranches`): it hears each project saved, and each
  task that chooses a branch to land on.
- the operations of a run's agent on its own task (`AgentTaskOps`, which `WorkService.agent_task` calls) go through the
  board, take its files through `AgentUploads`, read the links (`TaskOrder`) and where the work stands
  (`RunsLandingStatus`), and land nothing: landing is not an agent's operation yet (`RefusingLandings`).

The ports of later phases stay on in-memory or refusing adapters (the work service's `AGENTS.md`, "Host").
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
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
from naas_abi_core.services.work.board.adapters.secondary.landing_archive_rules import (
    LandingArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_column_sessions import (
    RunsColumnSessions,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_landing_status import (
    RunsLandingStatus,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_retargets import (
    RunsRetargets,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_target_rules import (
    RunsTargetRules,
)
from naas_abi_core.services.work.board.domain.agent_ops import AgentTaskOps
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.files import MAX_FILE_SIZE
from naas_abi_core.services.work.board.domain.models import (
    AfterKind,
    AgentLink,
    FileUpload,
    InvalidTask,
    Task,
    TaskLink,
)
from naas_abi_core.services.work.board.domain.task_order import TaskOrder
from naas_abi_core.services.work.board.domain.uploads import IDLE, AgentUploads
from naas_abi_core.services.work.board.ports import ProjectLabels
from naas_abi_core.services.work.host.shared_reads import SharedReads
from naas_abi_core.services.work.projects.adapters.secondary.catalog_workflow_defaults import (
    CatalogWorkflowDefaults,
)
from naas_abi_core.services.work.projects.adapters.secondary.document_project_repository import (
    DocumentProjectRepository,
)
from naas_abi_core.services.work.projects.adapters.secondary.source_control_branch_lister import (
    SourceControlBranchLister,
)
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog
from naas_abi_core.services.work.protection.adapters.secondary.board_project_places import (
    BoardProjectPlaces,
    branch_chosen,
)
from naas_abi_core.services.work.protection.adapters.secondary.document_landing_branches import (
    DocumentLandingBranches,
)
from naas_abi_core.services.work.protection.adapters.secondary.source_control_branch_protection import (
    SourceControlBranchProtection,
)
from naas_abi_core.services.work.protection.domain.service import LandingBranches
from naas_abi_core.services.work.runs.adapters.secondary.board_rounds import BoardRounds
from naas_abi_core.services.work.runs.adapters.secondary.catalog_run_workflows import (
    CatalogRunWorkflows,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_landing_repository import (
    DocumentLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_pull_request_repository import (
    DocumentPullRequestRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_run_repository import (
    DocumentRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.profile_offered_models import (
    ProfileOfferedModels,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_default_branches import (
    SourceControlDefaultBranches,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_landing import (
    SourceControlForges,
    SourceControlLands,
    SourceControlRetargeting,
)
from naas_abi_core.services.work.runs.adapters.secondary.sources import (
    BoardTasks,
    CatalogProjects,
)
from naas_abi_core.services.work.runs.domain.closing import LOOK_AGAIN, SOON, Closing
from naas_abi_core.services.work.runs.domain.landing import LandingService
from naas_abi_core.services.work.runs.domain.places import StartQueue
from naas_abi_core.services.work.runs.domain.providers import PROVIDERS as AGENTS
from naas_abi_core.services.work.runs.domain.pull_landing import (
    CHECKS_GRACE,
    HEAD_EVERY,
    HEAD_TRIES,
    PullLanding,
)
from naas_abi_core.services.work.runs.domain.pull_requests import (
    REFRESH_EVERY,
    PullRequestService,
)
from naas_abi_core.services.work.runs.domain.retarget import RetargetService
from naas_abi_core.services.work.runs.domain.service import STOP_WAIT, RunService
from naas_abi_core.services.work.runs.ports import (
    Acting,
    BranchHeads,
    Clearance,
    LandingRepository,
    OfferedModels,
    RunAudit,
    RunRepository,
    Runs,
    RunSandboxes,
    SecretScan,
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


@dataclass(frozen=True)
class ClosingBinding:
    """How the sessions of finished runs close. `sandboxes`: the look into a sandbox (`EngineRunSandboxes`); None on an
    engine with none. `member(organisation, workspace, person)`: whether the person has a role there (sync; it raises
    when IAM can't tell); None where nobody can tell: no one is then found to have left. `soon`, `look_again`: as
    `Closing`'s."""

    sandboxes: RunSandboxes | None = None
    member: Callable[[str, str, str], bool] | None = None
    soon: Sequence[float] = SOON
    look_again: timedelta = LOOK_AGAIN


@dataclass(frozen=True)
class LandingBinding:
    """How the workspaces' tasks land: forge only, on `source_control` (the engine's sync `SourceControlService`, or a
    stand-in with its methods). Each call runs with the `CallContext` of the work operation.

    `scan(workspace, runs)`: the secret scan of a workspace's projects (`SecretServiceScan` with the keys of the
    secrets given to its agents); None, or one that gives None: nothing is scanned. `acting`: whom each landing acts
    for (`CallActing`), so that one waiting for checks goes on for that person after a restart. `merge_method`: how
    the forge merges. The other fields are the domains' times (tests make them short).

    `stop_wait`: how long the stage engine lets the agents of a column the task leaves end their turn (a QA helper's
    wind-down included) before it cancels it. `stop_grace`: how long that cancel and its record may take. A landing
    waits `stop_wait + stop_grace` for the task's agents to stop: as long as the stage engine can take to stop them."""

    source_control: Any
    scan: Callable[[str, RunRepository], SecretScan | None] | None = None
    acting: Acting | None = None
    merge_method: str = "merge"
    refresh_every: float = REFRESH_EVERY
    check_every: float = REFRESH_EVERY
    head_every: float = HEAD_EVERY
    head_tries: int = HEAD_TRIES
    checks_grace: float = CHECKS_GRACE
    stop_wait: float = STOP_WAIT
    stop_grace: float = 30.0
    poll: float = 1.0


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
    # The landing, with a `LandingBinding`: None without one (no task lands, no pull request opens).
    landing: LandingService | None = None
    pulls: PullRequestService | None = None
    # The task landings' records (the organisation's coordinators read them).
    landings: LandingRepository | None = None
    # The operations of the agents of the workspace's runs on their own tasks (`WorkService.agent_task`).
    agent_ops: AgentTaskOps | None = None
    # The branches where its tasks land, and their protection on the forge, with a `LandingBinding`.
    branches: LandingBranches | None = None
    # Closes the sessions of finished runs, and their sandboxes (`runs.domain.closing`).
    closing: Closing | None = None
    _project_locks: dict[int, asyncio.Lock] = field(default_factory=dict)
    # The adapters that join this board to the coordinators, the waits and the Masters of its organisation, made at
    # their first use (`organisation_adapters.py`).
    joined: dict[str, Any] = field(default_factory=dict)
    # The reads of its board that many people ask for at the same moment.
    shared: SharedReads = field(default_factory=SharedReads)

    def project_lock(self, project_id: int) -> asyncio.Lock:
        """Held by a task's create and a project's delete: no task is added to a project between the check that it
        has none and its delete."""
        return self._project_locks.setdefault(project_id, asyncio.Lock())

    async def adopt(self) -> None:
        """Before the workspace serves: its Standard workflows are seeded once, then the stage engine adopts what a
        stopped process left (`RunService.adopt`), the links let go of the tasks that landed meanwhile, and the landing
        adopts its landings (`LandingService.adopt`: it reads the board of each project; a landing cut short fails for
        a Retry, one waiting for checks goes on)."""
        await self.workflows.seed(InMemorySeedSource(SeedData(agent=self.seed_agent)))
        await self.runs.adopt()
        await self.order.adopt()
        if self.landing is not None:
            await self.landing.adopt()

    async def start_refresh(self) -> None:
        """Reads the open pull requests of the workspace now, then every `refresh_every` seconds, project by project
        (`PullRequestService.start`), with the `CallContext` of the caller: the work host's account."""
        if self.pulls is not None:
            await self.pulls.start()

    async def stop_refresh(self) -> None:
        """At a stop: the refresh ends, and the landings waiting for checks stop waiting (the next adoption goes on
        with them)."""
        if self.pulls is not None:
            await self.pulls.stop()
        if self.landing is not None:
            await self.landing.stop_waiting()
        if self.closing is not None:
            self.closing.stop()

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

    async def close_finished(self) -> None:
        """The sessions of the runs whose task is settled close, in the background (`Closing.sweep`)."""
        if self.closing is not None:
            self.closing.sweep(await self.board.project_ids())

    async def check_people(self) -> None:
        """The runs of the people with no role left in the workspace (`Closing.check_people`)."""
        if self.closing is not None:
            await self.closing.check_people(await self.board.project_ids())

    async def settled(self) -> None:
        """Waits for the work the domains started in the background (tests, shutdown)."""
        for _ in range(
            3
        ):  # each one's work can start another's: a move, a landing, a link lifted
            await self.runs.settled()
            await self.order.settled()
            if self.pulls is not None:
                await self.pulls.settled()
            if self.landing is not None:
                await self.landing.settled()
            if self.branches is not None:
                await self.branches.settled()
            if self.closing is not None:
                await self.closing.settled()


def _in_workspace(
    audit: RunAudit, workspace: str, operation: str, ids: dict[str, Any]
) -> None:
    audit(operation, {"workspace": workspace, **ids})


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
    landing: LandingBinding | None = None,
    heads: BranchHeads | None = None,
    places: StartQueue | None = None,
    acting: Acting | None = None,
    closing: ClosingBinding | None = None,
    audit: RunAudit | None = None,
    clearance: Clearance | None = None,
) -> WorkspaceWork:
    """`sessions`: the agent sessions runs start (`AgentSessionRuns`, or `RefusingRuns` without the `agent_session`
    service).
    `labels`: the names of the projects the board's links reach, in every workspace.
    `recipes`: how its workflows' recipes are checked (the agent providers alone by default).
    `owners`: whether a schedule's owner works on its project (`IAMOwnerAccess`); None: they always do.
    `landing`: how tasks land (`source_control`); None: no task lands, and a final task archives. `heads`: the
    branches of the projects' repositories (`SourceControlBranchHeads`), for the head of each review round; None:
    rounds record no head. `places`: the queue of the starts that wait for a free place, one for every workspace of the
    host. `acting`: whom each start is for (`CallActing`), so that one that waited acts for that person. `closing`: what
    closes the sessions of finished runs; None: no look into a sandbox, and no one is found to have left. `audit`: the
    record of each start of a run (`WorkService._audit_run`). `clearance`: what is asked again right before a start that
    waited and before each merge (`IAMClearance`); None: nothing more than the act itself asks."""
    recipes = recipes or RecipeBinding()
    workflow_catalog: list[
        WorkflowCatalog
    ] = []  # built after the board, which it reads

    def workflows() -> WorkflowCatalog:
        return workflow_catalog[0]

    # The landing reads the board, the stage engine and the projects: built after them, given to the board late.
    landed: list[tuple[LandingService, PullRequestService, RetargetService]] = []
    projects = ProjectCatalog(
        DocumentProjectRepository(store, workspace, organisation),
        branches=SourceControlBranchLister(landing.source_control)
        if landing is not None
        else None,
        workflows=CatalogWorkflowDefaults(workflows),
        workspace_name=workspace,
    )
    tasks = DocumentTaskRepository(store, clock)
    files = DocumentTaskFileRepository(store, objects, clock)
    run_repository = DocumentRunRepository(store)
    landings = DocumentLandingRepository(store)
    pull_repository = DocumentPullRequestRepository(store)
    column_sessions = RunsColumnSessions(run_repository)
    engines: list[RunService] = []  # the stage engine reads the board: built after it
    board = TaskBoard(
        tasks,
        DocumentTaskNoteRepository(store),
        CatalogProjectDirectory(projects),
        LandingArchiveRules(lambda: landed[0][0], run_repository)
        if landing is not None
        else InMemoryArchiveRules(),
        DocumentBoardSettings(store, workspace),
        CatalogWorkflowSource(workflows, projects),
        clock=clock,
        target_rules=RunsTargetRules(run_repository, tasks=tasks),
        files=files,
        sessions=column_sessions,
        retargets=RunsRetargets(
            lambda: landed[0][2],
            lambda: engines[0],
            lambda: landed[0][0],
            lambda: landed[0][1],
        )
        if landing is not None
        else None,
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
        RunsLandingStatus(
            run_repository, landings, pull_repository if landing else None
        ),
        labels,
        clock=clock,
        sessions=column_sessions,
    )
    board_tasks = BoardTasks(board, CatalogRunWorkflows(workflows), order)
    run_projects = CatalogProjects(projects, workspace)
    engine = RunService(
        board_tasks,
        run_projects,
        sessions,
        run_repository,
        clock=clock,
        landings=landings if landing is not None else None,
        pulls=pull_repository if landing is not None else None,
        profiles=recipes.names.profiles,
        rounds=BoardRounds(board),
        heads=heads,
        defaults=SourceControlDefaultBranches(landing.source_control)
        if landing is not None
        else None,
        stop_wait=landing.stop_wait if landing is not None else STOP_WAIT,
        places=places,
        acting=acting,
        audit=partial(_in_workspace, audit, workspace) if audit is not None else None,
        clearance=clearance,
    )
    engines.append(engine)
    _follow(board, order, engine)
    landing_service: LandingService | None = None
    pull_requests: PullRequestService | None = None
    branches: LandingBranches | None = None
    if landing is not None:
        source_control = landing.source_control
        branches = LandingBranches(
            DocumentLandingBranches(store, workspace),
            SourceControlBranchProtection(source_control),
            BoardProjectPlaces(projects, board),
            clock,
        )
        _follow_branches(board, projects, branches)
        scan = (
            landing.scan(workspace, run_repository)
            if landing.scan is not None
            else None
        )
        lands = SourceControlLands(source_control, scan, landing.merge_method)
        pull_requests = PullRequestService(
            board_tasks,
            run_projects,
            lands,
            run_repository,
            pull_repository,
            SourceControlForges(source_control, landing.merge_method),
            clock=clock,
            refresh_every=landing.refresh_every,
            landings=landings,
            sessions=sessions,
        )
        landing_service = LandingService(
            board_tasks,
            run_projects,
            lands,
            run_repository,
            landings,
            clock=clock,
            # The stage engine stops the task's agents by `stop_wait` after the move (`RunService._stop_on_leaving`).
            stop_wait=landing.stop_wait + landing.stop_grace,
            poll=landing.poll,
            pull_landing=PullLanding(
                pull_requests,
                run_repository,
                lands,
                check_every=landing.check_every,
                head_every=landing.head_every,
                head_tries=landing.head_tries,
                checks_grace=landing.checks_grace,
                clearance=clearance,
            ),
            acting=landing.acting,
            clearance=clearance,
            held_every=landing.check_every,
        )
        retarget = RetargetService(
            SourceControlRetargeting(source_control),
            run_repository,
            landings,
            run_projects,
        )
        landed.append((landing_service, pull_requests, retarget))
        _follow_landing(board, order, engine, landing_service, pull_requests)
    closing = closing or ClosingBinding()
    member = closing.member

    async def has_role(person: str) -> bool:
        assert member is not None
        return await asyncio.to_thread(member, organisation, workspace, person)

    async def add_archive(task_id: int, name: str, data: bytes) -> str:
        """The name of the file: of the one that is there already, when a take-over that did not end added it."""
        digest = hashlib.sha256(data).hexdigest()
        for file in await board.files(task_id):
            if file.sha256 == digest and file.size == len(data):
                return file.name
        [added] = await board.add_files(
            task_id,
            [
                FileUpload(
                    name,
                    "application/x-git-bundle"
                    if name.endswith(".bundle")
                    else "application/gzip",
                    data,
                )
            ],
        )
        return added.name

    closes = Closing(
        engine,
        board_tasks,
        run_repository,
        landings if landing is not None else None,
        closing.sandboxes,
        has_role if member is not None else None,
        board.hand_over,
        add_archive,
        MAX_FILE_SIZE,
        clock=clock,
        soon=closing.soon,
        look_again=closing.look_again,
    )
    _follow_closing(board, landing_service, closes)
    agent_ops = AgentTaskOps(
        board,
        RefusingLandings(),
        RunsLandingStatus(
            run_repository, landings, pull_repository if landing else None
        ),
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
        landing_service,
        pull_requests,
        landings,
        agent_ops,
        branches,
        closes,
    )


def _follow_closing(
    board: TaskBoard, landing: LandingService | None, closing: Closing
) -> None:
    """What settles a task: its move (into the column that lands, with nothing ever built), its landing or discard, its
    archive, its delete. The first check of each reads what it became."""
    board.on_move(lambda task, before: closing.task_settled(task.id))
    board.on_archive(lambda task: closing.task_settled(task.id))
    board.on_delete(lambda task: closing.task_settled(task.id))
    if landing is not None:
        landing.on_settled(closing.task_settled)


def _follow(board: TaskBoard, order: TaskOrder, engine: RunService) -> None:
    """The stage engine hears the board and the links."""

    def moved(task: Task, before: Task) -> None:
        engine.task_moved(
            task.id, task.stage, before.stage, before.stage_since, task.stage_since
        )

    def workflow_changed(task: Task, before: Task) -> None:
        engine.workflow_changed(task.id, moved=task.stage != before.stage)

    def lifted(task: Task, kind: AfterKind, link: TaskLink) -> None:
        if kind is AfterKind.STARTS:
            engine.links_lifted(task.id)

    board.on_create(lambda task: engine.task_created(task.id))
    board.on_move(moved)
    board.on_workflow(workflow_changed)

    def linked(task: Task, agent: AgentLink) -> None:
        stay = task.stays.get(agent)
        engine.agent_linked(
            task.id, agent.session_id, by_hand=stay is None or stay.by_hand
        )

    board.on_link(linked)
    board.on_unlink(
        lambda task, agent: engine.agent_unlinked(task.id, agent.session_id)
    )
    board.on_delete(lambda task: engine.task_deleted(task.id))
    board.on_archive(lambda task: engine.task_archived(task.id))
    board.on_halt(lambda task: engine.task_halted(task.id))
    board.on_stage_ops_leaving(engine.mark_real)
    board.on_change(engine.board_changed)
    order.on_change(engine.board_changed)
    order.on_lift(lifted)


def _follow_branches(
    board: TaskBoard, projects: ProjectCatalog, branches: LandingBranches
) -> None:
    """The protection of the landing branches hears the projects and each branch a task chooses or is built
    from."""

    def chosen(task: Task) -> None:
        if (branch := branch_chosen(task)) is not None:
            branches.lands_on(task.project_id, branch)

    projects.on_change(branches.projects_changed)
    board.on_create(chosen)
    board.on_target(chosen)
    board.on_base(chosen)
    board.on_landing_choice(chosen)
    board.on_unarchive(chosen)


def _follow_landing(
    board: TaskBoard,
    order: TaskOrder,
    engine: RunService,
    landing: LandingService,
    pulls: PullRequestService,
) -> None:
    """The landing hears the board and the links; the stage engine and the links hear the landing. Each listener is
    called in the move's own call: what it starts in the background carries that call's `CallContext`, so the pull
    request opens, and the task lands, for the person who moved it."""

    def moved(task: Task, before: Task) -> None:
        pulls.task_moved(task.id, task.stage, before.stage)
        landing.task_moved(task.id, task.stage, before.stage)

    def deleted(task: Task) -> None:
        pulls.task_deleted(task.id)
        landing.task_deleted(task.id)

    def chosen(task: Task) -> None:
        landing.landing_chosen(task.id, task.lands)
        engine.landing_chosen(task.id, task.lands)

    def lifted(task: Task, kind: AfterKind, link: TaskLink) -> None:
        if kind is AfterKind.LANDS:
            # When the link was made: a link made after the move into the column that lands lends no one's rights.
            landing.links_lifted(task.id, linked_at=link.created_at)

    board.read_landing_heads(landing.head_now)
    board.on_move(moved)
    board.on_delete(deleted)
    board.on_landing_choice(chosen)
    order.on_lift(lifted)
    landing.on_start(engine.landing_started)
    landing.on_failure(engine.landing_failed)
    landing.on_landed(order.task_landed)
