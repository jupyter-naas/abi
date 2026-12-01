from naas_abi_core.services.work.workflows.domain.models import SeedData


class InMemorySeedSource:
    def __init__(self, data: SeedData = SeedData()) -> None:
        self._data = data

    async def seed_data(self) -> SeedData:
        return self._data
