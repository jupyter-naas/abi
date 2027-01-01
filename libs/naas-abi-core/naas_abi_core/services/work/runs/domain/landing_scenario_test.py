"""Landing end to end, on the board and the `source_control` adapters (`SourceControlForges`, `SourceControlLands`,
`SourceControlRetargeting`) over in-memory forges: the default forge and a forge named `github`. No git runs here: the
agent pushes its task's branch, QA opens a pull request, Done merges it; a conflict goes back to the builder; a change
of branch moves the open pull request; with pull requests off Done opens one and merges it at once; a value of a
secret stops all of it."""

import dataclasses
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_event_repository import (
    InMemoryTaskEventRepository,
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
from naas_abi_core.services.work.runs.domain.landing import (
    NOTHING_LANDED,
    LandingService,
)
from naas_abi_core.services.work.runs.domain.models import (
    NO_REPOSITORY,
    ForgeInfo,
    LandingStatus,
    ProjectInfo,
    PullRequestRecord,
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
        events=InMemoryTaskEventRepository(),  # a move keeps the head that it approved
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

    board.read_landing_heads(service.head_now)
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


async def test_a_conflict_the_forge_names_the_paths_of_gives_them_to_the_builder(
    repository,
):
    w = await world(repository)
    task = await built_task(w)
    await move(w, task.id, "qa")
    w.forge.conflict(repository, branch(task.id), paths=("app.py", "lib/util.py"))

    await move(w, task.id, "done")

    assert (await w.board.task(task.id)).stage == "in_progress"
    assert any(
        "conflicts with main on the forge, so nothing landed. The forge says: merge conflict: changed on both "
        "sides: app.py, lib/util.py." in note
        for note in await notes(w, task.id)
    )


async def test_with_pull_requests_off_a_conflict_the_forge_names_the_paths_of_gives_them_to_the_builder(
    repository,
):
    w = await world(repository, pull_requests=False)
    task = await built_task(w, stage="qa")
    w.forge.conflict(repository, branch(task.id), paths=("app.py",))

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert landing.status is LandingStatus.CONFLICT
    assert any(
        "The forge says: merge conflict: changed on both sides: app.py." in note
        for note in await notes(w, task.id)
    )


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


async def test_a_value_pushed_after_qa_stops_done_and_the_note_says_it_is_on_the_forge_in_the_open_pull_request(
    repository,
):
    w = await world(repository)
    task = await built_task(w, files={"login.py": "fixed = True\n"})
    await move(w, task.id, "qa")
    start = w.forge.head(repository, "main")
    # The agent pushes a value before Done: it is on the forge, in its branch and in the open pull request.
    w.forge.push(
        repository, branch(task.id), {"config.py": f"KEY = '{STRIPE_VALUE}'\n"}
    )

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert landing.status is LandingStatus.CONFLICT
    assert w.forge.head(repository, "main") == start
    assert w.forge.proposal(repository, 1).state == "open"
    [note] = [text for text in await notes(w, task.id) if "STRIPE_KEY" in text]
    assert (
        f"The value is on the forge already, in branch {branch(task.id)} and in pull request #1"
        in note
        and "Rotate STRIPE_KEY first" in note
        and "push the branch (`git push --force-with-lease`)" in note
    )
    assert "pull request #1" in (landing.error or "")
    assert all(
        STRIPE_VALUE not in text for text in (note, landing.error or "", repr(landing))
    )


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


async def test_a_project_without_a_repository_finishes_with_nothing_to_land():
    w = await world(None, pull_requests=False)
    task = await w.board.create(1, "Fix login", stage="qa")
    await w.runs.save(dataclasses.replace(build(task.id), base=None, cloned=False))

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.nothing) == (LandingStatus.LANDED, NO_REPOSITORY)
    # Its work is on no branch: a later move into Done asks for the right to land it, should it have work to land.
    assert not (await w.board.task(task.id)).landed
    assert NOTHING_LANDED in await notes(w, task.id)
    # Its sandbox and files hold the only copy of the work: a person archives it.
    assert await w.board.archive_stale(T0 + timedelta(days=365)) == []
    assert (await w.board.archive(task.id)).archived


async def test_a_task_that_finished_with_nothing_to_land_lands_once_it_is_built_on_a_repository(
    repository,
):
    w = await world(None, pull_requests=False)
    task = await w.board.create(1, "Fix login", stage="qa")
    first = dataclasses.replace(build(task.id), base=None, cloned=False)
    await w.runs.save(first)
    await move(w, task.id, "done")
    assert (await w.landings.get(task.id)).nothing == NO_REPOSITORY

    # Back in Done with no new build, it stays as it finished, with one note.
    await move(w, task.id, "in_progress")
    await move(w, task.id, "done")
    assert (await w.landings.get(task.id)).nothing == NO_REPOSITORY
    assert (await notes(w, task.id)).count(NOTHING_LANDED) == 1

    # The project names a repository, and a new build pushes its branch there.
    w.forge.repository(repository, [])
    w.projects.info = dataclasses.replace(w.projects.info, forge=ForgeInfo(repository))
    await move(w, task.id, "in_progress")
    await w.runs.save(
        dataclasses.replace(
            build(task.id), id="again", cloned=True, started_at=T0 + timedelta(hours=1)
        )
    )
    w.forge.push(repository, branch(task.id), {"login.py": "fixed = True\n"})
    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.nothing) == (LandingStatus.LANDED, None)
    assert w.forge.file(repository, "main", "login.py") == "fixed = True\n"
    assert (await w.board.task(task.id)).landed


