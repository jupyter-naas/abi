"""Where the schedules make their tasks, read from the schedules domain."""

from contextlib import AbstractAsyncContextManager

from naas_abi_core.services.work.schedules.domain.schedules import Schedules
from naas_abi_core.services.work.workflows.domain.models import PlacedSchedule


class SchedulesSchedulePlaces:
    def __init__(self, schedules: Schedules) -> None:
        self._schedules = schedules

    async def schedules(self) -> list[PlacedSchedule]:
        # A stored schedule's template is checked: its workflow and start column are filled in.
        return [
            PlacedSchedule(s.id, s.template.title, workflow_id, stage)
            for s in await self._schedules.schedules()
            if (workflow_id := s.template.workflow_id) is not None
            and (stage := s.template.stage) is not None
        ]

    def still(self) -> AbstractAsyncContextManager[None]:
        return self._schedules.still()
