"""The items kept open, in memory: tests, and a host with no document store."""

from naas_abi_core.services.work.needs_you.domain.models import Item


class InMemoryNeedsYouStore:
    def __init__(self) -> None:
        self._items: dict[str, Item] = {}
        self._number = 0

    async def all(self) -> list[Item]:
        return sorted(self._items.values(), key=lambda item: item.ref)

    async def save(self, item: Item) -> None:
        self._items[item.ref] = item

    async def remove(self, ref: str) -> None:
        self._items.pop(ref, None)

    async def next_number(self) -> int:
        self._number += 1
        return self._number
