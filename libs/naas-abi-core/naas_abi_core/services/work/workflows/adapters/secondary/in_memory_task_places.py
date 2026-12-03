import asyncio

from naas_abi_core.services.work.workflows.domain.models import PlacedTask


class InMemoryTaskPlaces:
    def __init__(self, tasks: tuple[PlacedTask, ...] = ()) -> None:
        self.placed = list(tasks)
        self.lock = asyncio.Lock()

    async def tasks(self) -> list[PlacedTask]:
        return list(self.placed)

    def still(self) -> asyncio.Lock:
        return self.lock