async def test_a_repository_that_the_project_no_longer_names_fails_the_landing_of_a_build_that_cloned_it():
    w = await world(None, pull_requests=False)
    task = await built_task(w, stage="qa")

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.nothing) == (LandingStatus.FAILED, None)
    assert "no repository" in (landing.error or "")
    assert not (await w.board.task(task.id)).landed


async def test_a_task_in_review_whose_project_no_longer_names_a_repository_does_not_finish(
    repository,
):
    """Also when its build is not known to have cloned one: a review started, though its pull request did not open."""
    w = await world(repository)
    task = await built_task(w)
    await move(w, task.id, "qa")
    current = await w.runs.get(f"b{task.id}")
    await w.runs.save(dataclasses.replace(current, base=None, cloned=False))
    record = await w.pulls.get(task.id)
    assert record.reviewed
    await w.pulls.save(dataclasses.replace(record, number=None, state=None))
    w.projects.info = dataclasses.replace(w.projects.info, forge=None)

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.nothing) == (LandingStatus.FAILED, None)
    assert "names no repository now, so nothing merged" in (landing.error or "")


async def test_a_branch_whose_file_list_the_forge_cut_gets_no_pull_request_and_does_not_land(
    repository,
):
    w = await world(repository)
    w.forge.cut(repository, 2)
    task = await built_task(
        w,
        files={
            "a.py": "a = 1\n",
            "b.py": "b = 1\n",
            "z.py": f"KEY = '{STRIPE_VALUE}'\n",
        },
    )
    start = w.forge.head(repository, "main")

    await move(w, task.id, "qa")

    assert w.forge.proposals(repository) == []
    record = await w.pulls.get(task.id)
    assert record.number is None and record.failed
    assert "listed only part of the files" in (record.reason or "")

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert landing.status is not LandingStatus.LANDED
    assert w.forge.proposals(repository) == []
    assert w.forge.head(repository, "main") == start


async def finished_then_named(w, repository, pull_requests: bool = False):
    """A task that finished with nothing to land, in a project that names a repository since."""
    task = await w.board.create(1, "Fix login", stage="qa")
    await w.runs.save(dataclasses.replace(build(task.id), base=None, cloned=False))
    await move(w, task.id, "done")
    assert (await w.landings.get(task.id)).nothing == NO_REPOSITORY
    w.forge.repository(repository, [])
    w.projects.info = dataclasses.replace(
        w.projects.info, forge=ForgeInfo(repository), pull_requests=pull_requests
    )
    return task


