import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.domain.models import AfterKind
from naas_abi_core.services.work.board.domain.task_order_test import API, WEB, world
from naas_abi_core.services.work.coordinators.adapters.contracts.quiet_tasks_contract import (
    QuietTasksContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.board_quiet_tasks import (
    BoardQuietTasks,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.memory_task_board import (
    SUBTASKS,
    task_board,
)
from naas_abi_core.services.work.coordinators.domain.quiet import candidates

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


class Harness:
    def __init__(self, board) -> None:
        self._board = board

    async def add(
        self, project_id, stage, title="A task", archived=False, subtask_of=None
    ):
        task = await self._board.create(
            project_id, title, stage=stage if subtask_of is None else None
        )
        changes = {"stage": stage}
        if subtask_of is not None:
            changes |= {"workflow_id": SUBTASKS, "parent_id": subtask_of}
        if archived:
            changes |= {"archived_at": T0, "archived_by": "you"}
        await self._board._tasks.save_many([dataclasses.replace(task, **changes)])
        return task.id

    async def order(self, task_id, before_id):
        before = await self._board.task(before_id)
        task = await self._board.task(task_id)
        await self._board._tasks.save_many(
            [dataclasses.replace(task, rank=before.rank - 1)]
        )


class TestBoardQuietTasks(QuietTasksContract):
    @pytest.fixture
    def real(self):
        return task_board()

    @pytest.fixture
    def quiet(self, real):
        return BoardQuietTasks(real)

    @pytest.fixture
    def board(self, real):
        return Harness(real)


async def test_a_held_task_says_why():
    board = task_board()
    held = await Harness(board).add(1, "ready")
    await board._tasks.save_many(
        [dataclasses.replace(await board.task(held), send_backs=99)]
    )

    [task] = (await BoardQuietTasks(board).tasks([1]))[1]

    assert task.held is not None and "Sent back" in task.held


async def test_a_ready_task_a_starts_after_link_waits_on_is_marked_through_the_real_task_order():
    """`after_holds` reads what holds a task where it sits, which in Ready is nothing."""
    w = world()
    api = await w.board.create(WEB, "The API", stage="ready")
    client = await w.board.create(API, "Its client", stage="ready")
    later = await w.board.create(API, "Lands after it", stage="ready")
    free = await w.board.create(API, "Free", stage="ready")
    await w.order.add(client.id, api.id)
    await w.order.add(later.id, api.id, AfterKind.LANDS)

    found = await BoardQuietTasks(w.board, w.order.starts_waiting).tasks([API])
    tasks = {t.id: t for t in found[API]}

    assert {task_id: t.starts_after for task_id, t in tasks.items()} == {
        client.id: True,
        later.id: False,
        free.id: False,
    }
    assert [c.id for c in candidates(tasks.values())] == [later.id, free.id]
