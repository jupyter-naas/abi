"""The inbox in memory (tests): what each person's open items are, by key, as the notification service keeps them. A
key opens once: a `notify` of a closed key changes nothing, and one of an open key updates its text and adds its new
recipients (no one loses it: only `close` takes it from all). `failing` makes each call fail (False), as the real
adapter does when the service fails."""

import dataclasses

from naas_abi_core.services.work.needs_you.domain.models import Item


class InMemoryNotifications:
    def __init__(self) -> None:
        self.items: dict[str, Item] = {}  # open, by key
        self.closed: set[str] = set()
        self.sent: list[tuple[str, str]] = []  # ("notify" | "close", key), in order
        self.failing = False

    async def notify(self, item: Item) -> bool:
        if self.failing:
            return False
        self.sent.append(("notify", item.key))
        if item.key not in self.closed:
            had = self.items.get(item.key)
            if had is not None:
                item = dataclasses.replace(
                    item,
                    recipients=tuple(sorted({*had.recipients, *item.recipients})),
                )
            self.items[item.key] = item
        return True

    async def close(self, key: str) -> bool:
        if self.failing:
            return False
        self.sent.append(("close", key))
        if self.items.pop(key, None) is not None:
            self.closed.add(key)
        return True

    def of(self, person: str) -> list[Item]:
        """The items open in a person's inbox."""
        return [item for item in self.items.values() if person in item.recipients]