@pytest.mark.parametrize("pull_requests", [False, True])
async def test_a_repository_named_later_does_not_have_the_work_of_a_build_with_no_clone(
    repository, pull_requests
):
    w = await world(None, pull_requests=False)
    task = await finished_then_named(w, repository, pull_requests)

    await move(w, task.id, "in_progress")
    assert await w.landings.get(task.id) is None
    if pull_requests:
        await move(w, task.id, "qa")
        reason = (await w.pulls.get(task.id)).reason
        assert "no clone of the repository" in reason and "push it" not in reason
    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.nothing) == (LandingStatus.FAILED, None)
    assert "no clone of the repository" in landing.error
    assert "Move the task to In progress: a new build starts there" in landing.error
    # No landing agent can push it.
    assert not landing.git_refused
    await w.service.land(task.id)  # refused no more as landed: a Retry says the same
    await w.service.settled()
    assert (await w.landings.get(task.id)).status is LandingStatus.FAILED


async def test_work_built_on_a_repository_named_later_is_kept_with_landing_off(
    repository,
):
    w = await world(None, pull_requests=False)
    task = await finished_then_named(w, repository)
    await move(w, task.id, "in_progress")
    await w.runs.save(
        dataclasses.replace(
            build(task.id), id="again", cloned=True, started_at=T0 + timedelta(hours=1)
        )
    )
    w.forge.push(repository, branch(task.id), {"login.py": "fixed = True\n"})
    await w.board.choose_landing(task.id, False)

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.nothing) == (LandingStatus.NOT_LANDED, None)
    await w.service.discard(task.id)
    await w.service.settled()
    assert (await w.landings.get(task.id)).status is LandingStatus.DISCARDED
    assert w.forge.head(repository, branch(task.id)) is None


async def test_with_pull_requests_off_a_cut_file_list_lands_nothing(repository):
    w = await world(repository, pull_requests=False)
    w.forge.cut(repository, 1)
    task = await built_task(w, stage="qa", files={"a.py": "a\n", "b.py": "b\n"})
    start = w.forge.head(repository, "main")

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert landing.status is LandingStatus.FAILED
    assert "listed only part of the files" in (landing.error or "")
    assert (w.forge.proposals(repository), w.forge.head(repository, "main")) == (
        [],
        start,
    )


async def test_a_binary_file_with_a_value_of_a_secret_is_read_whole_and_stops_the_pull_request(
    repository,
):
    w = await world(repository)
    w.forge.binary(repository, "key.bin")
    task = await built_task(w, files={"key.bin": f"\x00{STRIPE_VALUE}\x00"})

    await move(w, task.id, "qa")

    assert w.forge.proposals(repository) == []
    assert any("STRIPE_KEY in `key.bin`" in note for note in await notes(w, task.id))


async def test_a_pull_request_the_forge_does_not_call_mergeable_is_not_a_conflict(
    repository,
):
    w = await world(repository)
    task = await built_task(w)
    await move(w, task.id, "qa")
    # GitLab while a pipeline runs, Forgejo while it checks: not mergeable, and no conflict.
    w.forge.undecided(repository, branch(task.id))

    await w.pull_requests.refresh()
    await w.pull_requests.refresh()

    assert (await w.board.task(task.id)).stage == "qa"
    assert (await w.pulls.get(task.id)).mergeable is None
    assert not any("conflicts" in note for note in await notes(w, task.id))

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.pull_number) == (LandingStatus.LANDED, 1)


async def test_a_task_branch_the_forge_keeps_after_the_merge_is_a_note_and_the_task_landed(
    repository,
):
    w = await world(repository)
    task = await built_task(w)
    await move(w, task.id, "qa")
    w.forge.keep(repository, branch(task.id), "The branch is protected.")

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert landing.status is LandingStatus.LANDED
    assert "stays on the forge" in (landing.branch_note or "")
    assert "The branch is protected." in (landing.branch_note or "")
    assert (await w.board.task(task.id)).landed


async def test_with_pull_requests_off_a_task_branch_the_forge_keeps_is_a_note(
    repository,
):
    w = await world(repository, pull_requests=False)
    task = await built_task(w, stage="qa")
    w.forge.keep(repository, branch(task.id), "The branch is protected.")

    await move(w, task.id, "done")
    landing = await w.landings.get(task.id)
    assert landing.status is LandingStatus.LANDED
    assert "stays on the forge" in (landing.branch_note or "")


