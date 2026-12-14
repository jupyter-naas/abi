"""Landing end to end, on the board and the `source_control` adapters (`SourceControlForges`, `SourceControlLands`,
`SourceControlRetargeting`) over in-memory forges: the default forge and a forge named `github`. No git runs here: the
agent pushes its task's branch, QA opens a pull request, Done merges it; a conflict goes back to the builder; a change
of branch moves the open pull request; with pull requests off Done opens one and merges it at once; a value of a
secret stops all of it."""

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
from naas_abi_core.services.work.board.domain.models import InvalidTask, Retarget
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_pull_request_repository import (
    InMemoryPullRequestRepository,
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
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_secret_scan import (
    InMemorySecretScan,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_landing import (
    SourceControlForges,
    SourceControlLands,
    SourceControlRetargeting,
)
from naas_abi_core.services.work.runs.adapters.secondary.sources import BoardTasks
from naas_abi_core.services.work.runs.domain.landing import LandingService
from naas_abi_core.services.work.runs.domain.models import (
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
from naas_abi_core.services.work.runs.domain.service import RunService

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
STRIPE_VALUE = "fake-stripe-value-for-the-landing-scenario"


@pytest.fixture(params=("acme/web", "github:acme/web"), ids=("default", "named"))
def repository(request):
    return request.param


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
        branch=branch(task_id),
        base=base,
        session_id=f"s{task_id}",
    )


def branch(task_id: int) -> str:
    return f"work/{task_id}-fix-login"


async def world(repository: str | None, pull_requests: bool = True):
    forge = SourceControlWorld()
    if repository is not None:
        forge.repository(repository, ["release"])
    project = ProjectInfo(
        1,
        "web",
        "acme",
        (),
        workspace_id="acme",
        forge=ForgeInfo(repository) if repository else None,
        pull_requests=pull_requests,
    )
    scan = InMemorySecretScan({1: {"STRIPE_KEY": STRIPE_VALUE}})
    lands = SourceControlLands(forge.source_control, scan)
    forges = SourceControlForges(forge.source_control)
    runs = InMemoryRunRepository()
    landings, pulls = InMemoryLandingRepository(), InMemoryPullRequestRepository()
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
    pull_requests_service = PullRequestService(
        tasks, projects, lands, runs, pulls, forges, clock=lambda: T0
    )
    pull_landing = PullLanding(
        pull_requests_service, runs, lands, check_every=0.01, head_every=0.001,
        head_tries=3, checks_grace=0.003,
    )  # fmt: skip
    service = LandingService(
        tasks, projects, lands, runs, landings, clock=lambda: T0, stop_wait=1.0,
        poll=0.001, pull_landing=pull_landing,
    )  # fmt: skip
    landing.append(service)

    def moved(task, before) -> None:
        pull_requests_service.task_moved(task.id, task.stage, before.stage)
        service.task_moved(task.id, task.stage, before.stage)

    board.on_move(moved)
    return SimpleNamespace(
        board=board, forge=forge, repository=repository, runs=runs, landings=landings, pulls=pulls,
        pull_requests=pull_requests_service, service=service, projects=projects, scan=scan,
    )  # fmt: skip


async def built_task(w, stage: str = "security", files=None):
    """A task whose agent built its branch and pushed it to the forge."""
    task = await w.board.create(1, "Fix login", stage=stage)
    await w.runs.save(build(task.id))
    if w.repository is not None:
        w.head = w.forge.push(w.repository, branch(task.id), files)
    return task


async def move(w, task_id: int, stage: str) -> None:
    await w.board.move(task_id, stage)
    await w.pull_requests.settled()
    await w.service.settled()


async def notes(w, task_id: int) -> list[str]:
    return [note.body for note in await w.board.notes(task_id)]


async def test_qa_opens_the_pull_request_and_done_merges_it(repository):
    w = await world(repository)
    task = await built_task(w, files={"login.py": "fixed = True\n"})
    start = w.forge.head(repository, "main")

    await move(w, task.id, "qa")

    record = await w.pulls.get(task.id)
    assert (record.number, record.state, record.pushed) == (1, PullState.OPEN, w.head)
    assert record.forge == ForgeInfo(repository)
    [proposal] = w.forge.proposals(repository)
    assert (proposal.source_branch, proposal.target_branch) == (branch(task.id), "main")
    assert f"Task #{task.id}" in proposal.body

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.pull_number) == (LandingStatus.LANDED, 1)
    assert w.forge.pinned(repository, 1) == w.head
    assert w.forge.proposal(repository, 1).state == "merged"
    assert w.forge.file(repository, "main", "login.py") == "fixed = True\n"
    assert w.forge.head(repository, "main") != start
    assert branch(task.id) not in w.forge.branches(repository)
    assert (await w.board.task(task.id)).landed


async def test_a_conflict_on_the_forge_sends_the_task_back_to_its_builder_and_its_new_push_lands(
    repository,
):
    w = await world(repository)
    task = await built_task(w)
    await move(w, task.id, "qa")
    w.forge.conflict(repository, branch(task.id))

    await move(w, task.id, "done")

    stopped = await w.landings.get(task.id)
    assert (stopped.status, stopped.git_refused) == (LandingStatus.CONFLICT, False)
    assert (await w.board.task(task.id)).stage == "in_progress"
    assert (await w.board.task(task.id)).landing_refusals == 0
    assert any(
        "conflicts with main on the forge" in note and "git rebase origin/main" in note
        for note in await notes(w, task.id)
    )
    assert w.forge.proposal(repository, 1).state == "open"

    # The builder rebases its branch onto the forge's main and pushes it again.
    w.forge.conflict(repository, branch(task.id), on=False)
    head = w.forge.push(repository, branch(task.id))
    await move(w, task.id, "qa")
    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.pull_number) == (LandingStatus.LANDED, 1)
    assert w.forge.pinned(repository, 1) == head


