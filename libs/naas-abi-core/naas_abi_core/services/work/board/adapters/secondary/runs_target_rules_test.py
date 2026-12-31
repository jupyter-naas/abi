import dataclasses
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from naas_abi_core.services.work.board.adapters.contracts.target_rules_contract import (
    TargetRulesContract,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_target_rules import (
    RunsTargetRules,
)
from naas_abi_core.services.work.board.adapters.secondary.target_refusals import (
    BUILD_CUTTING,
    LANDING,
)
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
    NO_REPOSITORY,
    LandingStatus,
    Origin,
    PlaceWait,
    Role,
    Run,
    RunStatus,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.store.ops import new_op_id, op_document_id, stage_op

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
                        1,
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


async def test_a_build_that_waits_for_a_place_built_nothing_and_a_waiting_resume_did():
    runs = InMemoryRunRepository()
    wait = PlaceWait(T0, "in_progress", entry=True, ahead=0)
    waiting = await runs.save(
        built(12, "uncut", status=RunStatus.WAITING, branch=None, wait=wait)
    )
    assert await RunsTargetRules(runs).built(12) is None

    await runs.save(dataclasses.replace(waiting, branch="work/12-t", session_id="s"))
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


class Cards:
    """Task cards by id, as the board's task repository gives them: only their `stage_ops` matter here."""

    def __init__(self, **stage_ops):
        self.stage_ops = {int(key[1:]): value for key, value in stage_ops.items()}

    async def get(self, task_id):
        if task_id not in self.stage_ops:
            return None
        return SimpleNamespace(stage_ops=self.stage_ops[task_id])


def in_flight(task_id: int, op: str, version: int = 3) -> Run:
    """A build written with a move of its task, not marked real: cutting, as it has no session yet."""
    return dataclasses.replace(
        build(task_id, "cutting"),
        id=op_document_id(task_id, version, op, "run"),
        op=op,
        task_version=version,
        real=False,
    )


async def test_a_build_of_a_move_its_card_doesn_t_name_holds_no_branch():
    runs = InMemoryRunRepository()
    op = new_op_id()
    await runs.save(in_flight(12, op))
    await runs.save(
        dataclasses.replace(built(12, "own"), status=RunStatus.FAILED, session_id=None)
    )
    rules = RunsTargetRules(runs, tasks=Cards(t12=()))

    assert await rules.refusal(12) is None
    assert await rules.refusals([12], [1]) == {}
    assert await rules.built(12) is None


async def test_a_build_of_a_move_its_card_names_holds_the_branch_until_it_is_marked_real():
    runs = InMemoryRunRepository()
    op = new_op_id()
    await runs.save(in_flight(12, op))
    rules = RunsTargetRules(runs, tasks=Cards(t12=(stage_op(op, 3),)))

    assert await rules.refusal(12) == BUILD_CUTTING
    assert await rules.refusals([12, 13], [1]) == {12: BUILD_CUTTING}


async def test_without_the_cards_only_runs_marked_real_count():
    runs = InMemoryRunRepository()
    await runs.save(in_flight(12, new_op_id()))

    assert await RunsTargetRules(runs).refusal(12) is None


async def test_work_on_no_branch_has_not_landed_for_its_target():
    """A task that finished with nothing to land (its project named no repository): its branch may still change."""
    landings = InMemoryLandingRepository()
    rules = RunsTargetRules(InMemoryRunRepository(), landings)
    landed = TaskLanding(12, 1, LandingStatus.LANDED, "work/12-t", T0)
    await landings.save(dataclasses.replace(landed, nothing=NO_REPOSITORY))
    await landings.save(dataclasses.replace(landed, task_id=13))

    assert [await rules.landed(task_id) for task_id in (12, 13)] == [False, True]
