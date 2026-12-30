import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.board.adapters.contracts.landing_status_contract import (
    LandingStatusContract,
    task,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_landing_status import (
    RunsLandingStatus,
)
from naas_abi_core.services.work.board.domain.models import AgentAtWork
from naas_abi_core.services.work.runs.adapters.secondary.document_landing_repository import (
    DocumentLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_pull_request_repository import (
    DocumentPullRequestRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_run_repository import (
    DocumentRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_pull_request_repository import (
    InMemoryPullRequestRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    LandingStatus,
    PlaceWait,
    PullCheck,
    PullRequestRecord,
    PullState,
    Role,
    Run,
    RunStatus,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)
PROJECT = 1  # the project of the contract's tasks


class Harness:
    def __init__(self, runs, landings, pulls) -> None:
        self.runs, self.landings, self.pulls = runs, landings, pulls
        self.status = RunsLandingStatus(self.runs, self.landings, self.pulls)
        self._count = 0

    async def _save(self, task_id: int, role: Role, **fields) -> None:
        self._count += 1
        start = T0 + timedelta(minutes=self._count)
        column, agent = (
            ("scoping", "scoping") if role is Role.PLANS else ("in_progress", "build")
        )
        run = Run(
            f"r{self._count}",
            task_id,
            PROJECT,
            role,
            AgentPreset("claude"),
            RunStatus.STOPPED,
            start,
            column,
            agent,
            session_id=f"s{self._count}",
            **fields,
        )
        await self.runs.save(run)

    async def started(self, task_id):
        await self._save(task_id, Role.PLANS)

    async def built(self, task_id, branch, base="main"):
        await self._save(task_id, Role.BUILDS, branch=branch, base=base)

    async def landing(
        self, task_id, status, onto=None, commit=None, at=None, *, pushed_to=None, pull_request=None, branch_note=None,
        pull_number=None, waiting=None, error=None, nothing=None,
    ):  # fmt: skip
        build = next(r for r in await self.runs.of_task(task_id) if r.branch)
        there = await self.landings.get(task_id)
        await self.landings.save(
            TaskLanding(
                task_id, PROJECT, LandingStatus(status), build.branch, T0, build.base, commit, pushed_to, onto=onto,
                ended_at=at, pull_request=pull_request, branch_note=branch_note, pull_number=pull_number,
                waiting=waiting, error=error, nothing=nothing, version=there.version if there else 0,
            )
        )  # fmt: skip

    async def pulled(
        self,
        task_id,
        number=None,
        url=None,
        state=None,
        checks=(),
        reason=None,
        failed=False,
    ):
        there = await self.pulls.get(task_id)
        await self.pulls.save(
            PullRequestRecord(
                task_id, PROJECT, number, url, PullState(state) if state else None,
                checks=tuple(PullCheck(name, CheckState(check)) for name, check in checks), reason=reason,
                failed=failed, version=there.version if there else 0,
            )
        )  # fmt: skip


class TestRunsLandingStatus(LandingStatusContract):
    @pytest.fixture
    def harness(self):
        return Harness(
            InMemoryRunRepository(),
            InMemoryLandingRepository(),
            InMemoryPullRequestRepository(),
        )


class TestRunsLandingStatusOnDocuments(LandingStatusContract):
    @pytest.fixture
    def harness(self, work_store):
        return Harness(
            DocumentRunRepository(work_store),
            DocumentLandingRepository(work_store),
            DocumentPullRequestRepository(work_store),
        )


async def test_a_failed_start_is_no_session_and_a_shared_checkout_build_has_nothing_to_land():
    harness = Harness(
        InMemoryRunRepository(),
        InMemoryLandingRepository(),
        InMemoryPullRequestRepository(),
    )
    await harness._save(1, Role.BUILDS)
    await harness.runs.save(
        Run(
            "f", 1, PROJECT, Role.BUILDS, AgentPreset("claude"), RunStatus.FAILED, T0, "in_progress", "build",
            error="The sandbox did not answer.",
        )
    )  # fmt: skip

    [work] = (await harness.status.of([task(1, "done")], {1: "done"})).values()

    assert (work.sessions, work.branch, work.landed) == (1, None, True)


async def test_a_start_that_waits_for_a_place_is_no_session_yet_and_says_how_many_are_ahead():
    harness = Harness(
        InMemoryRunRepository(),
        InMemoryLandingRepository(),
        InMemoryPullRequestRepository(),
    )
    await harness.runs.save(
        Run(
            "1:w", 1, PROJECT, Role.BUILDS, AgentPreset("claude"), RunStatus.WAITING, T0, "in_progress", "build",
            wait=PlaceWait(T0, "in_progress", entry=True, ahead=2),
        )
    )  # fmt: skip

    [work] = (
        await harness.status.of([task(1, "in_progress")], {1: "in_progress"})
    ).values()

    assert (work.sessions, work.branch) == (0, None)
    assert work.agents == (AgentAtWork("build", "in_progress", "waiting", 2),)


async def test_a_run_whose_card_was_not_saved_is_no_session_of_its_task():
    """The stage-change protocol's rule for readers: a run written with a move that stopped before its card isn't
    real, so its build neither counts nor lands."""
    harness = Harness(
        InMemoryRunRepository(),
        InMemoryLandingRepository(),
        InMemoryPullRequestRepository(),
    )
    await harness._save(
        1,
        Role.BUILDS,
        branch="work/1-t",
        base="main",
        op="op-1",
        task_version=4,
        real=False,
    )

    [work] = (await harness.status.of([task(1, "done")], {1: "done"})).values()
    assert (work.sessions, work.branch, work.landed) == (0, None, True)

    saved = dataclasses.replace(task(1, "done"), stage_ops=("op-1@4",))
    [work] = (await harness.status.of([saved], {1: "done"})).values()
    assert (work.sessions, work.branch, work.landed) == (1, "work/1-t", False)


async def test_tasks_of_several_projects_are_read_project_by_project():
    harness = Harness(
        InMemoryRunRepository(),
        InMemoryLandingRepository(),
        InMemoryPullRequestRepository(),
    )
    reads: list[int] = []
    of_project = harness.landings.of_project

    async def counted(project_id):
        reads.append(project_id)
        return await of_project(project_id)

    harness.landings.of_project = counted
    await harness.built(1, "work/1-t")
    await harness.landing(1, "landed", commit="c0ffee")
    other = dataclasses.replace(task(2, "done"), project_id=2)

    work = await harness.status.of(
        [task(1, "done"), task(3, "done"), other], {1: "done", 2: "done", 3: "done"}
    )

    assert sorted(reads) == [1, 2]
    assert (work[1].commit, work[1].landed, work[2].landing) == ("c0ffee", True, None)
