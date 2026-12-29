import dataclasses
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_retarget_git import (
    InMemoryRetargetGit,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.domain.models import (
    GitRefused,
    GitTimedOut,
    LandedWork,
    LandingStatus,
    RetargetRefused,
    RetargetResult,
    RetargetSpec,
    Role,
    Run,
    RunStatus,
    SandboxUnreachable,
    TaskLanding,
    WorkGone,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.runs.domain.retarget import (
    RetargetChange,
    RetargetService,
)
from naas_abi_core.services.work.runs.domain.retargeter import Retargeter

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
T1 = datetime(2026, 10, 15, 10, 0, tzinfo=UTC)
PROJECT = 2
RETARGETED = RetargetResult("release-2.3", made="4d5e6f")


def build(task_id: int, branch: str, started_at=T0) -> Run:
    return Run(
        f"b{task_id}",
        task_id,
        PROJECT,
        Role.BUILDS,
        AgentPreset("claude"),
        RunStatus.STOPPED,
        started_at,
        "in_progress",
        "build",
        branch=branch,
        base="main",
    )


class Retargeting:
    """The project's checkout as the service sees it: it records each spec, and answers or raises what it was told."""

    def __init__(self) -> None:
        self.retargets: list[RetargetSpec] = []
        self.error: Exception | None = None

    async def retarget(self, spec: RetargetSpec) -> RetargetResult:
        self.retargets.append(spec)
        if self.error is not None:
            raise self.error
        return RETARGETED


@pytest.fixture
def world():
    git, runs, landings = (
        Retargeting(),
        InMemoryRunRepository(),
        InMemoryLandingRepository(),
    )
    return SimpleNamespace(
        git=git,
        runs=runs,
        landings=landings,
        service=RetargetService(git, runs, landings),
    )


async def test_a_single_task_sends_its_own_branch_and_answers_where_it_lands(world):
    await world.runs.save(build(12, "work/12-fix-login"))

    result = await world.service.retarget(
        RetargetChange(12, PROJECT, "main", "origin/release-2.3")
    )

    assert result == RETARGETED
    assert world.git.retargets == [
        RetargetSpec(PROJECT, "main", "origin/release-2.3", ("work/12-fix-login",))
    ]


async def test_the_remote_branch_the_work_was_cut_from_goes_along(world):
    """The checkout reads where the work started against it."""
    await world.runs.save(build(12, "work/12-fix-login"))

    await world.service.retarget(
        RetargetChange(
            12, PROJECT, "main", "origin/release-2.3", old_remote="origin/main"
        )
    )

    assert world.git.retargets[0].old_remote == "origin/main"


async def test_a_family_with_a_family_branch_sends_that_branch_only(world):
    await world.runs.save(build(32, "work/32-a"))

    await world.service.retarget(
        RetargetChange(
            31,
            PROJECT,
            "main",
            "feat/x",
            family_branch="work/31-big-job",
            subtask_ids=(32,),
        )
    )

    assert world.git.retargets[0].branches == ("work/31-big-job",)
    assert world.git.retargets[0].landed == ()


async def test_a_family_from_before_family_branches_sends_each_unlanded_subtask_and_the_landed_commits(
    world,
):
    # 55 built and not landed, 56 landed on main, 57 never built, 58 discarded.
    await world.runs.save(build(55, "work/55-permissions"))
    await world.runs.save(build(56, "work/56-roles"))
    await world.landings.save(
        TaskLanding(
            56,
            PROJECT,
            LandingStatus.LANDED,
            "work/56-roles",
            T1,
            base="main",
            commit="c56",
        )
    )
    await world.runs.save(build(58, "work/58-docs"))
    await world.landings.save(
        TaskLanding(
            58, PROJECT, LandingStatus.DISCARDED, "work/58-docs", T1, base="main"
        )
    )

    await world.service.retarget(
        RetargetChange(
            44,
            PROJECT,
            "main",
            "feat/permission-system",
            create=True,
            subtask_ids=(55, 56, 57, 58),
        )
    )

    [spec] = world.git.retargets
    assert (spec.branches, spec.landed, spec.create) == (
        ("work/55-permissions",),
        (LandedWork(56, "c56"),),
        True,
    )


async def test_with_no_work_left_it_still_asks_the_checkout_for_the_branch(world):
    await world.service.retarget(
        RetargetChange(12, PROJECT, "main", "origin/release-2.3")
    )

    assert world.git.retargets[0].branches == ()


async def test_git_s_refusal_comes_back_with_its_reason(world):
    world.git.error = RetargetRefused(
        "release-2.3 doesn't hold 1a2b3c4d5e6f, where work/12-fix-login started from main."
    )

    with pytest.raises(RetargetRefused, match="doesn't hold 1a2b3c4d5e6f"):
        await world.service.retarget(RetargetChange(12, PROJECT, "main", "release-2.3"))


async def test_a_checkout_that_doesn_t_answer_says_so(world):
    world.git.error = SandboxUnreachable("no answer")

    with pytest.raises(
        RetargetRefused,
        match="^The project's checkout did not answer: try again once it does.$",
    ):
        await world.service.retarget(RetargetChange(12, PROJECT, "main", "release-2.3"))


async def test_undo_sends_the_branch_the_change_answered_and_the_commit_it_made(world):
    await world.runs.save(build(12, "work/12-fix-login"))
    done = dataclasses.replace(RETARGETED, base="feat/new", made="abc")

    await world.service.undo(
        RetargetChange(12, PROJECT, "main", "feat/new", create=True), done
    )

    assert world.git.retargets == [
        RetargetSpec(
            PROJECT, "main", "feat/new", ("work/12-fix-login",), undo=True, made="abc"
        )
    ]


async def test_undo_sends_the_remote_branch_the_work_was_cut_from_to_write_back(world):
    await world.runs.save(build(12, "work/12-fix-login"))
    done = dataclasses.replace(
        RETARGETED, remotes=(("work/12-fix-login", "origin/main"),)
    )

    await world.service.undo(
        RetargetChange(12, PROJECT, "main", "feat/x", old_remote="origin/main"), done
    )

    assert world.git.retargets[0].remotes == (("work/12-fix-login", "origin/main"),)


async def test_an_undo_that_fails_is_logged_not_raised(world, caplog):
    caplog.set_level(logging.ERROR)
    world.git.error = RetargetRefused("git config failed")

    await world.service.undo(
        RetargetChange(12, PROJECT, "main", "feat/new"), RETARGETED
    )

    assert "could not undo moving #12 onto release-2.3" in caplog.text


class FailingGit(InMemoryRetargetGit):
    """The project's checkout where one git step refuses or fails, as the `RetargetGit` port says it may."""

    def __init__(self, step: str, error: Exception) -> None:
        super().__init__(
            {"main": None, "release": None, "work/12-fix-login": "main"},
            remote_branches=("origin/next",),
        )
        self.step, self.error = step, error

    async def merge_base(self, repo, branch, other):
        if self.step == "merge_base":
            raise self.error
        return await super().merge_base(repo, branch, other)

    async def holds(self, repo, branch, commit):
        if self.step == "holds":
            raise self.error
        return await super().holds(repo, branch, commit)

    async def track(self, repo, branch, remote_branch):
        if self.step == "track":
            raise self.error
        return await super().track(repo, branch, remote_branch)

    async def remember_base(self, repo, branch, base, remote=None):
        if self.step == "remember_base":
            raise self.error
        await super().remember_base(repo, branch, base, remote)


@pytest.mark.parametrize("step", ["merge_base", "holds", "track", "remember_base"])
@pytest.mark.parametrize(
    "error",
    [
        GitRefused("fatal: bad object 1a2b3c"),
        WorkGone("fatal: bad object 1a2b3c"),
        GitTimedOut("fatal: bad object 1a2b3c"),
    ],
    ids=["refused", "work-gone", "timed-out"],
)
async def test_git_refusing_or_failing_in_the_project_s_checkout_is_a_refusal_with_git_s_reason(
    step, error
):
    """The board hears RetargetRefused only: the `Retargets` port says a check raises InvalidTask, never a RunError."""
    runs = InMemoryRunRepository()
    await runs.save(build(12, "work/12-fix-login"))
    service = RetargetService(
        Retargeter(FailingGit(step, error)), runs, InMemoryLandingRepository()
    )

    with pytest.raises(
        RetargetRefused,
        match="^git failed in the project's checkout: fatal: bad object 1a2b3c$",
    ):
        await service.retarget(RetargetChange(12, PROJECT, "main", "origin/next"))


async def test_an_undo_that_fails_in_a_way_it_doesn_t_say_is_logged_not_raised(
    world, caplog
):
    caplog.set_level(logging.ERROR)
    world.git.error = RuntimeError("the adapter broke")

    await world.service.undo(
        RetargetChange(12, PROJECT, "main", "feat/new"), RETARGETED
    )

    assert "could not undo moving #12 onto release-2.3" in caplog.text


async def test_a_subtask_that_finished_with_nothing_to_land_has_its_work_still(world):
    await world.runs.save(build(55, "work/55-permissions"))
    await world.landings.save(
        TaskLanding(
            55,
            PROJECT,
            LandingStatus.LANDED,
            "work/55-permissions",
            T1,
            nothing="no_repository",
        )
    )

    await world.service.retarget(
        RetargetChange(44, PROJECT, "main", "develop", subtask_ids=(55,))
    )

    [spec] = world.git.retargets
    assert (spec.branches, spec.landed) == (("work/55-permissions",), ())
