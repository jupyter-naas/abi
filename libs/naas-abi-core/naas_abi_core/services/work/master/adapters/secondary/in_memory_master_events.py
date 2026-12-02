from naas_abi_core.services.work.master.domain.models import MasterEvent


class InMemoryMasterEvents:
    """Keeps what it is told, in order. The coordinators' join adapter tells its coordinator."""

    def __init__(self) -> None:
        self.events: list[MasterEvent] = []

    async def told(self, event: MasterEvent) -> None:
        self.events.append(event)
