from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.adapters.contracts.retargets_contract import (
    RetargetsContract,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_retargets import (
    RunsRetargets,
)
from naas_abi_core.services.work.board.domain.models import InvalidTask, Retarget
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.domain.landing import LandingService
from naas_abi_core.services.work.runs.domain.models import (
    GitRefused,
    LandingStatus,
    ProjectInfo,
    RetargetRefused,
    RetargetResult,
    Role,
    Run,
    RunStatus,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.runs.domain.retarget import RetargetService
from naas_abi_core.services.work.runs.domain.service import RunService

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
WEB = ProjectInfo(10, "web", "acme", (), workspace_id="acme")


class Projects:
    async def project(self, project_id):
        if project_id != 10:
            raise LookupError(project_id)
        return WEB


class Retargeting:
    """The project's checkout answering as git would: a remote's branch lands on its local branch, a new one is made.
    A project other than 10 is gone."""

    def __init__(self) -> None:
        self.refusals: dict[str, str] = {}
        self.failures: dict[
            str, Exception
        ] = {}  # git failing, as the RetargetGit port says it may

    async def retarget(self, spec):
        if spec.project_id != 10:
            raise LookupError(spec.project_id)
        if reason := self.refusals.get(spec.new):
            raise RetargetRefused(reason)
        if failure := self.failures.get(spec.new):
            raise failure
        if spec.undo:
            return RetargetResult(spec.new)
        base = spec.new.removeprefix("origin/")
        return RetargetResult(
            base, made="4d5e6f" if spec.create or base != spec.new else None
        )


class Harness:
    def __init__(self) -> None:
        self.runs, self.landings = InMemoryRunRepository(), InMemoryLandingRepository()
        self.git = Retargeting()
        projects = Projects()
        retarget = RetargetService(self.git, self.runs, self.landings)
        # Following a change reads no task and lands nothing.
        sessions = RunService(
            None,  # type: ignore[arg-type]
            projects,
            InMemoryRuns(),
            self.runs,
            landings=self.landings,
        )
        landing = LandingService(None, projects, None, self.runs, self.landings)  # type: ignore[arg-type]
        self.retargets = RunsRetargets(
            lambda: retarget, lambda: sessions, lambda: landing
        )

    async def built(self, task_id, base):
        await self.runs.save(
            Run(
                f"b{task_id}", task_id, 10, Role.BUILDS, AgentPreset("claude"), RunStatus.STOPPED, T0, "in_progress",
                "build", branch=f"work/{task_id}-t", base=base, session_id=f"s{task_id}",
            )
        )  # fmt: skip

    async def refuse(self, branch, reason):
        self.git.refusals[branch] = reason

    async def base(self, task_id):
        return (await self.runs.of_task(task_id))[0].base


@pytest.fixture
def harness():
    return Harness()


class TestRunsRetargets(RetargetsContract):
    pass


async def test_recorded_a_landing_that_failed_on_the_old_base_names_the_new_one(
    harness,
):
    await harness.built(12, "main")
    await harness.landings.save(
        TaskLanding(
            12, 10, LandingStatus.FAILED, "work/12-t", T0, base="main", error="refused"
        )
    )

    change = Retarget(12, 10, "main", "release")
    done = await harness.retargets.check(change)

    await harness.retargets.record(change, done)
    assert (await harness.landings.get(12)).base == "main"  # not under the board's lock
    await harness.retargets.follow(change, done)
    assert (await harness.landings.get(12)).base == "release"


async def test_a_task_whose_project_is_gone_is_refused(harness):
    with pytest.raises(InvalidTask, match="Its project is gone"):
        await harness.retargets.check(Retarget(12, 99, "main", "release"))


async def test_git_refusing_in_the_project_s_checkout_is_an_invalid_task_with_git_s_reason(
    harness,
):
    harness.git.failures["release"] = GitRefused("fatal: bad object 1a2b3c")

    with pytest.raises(
        InvalidTask,
        match="^git failed in the project's checkout: fatal: bad object 1a2b3c$",
    ):
        await harness.retargets.check(Retarget(12, 10, "main", "release"))
