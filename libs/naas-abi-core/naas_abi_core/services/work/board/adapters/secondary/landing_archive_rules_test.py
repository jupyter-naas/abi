import asyncio
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.adapters.contracts.archive_rules_contract import (
    ArchiveRulesContract,
)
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
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import InvalidTask
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_workflows import (
    InMemoryRunWorkflows,
)
from naas_abi_core.services.work.runs.adapters.secondary.sources import BoardTasks
from naas_abi_core.services.work.runs.domain.landing import LandingService
from naas_abi_core.services.work.runs.domain.models import (
    NO_REPOSITORY,
    LandingStatus,
    LandResult,
    ProjectInfo,
    Role,
    Run,
    RunStatus,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)


def build(task_id: int, shared: bool = False) -> Run:
    """A build in a checkout of its own, or with `shared` in the project's shared checkout: no branch of its own."""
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
        branch=None if shared else f"work/{task_id}-t",
        session_id=f"s{task_id}",
    )


class HeldTasks:
    """A board that holds each landing on its way at its first look at the task, until let go. It knows no task: one
    with nothing to land has no family branch either."""

    def __init__(self):
        self.gate = asyncio.Event()
        self.landing: set[int] = set()

    async def task(self, task_id):
        if task_id in self.landing:
            await self.gate.wait()
        raise LookupError(task_id)


class TestLandingArchiveRules(ArchiveRulesContract):
    @pytest.fixture
    def runs(self):
        return InMemoryRunRepository()

    @pytest.fixture
    def landings(self):
        return InMemoryLandingRepository()

    @pytest.fixture
    def tasks(self):
        return HeldTasks()

    @pytest.fixture
    async def service(self, runs, landings, tasks):
        # Archiving only reads landings: nothing lands here.
        service = LandingService(tasks, None, None, runs, landings)
        yield service
        tasks.gate.set()
        await service.settled()

    @pytest.fixture
    def rules(self, service):
        return LandingArchiveRules(lambda: service)

    @pytest.fixture
    def given(self, runs, landings, service, tasks):
        async def given(task_id, landing):
            if landing == "starting":
                await runs.save(build(task_id))
                tasks.landing.add(task_id)
                service.task_moved(task_id, "done", "security")
                return
            if landing is None:
                return
            await runs.save(build(task_id, shared=landing == "shared"))
            if landing not in ("shared", "unlanded"):
                nothing = NO_REPOSITORY if landing == "no_repository" else None
                status = LandingStatus.LANDED if nothing else LandingStatus(landing)
                await landings.save(
                    TaskLanding(
                        task_id, 1, status, f"work/{task_id}-t", T0, nothing=nothing
                    )
                )

        return given


class HeldProjects:
    """The project of a landing that waits to be let go: it has entered Done but isn't recorded yet."""

    def __init__(self):
        self.gate = asyncio.Event()

    async def project(self, project_id):
        await self.gate.wait()
        return ProjectInfo(project_id, "web", "acme", (), workspace_id="acme")


class Lander:
    async def head(self, repository, branch):
        return None

    async def land(self, spec):
        return LandResult(spec.base or "main", "1a2b3c4d5e6f", "origin/main")


class AnyProject:
    async def ids(self):
        return [1]

    async def exists(self, project_id):
        return True

    async def is_git(self, project_id):
        return True


async def test_you_cannot_archive_a_task_whose_landing_has_not_been_recorded_yet():
    """Moved to Done and archived at once: the archive waits for the landing, which lands the task in Done."""
    runs, projects = InMemoryRunRepository(), HeldProjects()
    landings: LandingService | None = None
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        AnyProject(),
        LandingArchiveRules(lambda: landings),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
    )
    landings = LandingService(
        BoardTasks(board, InMemoryRunWorkflows()),
        projects,
        Lander(),
        runs,
        InMemoryLandingRepository(),
    )
    board.on_move(
        lambda task, before: landings.task_moved(task.id, task.stage, before.stage)
    )
    task = await board.create(1, "t", stage="security")
    await runs.save(build(task.id))

    await board.move(task.id, "done")
    with pytest.raises(InvalidTask, match="landing is starting"):
        await board.archive(task.id)
    projects.gate.set()
    await landings.settled()

    assert (await landings.landing(task.id)).status is LandingStatus.LANDED
    assert (await board.archive(task.id)).archived
