"""Requests the owner approved, run on the work service's own board and landings, in-process: each step through the
owner's own path, as the web app's buttons do. `land` is the owner's Land or Retry (`LandingService.land`), a move the
owner's move by hand (`TaskBoard.move`), lifting a hold what the owner's own start or resume does (`TaskBoard.take_over`),
and the landing switch `TaskBoard.choose_landing`. Each refusal comes back as ActionRefused, saying why."""

import contextlib
import logging
from collections.abc import Awaitable, Callable, Iterator
from datetime import datetime
from typing import Protocol

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import (
    WORK,
    EventKind,
    Task,
    TaskError,
    TaskNotFound,
    by_hand,
)
from naas_abi_core.services.work.board.domain.models import (
    TaskChanged as BoardTaskChanged,
)
from naas_abi_core.services.work.board.domain.workflow import (
    crosses_a_gate,
    hold_reason,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    ActionRefused,
    ColumnView,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    ChangedMeanwhile,
    RequestTask,
)
from naas_abi_core.services.work.runs.domain.models import RunError
from naas_abi_core.services.work.runs.domain.models import (
    TaskChanged as LandingTaskChanged,
)

log = logging.getLogger(__name__)


class Land(Protocol):
    """The owner's Land or Retry (`LandingService.land`), with the check of the task as approved."""

    def __call__(
        self, task_id: int, *, expect: str, unchanged_since: datetime | None
    ) -> Awaitable[object]: ...


class BoardRequestTasks:
    """`landable(task)`: whether the task would land on entering the column that lands, as its person's own move reads
    it (None: always). `may_merge(task_id, column)`: refuses (ActionRefused) a step that lands the task when the
    approver, in whose call it runs, may not merge into its repository: a `land` step (`column` None), or a move into
    `column` that lands it. It changes nothing, as the person's own move or Land refuses up front (None: no check)."""

    def __init__(
        self,
        board: TaskBoard,
        land: Land,
        landable: Callable[[Task], Awaitable[bool]] | None = None,
        may_merge: Callable[[int, str | None], Awaitable[None]] | None = None,
    ) -> None:
        self._board = board
        self._land = land
        self._landable = landable
        self._may_merge = may_merge

    async def task(self, task_id: int) -> RequestTask | None:
        try:
            task = await self._board.task(task_id)
        except TaskNotFound:
            return None
        workflow = await self._board.workflow_of(task)
        columns = tuple(
            ColumnView(c.id, c.label, c.lands, c.final, c.split, c.pull_request)
            for c in workflow.columns
        )
        held = hold_reason(task, workflow) if not task.archived else None

        def gates(lands: bool) -> frozenset[tuple[str, str]]:
            return frozenset(
                (source.id, target.id)
                for source in workflow.columns
                for target in workflow.columns
                if crosses_a_gate(workflow, source.id, target.id, lands=lands)
            )

        return RequestTask(
            task.id,
            task.project_id,
            task.stage,
            columns,
            task.updated_at,
            task.archived,
            held,
            task.lands,
            task.owner_id,
            gates(lands=False),
            gates(lands=True),
            await self._landable(task) if self._landable is not None else True,
        )

    async def land(
        self,
        task_id: int,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        if self._may_merge is not None:
            await self._may_merge(task_id, None)
        with _refused(task_id):
            await self._land(task_id, expect=expect, unchanged_since=unchanged_since)
        if by is not None:
            # The landing started already: a history that can't be written is logged, never a step that failed.
            try:
                await self._board.record(task_id, EventKind.LANDING, by_hand(by))
            except Exception:
                log.exception(
                    "could not record in task #%s's history who approved its landing",
                    task_id,
                )

    async def move(
        self,
        task_id: int,
        column: str,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        if self._may_merge is not None:
            await self._may_merge(task_id, column)
        with _refused(task_id):
            await self._board.move(
                task_id, column, by=by, expect=expect, unchanged_since=unchanged_since
            )

    async def lift_hold(
        self,
        task_id: int,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        with _refused(task_id):
            await self._board.take_over(
                task_id,
                expect=expect,
                unchanged_since=unchanged_since,
                lifts_hold=True,
                by=by,
            )

    async def choose_landing(
        self,
        task_id: int,
        lands: bool,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        with _refused(task_id):
            await self._board.choose_landing(
                task_id, lands, expect=expect, unchanged_since=unchanged_since, by=by
            )

    async def note(self, task_id: int, body: str) -> None:
        with _refused(task_id):
            await self._board.add_note(task_id, body, WORK)


@contextlib.contextmanager
def _refused(task_id: int) -> Iterator[None]:
    try:
        yield
    except (BoardTaskChanged, LandingTaskChanged) as error:
        raise ChangedMeanwhile(str(error)) from error
    except (TaskNotFound, LookupError) as error:
        raise ActionRefused(f"No task #{task_id}.") from error
    except (TaskError, RunError) as error:
        raise ActionRefused(str(error)) from error
