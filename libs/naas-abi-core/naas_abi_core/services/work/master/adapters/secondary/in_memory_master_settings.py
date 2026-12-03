from naas_abi_core.services.work.master.domain.models import MasterSettings


class InMemoryMasterSettings:
    def __init__(self, settings: MasterSettings | None = None) -> None:
        self._settings = settings or MasterSettings()

    async def get(self) -> MasterSettings:
        return self._settings

    async def save(self, settings: MasterSettings) -> None:
        self._settings = settings
