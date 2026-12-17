import dataclasses

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    Kind,
    Place,
)


class InMemoryCoordinatorPlaces:
    """Places given as they are: each person's coordinator of one has it with its own key."""

    def __init__(self, *places: Place, organisation: str = "o1") -> None:
        self.places_by_key = {p.key.scope: p for p in places}
        self._organisation = organisation

    @property
    def organisation_id(self) -> str:
        return self._organisation

    async def place(self, key: CoordinatorKey) -> Place:
        if key.scope not in self.places_by_key:
            raise LookupError(key)
        return dataclasses.replace(self.places_by_key[key.scope], key=key)

    async def places(self, person: str) -> list[Place]:
        listed = sorted(self.places_by_key.values(), key=lambda p: p.key.order)
        # As the catalog's: the organisation's instructions only in its own place.
        return [
            dataclasses.replace(
                p,
                key=p.key.of(person),
                instructions="" if p.key.kind is Kind.ORGANISATION else p.instructions,
            )
            for p in listed
        ]
