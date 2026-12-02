"""Landing end to end, on the board, the real `Lander` and the in-memory git and forge: a pull request opened at QA,
merged at Done, a conflict the landing agent clears, a change of branch, and a base brought up to date before a git
landing. The git and forge adapters of `source_control` must keep these working."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_note_repository import (
    InMemoryTaskNoteRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_workflow_source import (
    InMemoryWorkflowSource,
)
from naas_abi_core.services.work.board.adapters.secondary.landing_archive_rules import (
    LandingArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_retargets import (
    RunsRetargets,
)
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import Retarget
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_base_updates import (
    InMemoryBaseUpdates,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_forge_tokens import (
    InMemoryForgeTokens,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_forges import (
    InMemoryForges,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing import (
    InMemoryLanding,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_pull_request_repository import (
    InMemoryPullRequestRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_retarget_git import (
    InMemoryRetargetGit,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_workflows import (
    InMemoryRunWorkflows,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.adapters.secondary.sources import BoardTasks
from naas_abi_core.services.work.runs.domain.lander import Lander
from naas_abi_core.services.work.runs.domain.landing import LandingService
from naas_abi_core.services.work.runs.domain.models import (
    BaseState,
    BaseUpdate,
    Checkout,
    ForgeInfo,
    LandingStatus,
    ProjectInfo,
    PullState,
    Role,
    Run,
    RunStatus,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.runs.domain.pull_landing import PullLanding
from naas_abi_core.services.work.runs.domain.pull_requests import PullRequestService
from naas_abi_core.services.work.runs.domain.retarget import RetargetService
from naas_abi_core.services.work.runs.domain.retargeter import Retargeter
from naas_abi_core.services.work.runs.domain.service import RunService

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
GITHUB = ForgeInfo("github", "github.com", "acme", "web")
ON_GITHUB = ProjectInfo(1, "web", "acme", (), workspace_id="acme", forge=GITHUB)
NO_FORGE = ProjectInfo(1, "web", "acme", (), workspace_id="acme")
COMMIT = "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d"


class Projects:
    def __init__(self, project: ProjectInfo) -> None:
        self.info = project

    async def ids(self):
        return [1]

    async def exists(self, project_id):
        return project_id == 1

    async def is_git(self, project_id):
        return True

    async def project(self, project_id):
        if project_id != 1:
            raise LookupError(project_id)
        return self.info


class GitOnTheForge(InMemoryLanding):
    """The project's git whose pushes reach the forge's world: what the forge shows is what was pushed."""

    def __init__(self, forges: InMemoryForges, **options) -> None:
        super().__init__(**options)
        self.forges = forges

    async def push_branch(self, project, remote, branch, head, lease):
        await super().push_branch(project, remote, branch, head, lease)
        self.forges.push(head, COMMIT)
        return COMMIT


def build(task_id: int, base: str = "main") -> Run:
    return Run(
        f"b{task_id}",
        task_id,
        1,
        Role.BUILDS,
        AgentPreset("claude"),
        RunStatus.STOPPED,
        T0,
        "in_progress",
        "build",
        branch=f"work/{task_id}-fix-login",
        base=base,
        session_id=f"s{task_id}",
    )


async def world(project: ProjectInfo = ON_GITHUB, **git_options):
    forges, runs = InMemoryForges(), InMemoryRunRepository()
    landings, pulls = InMemoryLandingRepository(), InMemoryPullRequestRepository()
    git = GitOnTheForge(forges, **git_options)
    updates = InMemoryBaseUpdates(git.calls)
    lander = Lander(git, updates=updates)
    projects = Projects(project)
    landing: list[
        LandingService
    ] = []  # the landing service reads the board: it is built after it
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        projects,
        LandingArchiveRules(lambda: landing[0]),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=lambda: T0,
    )
    tasks = BoardTasks(board, InMemoryRunWorkflows())
    tokens = InMemoryForgeTokens({(1, "GH_TOKEN"): "fake-forge-token"})
    pull_requests = PullRequestService(
        tasks, projects, lander, runs, pulls, forges, tokens, clock=lambda: T0
    )
    pull_landing = PullLanding(
        pull_requests, runs, lander, check_every=0.01, head_every=0.001,
        head_tries=3, checks_grace=0.003,
    )  # fmt: skip
    service = LandingService(
        tasks, projects, lander, runs, landings, clock=lambda: T0, stop_wait=1.0,
        poll=0.001, pull_landing=pull_landing,
    )  # fmt: skip
    landing.append(service)

    def moved(task, before) -> None:
        pull_requests.task_moved(task.id, task.stage, before.stage)
        service.task_moved(task.id, task.stage, before.stage)

    board.on_move(moved)
    return SimpleNamespace(
        board=board, git=git, updates=updates, forges=forges, runs=runs, landings=landings, pulls=pulls,
        pull_requests=pull_requests, service=service, tokens=tokens, projects=projects,
    )  # fmt: skip


async def built_task(w, stage: str = "security"):
    task = await w.board.create(1, "Fix login", stage=stage)
    await w.runs.save(build(task.id))
    return task


async def move(w, task_id: int, stage: str) -> None:
    await w.board.move(task_id, stage)
    await w.pull_requests.settled()
    await w.service.settled()


async def test_qa_opens_the_pull_request_and_done_merges_it():
    w = await world()
    task = await built_task(w)

    await move(w, task.id, "qa")

    record = await w.pulls.get(task.id)
    assert (record.number, record.state, record.pushed) == (1, PullState.OPEN, COMMIT)
    assert w.forges.pull(1).head == f"work/{task.id}-fix-login"
    assert f"Task #{task.id}" in w.forges.pull(1).body

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.pull_number) == (LandingStatus.LANDED, 1)
    assert w.forges.pinned(1) == COMMIT
    assert (
        "clean_up_merged",
        Checkout(1),
        Checkout(1, task.id),
        f"work/{task.id}-fix-login",
    ) in w.git.calls
    assert (await w.board.task(task.id)).landed
    assert ("fake-forge-token" in w.forges.tokens, w.tokens.uses[0][:2]) == (
        True,
        (1, "GH_TOKEN"),
    )


async def test_a_conflict_on_the_forge_is_refused_for_the_landing_agent_then_lands_once_cleared():
    w = await world()
    task = await built_task(w)
    await move(w, task.id, "qa")
    w.forges.set_conflicting(1)

    await move(w, task.id, "done")

    refused = await w.landings.get(task.id)
    assert (refused.status, refused.git_refused) == (LandingStatus.FAILED, True)
    assert "conflicts with main" in refused.error and "`task.land`" in refused.error
    assert w.forges.pull(1).state is PullState.OPEN
    assert (await w.board.task(task.id)).landing_refusals == 1

    w.forges.pull(1).mergeable = True  # the landing agent rebased the branch
    await w.service.land(task.id)
    await w.service.settled()

    assert (await w.landings.get(task.id)).status is LandingStatus.LANDED
    assert w.forges.pull(1).state is PullState.MERGED


async def test_a_change_of_branch_is_checked_in_the_project_s_checkout_and_followed_by_the_task_s_work():
    w = await world()
    task = await built_task(w)
    git = InMemoryRetargetGit(
        {"main": None, "release": None, f"work/{task.id}-fix-login": "main"}
    )
    retarget = RetargetService(Retargeter(git), w.runs, w.landings)
    sessions = RunService(
        None,  # type: ignore[arg-type]  # following a change reads no task
        w.projects,
        InMemoryRuns(),
        w.runs,
        landings=w.landings,
    )
    retargets = RunsRetargets(lambda: retarget, lambda: sessions, lambda: w.service)
    change = Retarget(task.id, 1, "main", "release")

    done = await retargets.check(change)
    await retargets.record(change, done)
    await retargets.follow(change, done)

    assert done.base == "release"
    assert git.branches[f"work/{task.id}-fix-login"] == "release"
    assert (await w.runs.get(f"b{task.id}")).base == "release"


async def test_a_git_landing_brings_its_base_up_to_date_before_it_rebases():
    w = await world(NO_FORGE)
    task = await built_task(w)

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.commit) == (LandingStatus.LANDED, "c0ffee")
    steps = [call[0] for call in w.git.calls]
    assert steps.index("bring_up_to_date") < steps.index("rebase")
    assert w.git.calls[steps.index("bring_up_to_date")] == (
        "bring_up_to_date",
        Checkout(1),
        "main",
    )
    assert w.forges.calls == []


async def test_a_base_that_could_not_be_brought_up_to_date_still_lands():
    w = await world(NO_FORGE)
    w.updates.outcome = BaseUpdate(
        BaseState.COULD_NOT, "origin/main", "be4e00", "the fetch failed."
    )
    task = await built_task(w)

    await move(w, task.id, "done")

    assert (await w.landings.get(task.id)).status is LandingStatus.LANDED
