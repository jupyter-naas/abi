import asyncio

from naas_abi_core.services.work.workflows.domain.models import PlacedSchedule


class InMemorySchedulePlaces:
    def __init__(self, schedules: tuple[PlacedSchedule, ...] = ()) -> None:
        self.placed = list(schedules)
        self.lock = asyncio.Lock()

    async def schedules(self) -> list[PlacedSchedule]:
        return list(self.placed)

    def still(self) -> asyncio.Lock:
        return self.lock
