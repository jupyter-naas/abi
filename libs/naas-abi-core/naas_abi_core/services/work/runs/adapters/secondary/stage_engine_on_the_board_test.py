"""The stage engine on the board, by the stage-change protocol, on the in-memory adapters and on the document
adapters: a build you start from Ready writes its run between the move's events and the task's card, create-only with
the move's op, and marks it real once the card is saved. A move that stops before its card leaves a run that no reader
takes as a session of the task, and the engine's adoption at start deletes it."""

import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.adapters.secondary.document_task_event_repository import (
    DocumentTaskEventRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_note_repository import (
    DocumentTaskNoteRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_repository import (
    DocumentTaskRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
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
from naas_abi_core.services.work.board.adapters.secondary.runs_target_rules import (
    RunsTargetRules,
)
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import AgentLink
from naas_abi_core.services.work.runs.adapters.secondary.document_run_repository import (
    DocumentRunRepository,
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
from naas_abi_core.services.work.runs.domain.models import (
    ProjectInfo,
    RunStatus,
)
from naas_abi_core.services.work.runs.domain.service import RunService
from naas_abi_core.services.work.store.ops import op_document_id, stage_op_parts

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
WEB = ProjectInfo(1, "web", "acme", (), workspace_id="acme")


class Projects:
    async def ids(self):
        return [1]

    async def exists(self, project_id):
        return project_id == 1

    async def is_git(self, project_id):
        return True

    async def project(self, project_id):
        return WEB


class Stopped(BaseException):
    """The process stopped between the run and the card: nothing after it runs, as when the process dies."""


class StopsBeforeTheCard:
    """A task repository whose next save with an op stops before it writes."""

    def __init__(self, tasks) -> None:
        self._tasks = tasks
        self.before = 0

    def __getattr__(self, name):
        return getattr(self._tasks, name)

    async def save_many(self, tasks, op=None):
        if op is not None and self.before:
            self.before -= 1
            raise Stopped()
        return await self._tasks.save_many(tasks, op)


class StageEngineOnTheBoard:
    """Subclass with a `parts` fixture: task, note, event and run repositories on one store."""

    @pytest.fixture
    def world(self, parts):
        tasks, notes, events, runs = parts
        stops = StopsBeforeTheCard(tasks)
        board = TaskBoard(
            stops,
            notes,
            Projects(),
            InMemoryArchiveRules(),
            InMemoryBoardSettings(),
            InMemoryWorkflowSource(),
            clock=lambda: T0,
            events=events,
            target_rules=RunsTargetRules(runs, tasks=tasks),
        )
        sessions = InMemoryRuns()
        source = BoardTasks(board, InMemoryRunWorkflows())
        engine = RunService(source, Projects(), sessions, runs, clock=lambda: T0)
        board.on_link(
            lambda task, agent: engine.agent_linked(
                task.id, agent.session_id, by_hand=task.stays[agent].by_hand
            )
        )
        board.on_unlink(
            lambda task, agent: engine.agent_unlinked(task.id, agent.session_id)
        )
        board.on_stage_ops_leaving(engine.mark_real)
        return board, engine, runs, sessions, stops

    async def test_a_build_started_from_ready_is_written_with_the_move(self, world):
        board, engine, runs, _, _ = world
        task = await board.create(1, "Fix the login", stage="ready")

        run = await engine.start(task.id, "build")
        await engine.settled()

        moved = await board.task(task.id)
        [entry] = moved.stage_ops
        op, version = stage_op_parts(entry)
        assert (moved.stage, version) == ("in_progress", task.version)
        assert run.id == op_document_id(task.id, version, op, "run")
        live = await runs.get(run.id)
        assert (live.op, live.task_version, live.real, live.status) == (
            op,
            version,
            True,
            RunStatus.RUNNING,
        )
        assert moved.agents == (AgentLink(live.session_id),)
        assert [r.id for r in await engine.sessions(task.id)] == [run.id]

    async def test_a_move_that_stops_before_its_card_leaves_a_run_no_reader_sees(
        self, world
    ):
        board, engine, _, sessions, stops = world
        task = await board.create(1, "Fix the login", stage="ready")
        stops.before = 1

        with pytest.raises(Stopped):
            await engine.start(task.id, "build")
        await engine.settled()

        assert (await board.task(task.id)).stage == "ready"
        assert sessions.started == [] and await engine.sessions(task.id) == []

    async def test_at_start_an_orphan_of_an_older_card_is_deleted(self, world, parts):
        board, engine, runs, _, stops = world
        task = await board.create(1, "Fix the login", stage="ready")
        stops.before = 1
        with pytest.raises(Stopped):
            await engine.start(task.id, "build")
        [orphan] = await runs.of_task(task.id)
        await board.edit(task.id, title="Fix the login redirect")  # the card moves on

        await engine.adopt()

        assert await runs.get(orphan.id) is None

    async def test_a_build_on_the_board_starts_again_after_a_stopped_move(self, world):
        board, engine, _, sessions, stops = world
        task = await board.create(1, "Fix the login", stage="ready")
        stops.before = 1
        with pytest.raises(Stopped):
            await engine.start(task.id, "build")

        run = await engine.start(task.id, "build")
        await engine.settled()

        assert (await board.task(task.id)).stage == "in_progress"
        assert [r.id for r in await engine.sessions(task.id)] == [run.id]
        assert len(sessions.started) == 1


class TestStageEngineInMemory(StageEngineOnTheBoard):
    @pytest.fixture
    def parts(self):
        return (
            InMemoryTaskRepository(),
            InMemoryTaskNoteRepository(),
            InMemoryTaskEventRepository(),
            InMemoryRunRepository(),
        )


class TestStageEngineOnDocuments(StageEngineOnTheBoard):
    @pytest.fixture
    def parts(self, work_store):
        return (
            DocumentTaskRepository(work_store),
            DocumentTaskNoteRepository(work_store),
            DocumentTaskEventRepository(work_store),
            DocumentRunRepository(work_store),
        )

    async def test_a_target_change_is_accepted_after_a_move_that_stopped_before_its_card(
        self, world
    ):
        board, engine, runs, _, stops = world
        task = await board.create(1, "Fix the login", stage="ready")
        stops.before = 1
        with pytest.raises(Stopped):
            await engine.start(task.id, "build")
        [orphan] = await runs.of_task(task.id)

        assert (await board.choose_target(task.id, "develop")).target == "develop"

        await (
            engine.adopt()
        )  # at start, its card names it not: deleted, whatever the card's version
        assert await runs.get(orphan.id) is None
        assert (await board.choose_target(task.id, "release")).target == "release"

    async def test_a_run_its_card_names_is_marked_real_before_its_entry_leaves_the_card(
        self, world
    ):
        board, engine, runs, _, _ = world
        task = await board.create(1, "Fix the login", stage="ready")
        run = await engine.start(task.id, "build")
        await engine.settled()
        # Its mark failed after the card was saved: only the card names it now.
        unmarked = dataclasses.replace(await runs.get(run.id), real=False)
        await runs.save(unmarked)
        assert [r.id for r in await engine.sessions(task.id)] == [run.id]

        for stage in (
            "review",
            "in_progress",
        ) * 8:  # 16 more moves: its entry leaves `stage_ops`
            await board.move(task.id, stage)
        await engine.settled()

        assert (await runs.get(run.id)).real
        assert run.id in [r.id for r in await engine.sessions(task.id)]
