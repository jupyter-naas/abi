"""How the board's `task.land` reaches the runs domain, which lands branches."""

from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    InvalidTask,
    TaskNotFound,
)
from naas_abi_core.services.work.runs.domain.landing import LandingService
from naas_abi_core.services.work.runs.domain.models import RunRefused


class RunsLandings:
    def __init__(self, landings: LandingService) -> None:
        self._landings = landings

    async def land(self, task_id: int, agent: AgentLink) -> None:
        try:
            await self._landings.land(task_id, by=agent.session_id)
        except RunRefused as refusal:
            raise InvalidTask(str(refusal)) from refusal
        except LookupError as missing:
            raise TaskNotFound(task_id) from missing
