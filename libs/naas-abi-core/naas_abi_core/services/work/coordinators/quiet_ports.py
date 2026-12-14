"""Port of the tasks a quiet project's coordinator may suggest, the API's alone: adapters in `adapters/`,
shared tests in `adapters/contracts/quiet_tasks_contract.py`."""

from collections.abc import Iterable
from typing import Protocol, runtime_checkable

from naas_abi_core.services.work.coordinators.domain.quiet_models import QuietTask


@runtime_checkable
class QuietTasks(Protocol):
    """The board's tasks, as picking a quiet project's next task reads them."""

    async def tasks(self, project_ids: Iterable[int]) -> dict[int, list[QuietTask]]:
        """Each project's tasks on the board (archived ones aren't), in the board's order: column by column, and in each
        column the order people gave them, by project id. Each holds its owner (`owner_id`). A project without tasks is left out."""
        ...
