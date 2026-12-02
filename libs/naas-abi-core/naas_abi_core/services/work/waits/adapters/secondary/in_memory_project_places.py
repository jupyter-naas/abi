from collections.abc import Iterable

from naas_abi_core.services.work.waits.domain.models import ProjectPlace


class InMemoryProjectPlaces:
    def __init__(self, places: Iterable[ProjectPlace] = ()) -> None:
        self.places = list(places)

    async def projects(self) -> list[ProjectPlace]:
        return sorted(self.places, key=lambda place: place.id)
