"""Port of how close tasks are to Done, the API's alone: adapters in `adapters/`, shared tests in
`adapters/contracts/task_progress_contract.py`."""

from collections.abc import Iterable
from typing import Protocol, runtime_checkable


@runtime_checkable
class TaskProgress(Protocol):
    """Where tasks stand on their way to Done: what orders a coordinator's wakes and its `status`."""

    async def columns_left(self, task_ids: Iterable[int]) -> dict[int, int]:
        """Each task's columns from its own to its workflow's final column, in the workflow's column order (0 in the final
        column), read now, by id. A task gone or archived is left out."""
        ...
