"""How close each task is to Done, and what a coordinator handles first.

A task's columns left are the columns from its own to its workflow's final column, in the workflow's order: 0 in the
final column. What wakes a coordinator goes in by priority: messages someone wrote first, oldest first; then reasons
about a task, fewest columns left first, then oldest; then the rest (no task, or a task gone), oldest first. `status`
lists tasks and waits closest to Done first, the same way."""

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TypeVar

from naas_abi_core.services.work.coordinators.domain.models import Reason
from naas_abi_core.services.work.coordinators.progress_ports import TaskProgress

log = logging.getLogger(__name__)
T = TypeVar("T")


async def read_left(
    progress: TaskProgress | None, task_ids: set[int], instead: str
) -> dict[int, int]:
    """Each task's columns left, or none known without `progress`, without tasks, or when the read fails, which is
    logged saying what happens `instead`: the callers order by what they get, so a failure costs only the order."""
    if progress is None or not task_ids:
        return {}
    try:
        return await progress.columns_left(task_ids)
    except Exception:
        log.exception("how close tasks are to Done wasn't read: %s", instead)
        return {}


def columns_left(columns: Sequence[tuple[str, bool]], stage: str) -> int | None:
    """`columns`: a workflow's column ids in order, each with whether it is final. The final column is the first final one
    from the task's own on (the last column when none is final); a task past every final one has 0 left. None for a
    column the workflow doesn't have."""
    ids = [column_id for column_id, _ in columns]
    if stage not in ids:
        return None
    here = ids.index(stage)
    finals = [i for i, (_, final) in enumerate(columns) if final] or [len(columns) - 1]
    end = next((i for i in finals if i >= here), here)
    return end - here


def next_reason(pending: Sequence[Reason], left: Mapping[int, int]) -> Reason:
    """The one to go in next among `pending` (oldest first, never empty), `left` giving each task's columns left."""

    def rank(item: tuple[int, Reason]) -> tuple[int, int, int]:
        index, reason = item
        if reason.message:
            return 0, 0, index
        if reason.task_id is not None and reason.task_id in left:
            return 1, left[reason.task_id], index
        return 2, 0, index

    return min(enumerate(pending), key=rank)[1]


def closest_first(
    items: Iterable[T], task_of: Callable[[T], int | None], left: Mapping[int, int]
) -> list[T]:
    """`items` closest to Done first, those of no task (or one `left` leaves out) last, in their order among ties."""

    def rank(item: T) -> tuple[int, int]:
        task_id = task_of(item)
        return (0, left[task_id]) if task_id is not None and task_id in left else (1, 0)

    return sorted(items, key=rank)
