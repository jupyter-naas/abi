from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.adapters.contracts.landings_contract import (
    LANDABLE,
    LANDED,
    LandingsContract,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_landings import (
    RunsLandings,
)
from naas_abi_core.services.work.board.domain.models import AgentLink, InvalidTask
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.landing import LandingService
from naas_abi_core.services.work.runs.domain.models import (
    LandingStatus,
    LandResult,
    Origin,
    ProjectInfo,
    Role,
    Run,
    RunStatus,
    TaskInfo,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)
WEB = ProjectInfo(10, "web", "acme", (), workspace_id="acme")


class Tasks:
    async def task(self, task_id):
        if task_id not in (LANDABLE, LANDED):
            raise LookupError(task_id)
        return TaskInfo(
            task_id, 10, "Fix login", "", (), {}, stage="done", workflow=seeded()[0]
        )

    async def moved_in(self, task_id):
        return None

    async def landing_refused(self, task_id):
        pass

    async def task_landed(self, task_id):
        pass


class Projects:
    async def project(self, project_id):
        return WEB


class Lander:
    def __init__(self):
        self.lands = []

    async def head(self, repository, branch):
        return None

    async def land(self, spec):
        self.lands.append(spec.task_id)
        return LandResult("main", "1a2b3c4d5e6f", "origin/main")


def build(task_id):
    return Run(
        f"b{task_id}", task_id, 10, Role.BUILDS, AgentPreset("claude"), RunStatus.STOPPED, T0, "in_progress", "build",
        branch=f"work/{task_id}-fix-login", base="main", session_id=f"s{task_id}",
    )  # fmt: skip


class Harness:
    def __init__(self, service, lander, runs):
        self.service, self.lander, self.runs = service, lander, runs
        self.landings = RunsLandings(service)

    async def landed(self):
        await self.service.settled()
        return self.lander.lands


@pytest.fixture
async def harness():
    lander = Lander()
    runs, landings = InMemoryRunRepository(), InMemoryLandingRepository()
    for task_id in (LANDABLE, LANDED):
        await runs.save(build(task_id))
    await landings.save(
        TaskLanding(
            LANDABLE, 10, LandingStatus.FAILED, build(LANDABLE).branch, T0, "main", error="x", git_refused=True
        )
    )  # fmt: skip
    await landings.save(
        TaskLanding(
            LANDED, 10, LandingStatus.LANDED, build(LANDED).branch, T0, "main", commit="1a2b3c4"
        )
    )  # fmt: skip
    service = LandingService(
        Tasks(), Projects(), lander, runs, landings, clock=lambda: T0, stop_wait=1.0, poll=0.001
    )  # fmt: skip
    return Harness(service, lander, runs)


class TestRunsLandings(LandingsContract):
    pass


async def test_an_agent_you_linked_is_told_to_ask_for_a_retry(harness):
    yours = AgentLink("your-session")
    linked = Run(
        "y1", LANDABLE, 10, Role.LANDS, AgentPreset("codex"), RunStatus.RUNNING, T0, "done", "landing",
        session_id="your-session", origin=Origin.LINKED,
    )  # fmt: skip
    await harness.runs.save(linked)

    with pytest.raises(InvalidTask, match="Ask for a Retry instead."):
        await harness.landings.land(LANDABLE, yours)

    assert await harness.landed() == []