async def test_a_new_branch_task_keeps_one_open_pull_request_over_each_push(
    repository,
):
    w = await world(repository)
    task = await w.board.create(
        1,
        "Fix login",
        stage="security",
        target="feat/login",
        new_branch=True,
        new_from="main",
    )
    await w.runs.save(build(task.id, base="feat/login"))
    w.forge.push(repository, branch(task.id), {"login.py": "one = 1\n"})

    await move(w, task.id, "qa")
    [opened] = w.forge.proposals(repository)
    assert (opened.source_branch, opened.target_branch) == ("feat/login", "main")

    # Sent back: the builder adds work and pushes it again.
    await move(w, task.id, "in_progress")
    head = w.forge.push(repository, branch(task.id), {"more.py": "two = 2\n"})
    await move(w, task.id, "qa")

    assert w.forge.proposal(repository, opened.number).state == "open"
    assert [
        p.number
        for p in w.forge.proposals(repository, "open")
        if p.source_branch == "feat/login"
    ] == [opened.number]
    assert w.forge.file(repository, "feat/login", "more.py") == "two = 2\n"
    record = await w.pulls.get(task.id)
    assert record.number == opened.number and not record.failed

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert landing.status is LandingStatus.LANDED
    assert w.forge.proposal(repository, opened.number).state == "open"
    assert w.forge.file(repository, "feat/login", "more.py") == "two = 2\n"
    assert head  # the work it pushed is on its new branch


async def test_a_record_from_before_repositories_does_not_stop_the_landing(repository):
    w = await world(repository)
    task = await built_task(w)
    # A record of an older shape kept its number but names no repository.
    await w.pulls.save(
        PullRequestRecord(
            task.id,
            1,
            number=7,
            url="https://git.example.com/acme/web/pulls/7",
            state=PullState.OPEN,
            head=branch(task.id),
            base="main",
        )
    )

    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert landing.status is LandingStatus.LANDED
    [proposal] = w.forge.proposals(repository)
    assert proposal.state == "merged"


async def test_on_a_forge_that_lists_each_commit_s_files_a_file_added_then_removed_or_renamed_lands(
    repository,
):
    w = await world(repository)
    w.forge.per_commit(
        repository
    )  # as Forgejo's compare: no patch, one entry per commit
    task = await built_task(w, files={"draft.txt": "draft\n", "old.txt": "moved\n"})
    w.forge.remove(repository, branch(task.id), "draft.txt")
    w.forge.rename(repository, branch(task.id), "old.txt", "new.txt")

    await move(w, task.id, "qa")
    assert (await w.pulls.get(task.id)).number == 1
    await move(w, task.id, "done")

    landing = await w.landings.get(task.id)
    assert (landing.status, landing.pull_number) == (LandingStatus.LANDED, 1)
    assert w.forge.file(repository, "main", "new.txt") == "moved\n"
    assert w.forge.file(repository, "main", "draft.txt") is None


async def test_on_a_forge_that_lists_each_commit_s_files_a_secret_at_the_head_is_still_found(
    repository,
):
    w = await world(repository)
    w.forge.per_commit(repository)
    task = await built_task(w, files={"draft.txt": "draft\n"})
    w.forge.remove(repository, branch(task.id), "draft.txt")
    w.forge.push(
        repository, branch(task.id), {"config.py": f"KEY = '{STRIPE_VALUE}'\n"}
    )

    await move(w, task.id, "qa")

    assert w.forge.proposals(repository) == []
    assert any("STRIPE_KEY in `config.py`" in note for note in await notes(w, task.id))


async def test_a_file_the_forge_gives_with_no_content_gets_no_pull_request(repository):
    w = await world(repository)
    w.forge.per_commit(repository)  # no patch: each file is read at the head
    task = await built_task(w, files={"big.bin": f"{STRIPE_VALUE}\n"})
    w.forge.blank(repository, "big.bin")

    await move(w, task.id, "qa")

    assert w.forge.proposals(repository) == []
    record = await w.pulls.get(task.id)
    assert record.number is None and record.failed
    assert "`big.bin` with no content" in (record.reason or "")
    assert STRIPE_VALUE not in repr(record)
