"""The conductor: it organizes a split task's subtasks by itself, from the parent's workflow and its subtask
workflow.

Once the parent enters its workflow's go column (In progress, on Standard), it releases the parent's subtasks waiting
in their workflow's first column (Ready) whose predecessors have all landed, by wave then board order, while fewer than
the parent's cap are in flight: system moves into the subtask workflow's start column (In progress), so their agents
start as usual. It looks again after every landing, link edited, subtask added or deleted, cap changed and move, and
when the service starts. A parent out of its go column releases no more of them; those in flight carry on.

Subtasks land without you, along their own workflow: on Standard subtasks, Security approving one moves it to Done,
which lands it. A subtask workflow without a column (a copy for a project that turned an agent off) simply has no
column to stop in. A held subtask waits for you. When the last subtask has landed, the parent goes to its workflow's
final review column (Review) for a final review of the whole job.

The conductor only moves tasks forward, and a top-level task only to its final review.

A parent that comes after a task that hasn't landed yet (a starts-after link) releases none of its subtasks:
they wait with it. `TaskOrder` lets it go once that task lands, through `family_changed`."""

import asyncio
import logging
from collections.abc import Coroutine
from datetime import datetime
from typing import TYPE_CHECKING, Any

from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import Task, TaskError
from naas_abi_core.services.work.board.domain.subtasks import release
from naas_abi_core.services.work.board.domain.workflow import landing_columns
from naas_abi_core.services.work.board.ports import LandingStatus

if TYPE_CHECKING:
    from naas_abi_core.services.work.board.domain.task_order import TaskOrder

log = logging.getLogger(__name__)


class Conductor:
    def __init__(
        self,
        board: TaskBoard,
        landings: LandingStatus,
        follow: bool = True,
        order: "TaskOrder | None" = None,
    ) -> None:
        """`follow` hears the board's moves, deletions and family changes; landings come from `task_landed`. `order` says
        whether a parent's links to other tasks hold its subtasks back: without it, none do."""
        self._order = order
        self._board = board
        self._landings = landings
        self._locks: dict[int, asyncio.Lock] = {}
        self._pending: set[asyncio.Task] = set()
        if follow:
            board.on_move(self.task_moved)
            board.on_delete(self.task_deleted)
            board.on_family(self.family_changed)

    # What it follows

    def task_moved(self, task: Task, before: Task) -> None:
        self._spawn(self._moved(task, before))

    def task_landed(self, task_id: int) -> None:
        self._spawn(self._landed(task_id))

    def task_deleted(self, task: Task) -> None:
        if task.parent_id is not None:
            self._spawn(self._recheck(task.parent_id))

    def family_changed(self, parent_id: int) -> None:
        self._spawn(self._recheck(parent_id))

    async def adopt(self) -> None:
        """After a restart: every parent picks up where it was."""
        for parent_id in sorted(
            {t.parent_id for t in await self._board.tasks() if t.parent_id is not None}
        ):
            await self._recheck(parent_id)

    async def settled(self) -> None:
        """Waits for work in flight (tests, shutdown)."""
        while pending := [task for task in self._pending if not task.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    # What it does

    async def _moved(self, task: Task, before: Task) -> None:
        if task.parent_id is not None:
            await self._recheck(task.parent_id)
        elif await self._board.subtasks(task.id):
            # The go, or a pause ending: with every subtask landed already, the final review is next.
            workflow = await self._board.workflow_of(task)
            forward = workflow.index(before.stage) < workflow.index(task.stage)
            await self._recheck(task.id, go=task.stage == workflow.go and forward)

    async def _landed(self, task_id: int) -> None:
        task = await self._board.task(task_id)
        if task.parent_id is not None:
            await self._recheck(task.parent_id)

    async def _recheck(self, parent_id: int, go: bool = False) -> None:
        """Releases what can start; or, every subtask landed, sends the parent to its final review: on the go, or when
        the last one landed while it was in its go column. A parent sent back from that review, or with an agent of its
        own, stays with its builder."""
        async with self._locks.setdefault(parent_id, asyncio.Lock()):
            try:
                parent = await self._board.task(parent_id)
            except TaskError:
                return  # deleted meanwhile
            subtasks = await self._board.subtasks(parent_id)
            if not subtasks:
                return
            workflows = await self._board.workflows_of([parent, *subtasks])
            workflow = workflows[parent.id]
            work = await self._landings.of(subtasks, landing_columns(workflows))
            landed = {task_id for task_id, w in work.items() if w.landed}
            if len(landed) == len(subtasks):
                last = max(
                    (w.landed_at for w in work.values() if w.landed_at), default=None
                )
                if (
                    workflow.go is not None
                    and workflow.final_review is not None
                    and parent.stage == workflow.go
                    and (go or (not parent.agents and _after(last, parent.stage_since)))
                ):
                    await self._move(parent.id, workflow.final_review, workflow.go)
                return
            if self._order is not None and await self._order.holds_start(parent.id):
                return  # it comes after a task that hasn't landed: its subtasks wait with it
            for task_id in release(parent, subtasks, landed, workflows).start:
                released = workflows[task_id]
                if (
                    released.start is not None
                ):  # always: `release` leaves out workflows without one
                    await self._move(task_id, released.start, released.first)

    async def _move(self, task_id: int, stage: str, expect: str) -> None:
        try:
            await self._board.system_move(task_id, stage, expect=expect)
        except TaskError as refused:
            log.info("did not move #%s to %s: %s", task_id, stage, refused)

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(self._quietly(work))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _quietly(self, work: Coroutine[Any, Any, None]) -> None:
        try:
            await work
        except TaskError as gone:
            log.info("subtasks: %s", gone)  # a task deleted meanwhile
        except Exception:
            log.exception("subtasks: could not look at a family")


def _after(landed: datetime | None, since: datetime | None) -> bool:
    """Whether the last subtask landed while the parent was in its go column; any time, for a parent with no record of
    entering it."""
    return since is None or (landed is not None and landed >= since)
