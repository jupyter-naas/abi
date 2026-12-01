import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.adapters.contracts.target_rules_contract import (
    TargetRulesContract,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_target_rules import (
    RunsTargetRules,
)
from naas_abi_core.services.work.board.adapters.secondary.target_refusals import LANDING
from naas_abi_core.services.work.board.domain.models import Built
from naas_abi_core.services.work.runs.adapters.secondary.document_run_repository import (
    DocumentRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.domain.models import (
    LandingStatus,
    Origin,
    Role,
    Run,
    RunStatus,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)
SESSION = "5b1c0a4e-1111-4222-8333-944445555666"


def build(task_id: int, how: str) -> Run:
    branch = None if how == "shared" else f"work/{task_id}-t"
    running = how in ("running", "reviewing")
    status = RunStatus.RUNNING if running else RunStatus.STARTING
    role, column = (
        (Role.REVIEWS, "review")
        if how in ("opening", "reviewing")
        else (Role.BUILDS, "in_progress")
    )
    return Run(
        f"b{task_id}",
        task_id,
        1,
        role,
        AgentPreset("claude"),
        status,
        T0,
        column,
        column,
        branch=branch,
        session_id=SESSION if how in ("resuming", "running", "reviewing") else None,
    )


def built(task_id: int, how: str, at: datetime = T0, **changes) -> Run:
    """A build that finished (or failed): on a branch of its own, in the project's shared checkout, or having cut
    nothing."""
    run = Run(
        f"{how}{task_id}{at.minute}",
        task_id,
        1,
        Role.BUILDS,
        AgentPreset("claude"),
        RunStatus.STOPPED,
        at,
        "in_progress",
        "build",
        branch=None if how == "shared" else f"work/{task_id}-t",
        session_id=None if how == "uncut" else SESSION,
    )
    if how == "uncut":
        run = dataclasses.replace(run, status=RunStatus.FAILED)
    return dataclasses.replace(run, **changes)


class Bound:
    @pytest.fixture
    def landings(self):
        return InMemoryLandingRepository()

    @pytest.fixture
    def rules(self, runs, landings):
        return RunsTargetRules(runs, landings)

    @pytest.fixture
    def given(self, runs):
        async def given(task_id, how):
            if how is not None:
                await runs.save(build(task_id, how))

        return given

    @pytest.fixture
    def given_landing(self, landings):
        async def given_landing(task_id, landing):
            if landing is not None:
                await landings.save(
                    TaskLanding(
                        task_id,
                        LandingStatus(landing),
                        f"work/{task_id}-t",
                        T0,
                        base="main",
                    )
                )

        return given_landing

    @pytest.fixture
    def given_built(self, runs):
        async def given_built(task_id, how):
            if how is not None:
                await runs.save(built(task_id, how))

        return given_built


class TestRunsTargetRules(Bound, TargetRulesContract):
    @pytest.fixture
    def runs(self):
        return InMemoryRunRepository()


class TestRunsTargetRulesOnDocuments(Bound, TargetRulesContract):
    @pytest.fixture
    def runs(self, work_store):
        return DocumentRunRepository(work_store)


async def test_a_build_still_cutting_does_not_hide_the_branch_an_earlier_one_worked_on():
    runs = InMemoryRunRepository()
    await runs.save(built(12, "own"))
    await runs.save(built(12, "uncut", T0.replace(minute=5), status=RunStatus.STARTING))

    assert await RunsTargetRules(runs).built(12) == Built("work/12-t")


async def test_the_latest_build_that_worked_decides():
    runs = InMemoryRunRepository()
    await runs.save(built(12, "own"))
    await runs.save(built(12, "shared", T0.replace(minute=5)))

    assert await RunsTargetRules(runs).built(12) == Built()


async def test_a_build_in_the_shared_checkout_that_failed_before_it_ran_built_nothing():
    runs = InMemoryRunRepository()
    await runs.save(built(12, "shared", status=RunStatus.FAILED, session_id=None))

    assert await RunsTargetRules(runs).built(12) is None


async def test_a_build_that_failed_once_its_branch_was_cut_built_on_it():
    runs = InMemoryRunRepository()
    await runs.save(built(12, "uncut", base="main"))

    assert await RunsTargetRules(runs).built(12) == Built("work/12-t")


async def test_a_session_you_linked_built_nothing():
    runs = InMemoryRunRepository()
    await runs.save(built(12, "shared", origin=Origin.LINKED))

    assert await RunsTargetRules(runs).built(12) is None


async def test_a_landing_on_its_way_but_not_recorded_yet_holds_the_branch():
    rules = RunsTargetRules(
        InMemoryRunRepository(),
        InMemoryLandingRepository(),
        starting=lambda task_id: task_id == 12,
    )

    assert (await rules.landing(12), await rules.landing(13)) == (LANDING, None)


async def test_without_landings_nothing_lands():
    assert await RunsTargetRules(InMemoryRunRepository()).landing(12) is None