async def test_a_change_of_branch_is_checked_on_the_forge_and_moves_the_open_pull_request(
    repository,
):
    w = await world(repository)
    task = await built_task(w)
    await move(w, task.id, "qa")
    retarget = RetargetService(
        SourceControlRetargeting(w.forge.source_control),
        w.runs,
        w.landings,
        w.projects,
    )
    sessions = RunService(
        None,  # type: ignore[arg-type]  # following a change reads no task
        w.projects,
        InMemoryRuns(),
        w.runs,
        landings=w.landings,
    )
    retargets = RunsRetargets(
        lambda: retarget, lambda: sessions, lambda: w.service, lambda: w.pull_requests
    )
    change = Retarget(task.id, 1, "main", "release")

    done = await retargets.check(change)
    await retargets.record(change, done)
    await retargets.follow(change, done)

    assert done.base == "release"
    assert (await w.runs.get(f"b{task.id}")).base == "release"
    assert w.forge.proposal(repository, 1).target_branch == "release"
    record = await w.pulls.get(task.id)
    assert (record.base, record.opened_base, record.moved_on_forge) == (
        "release",
        "release",
        False,
    )


async def test_a_branch_the_forge_lacks_is_refused_as_a_change_of_branch(repository):
    w = await world(repository)
    task = await built_task(w)
    retarget = RetargetService(
        SourceControlRetargeting(w.forge.source_control),
        w.runs,
        w.landings,
        w.projects,
    )
    retargets = RunsRetargets(lambda: retarget, lambda: None, lambda: w.service)  # type: ignore[arg-type,return-value]

    with pytest.raises(InvalidTask, match="has no branch nowhere"):
        await retargets.check(Retarget(task.id, 1, "main", "nowhere"))


async def test_with_pull_requests_off_done_opens_a_pull_request_and_merges_it_at_once(
    repository,
):
    w = await world(repository, pull_requests=False)
    task = await built_task(w, stage="qa")

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert landing.status is LandingStatus.LANDED
    assert landing.commit == w.forge.head(repository, "main")
    [proposal] = w.forge.proposals(repository)
    assert (proposal.state, proposal.title) == ("merged", "Fix login")
    assert w.forge.pinned(repository, proposal.number) == w.head
    assert branch(task.id) not in w.forge.branches(repository)
    assert (
        await w.pulls.get(task.id) is None
    )  # no pull request record: it merged at once


async def test_a_branch_with_a_value_of_a_secret_gets_no_pull_request_and_goes_back_naming_the_secret_and_the_file(
    repository,
):
    w = await world(repository)
    task = await built_task(
        w, files={"config.py": f"STRIPE = '{STRIPE_VALUE}'\n", "app.py": "ok = 1\n"}
    )

    await move(w, task.id, "qa")

    assert w.forge.proposals(repository) == []
    assert (await w.board.task(task.id)).stage == "in_progress"
    texts = await notes(w, task.id)
    assert any("STRIPE_KEY in `config.py`" in note for note in texts)
    record = await w.pulls.get(task.id)
    assert record.number is None
    assert all(STRIPE_VALUE not in text for text in (*texts, repr(record)))


async def test_with_pull_requests_off_a_branch_with_a_value_of_a_secret_does_not_land(
    repository,
):
    w = await world(repository, pull_requests=False)
    task = await built_task(w, stage="qa", files={"config.py": STRIPE_VALUE})
    start = w.forge.head(repository, "main")

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert landing.status is LandingStatus.CONFLICT
    assert "STRIPE_KEY in `config.py`" in (landing.error or "")
    assert w.forge.proposals(repository) == []
    assert w.forge.head(repository, "main") == start
    assert all(
        STRIPE_VALUE not in text for text in (*await notes(w, task.id), repr(landing))
    )


async def test_a_branch_the_agent_did_not_push_does_not_land_and_says_why(repository):
    w = await world(repository, pull_requests=False)
    task = await w.board.create(1, "Fix login", stage="qa")
    await w.runs.save(build(task.id))

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert landing.status is LandingStatus.FAILED
    assert "did not push its branch" in (landing.error or "")


async def test_a_project_without_a_repository_lands_nothing_and_says_so():
    w = await world(None, pull_requests=False)
    task = await built_task(w, stage="qa")

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert landing.status is LandingStatus.FAILED
    assert "no repository" in (landing.error or "")
