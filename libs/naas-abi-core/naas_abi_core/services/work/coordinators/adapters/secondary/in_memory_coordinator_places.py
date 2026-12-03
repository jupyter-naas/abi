import dataclasses

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    Kind,
    Place,
    organisation_key,
)


class InMemoryCoordinatorPlaces:
    def __init__(self, *places: Place, organisation: str = "o1") -> None:
        self.places_by_key = {p.key: p for p in places}
        self._organisation = organisation_key(organisation)

    @property
    def organisation(self) -> CoordinatorKey:
        return self._organisation

    async def place(self, key: CoordinatorKey) -> Place:
        if key not in self.places_by_key:
            raise LookupError(key)
        return self.places_by_key[key]

    async def places(self) -> list[Place]:
        listed = sorted(self.places_by_key.values(), key=lambda p: p.key.order)
        # As the catalog's: the organisation's instructions only in its own place.
        return [
            dataclasses.replace(p, instructions="")
            if p.key.kind is Kind.ORGANISATION
            else p
            for p in listed
        ]
