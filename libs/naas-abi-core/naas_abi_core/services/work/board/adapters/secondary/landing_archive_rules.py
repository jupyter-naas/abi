"""How the board reads landings, from the runs domain, to decide what may be archived."""

from collections.abc import Callable

from naas_abi_core.services.work.board.adapters.secondary.archive_refusals import (
    LANDING_RUNNING,
    LANDING_STARTING,
    WORK_DISCARDING,
)
from naas_abi_core.services.work.runs.domain.landing import LandingService
from naas_abi_core.services.work.runs.domain.models import (
    NO_REPOSITORY,
    LandingStatus,
)


class LandingArchiveRules:
    def __init__(self, landings: Callable[[], LandingService]) -> None:
        """`landings` gives the landing service when asked: it reads the board, so the board is built first."""
        self._landings = landings

    async def refusal(self, task_id: int) -> str | None:
        landing = await self._landings().landing(task_id)
        if landing is not None and landing.status is LandingStatus.LANDING:
            return LANDING_RUNNING
        if landing is not None and landing.status is LandingStatus.DISCARDING:
            return WORK_DISCARDING
        # Entered Done a moment ago: its landing isn't recorded yet, but it will land.
        return LANDING_STARTING if self._landings().landing_starting(task_id) else None

    async def auto_archivable(self, task_id: int) -> bool:
        if not await self.finished(task_id):
            return False
        landing = await self._landings().landing(task_id)
        # With no repository, the only copy of the work is in its sandbox and files: a person archives it.
        return landing is None or landing.nothing != NO_REPOSITORY

    async def finished(self, task_id: int) -> bool:
        if self._landings().landing_starting(task_id):
            return False
        landing = await self._landings().landing(task_id)
        if landing is not None:
            # Work kept with landing off waits for you; once discarded, nothing is left.
            return landing.status in (LandingStatus.LANDED, LandingStatus.DISCARDED)
        return await self._landings().nothing_to_land(task_id)
