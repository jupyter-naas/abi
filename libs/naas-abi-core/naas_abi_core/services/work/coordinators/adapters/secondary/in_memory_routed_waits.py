import dataclasses
from datetime import UTC

from naas_abi_core.services.work.coordinators.domain.models import RoutedWait


class InMemoryRoutedWaits:
    def __init__(self) -> None:
        self._kept: dict[str, RoutedWait] = {}

    async def all(self) -> list[RoutedWait]:
        return [self._kept[wait_id] for wait_id in sorted(self._kept)]

    async def save(self, routed: RoutedWait) -> None:
        self._kept[routed.wait_id] = dataclasses.replace(
            routed, began=routed.began.astimezone(UTC), at=routed.at.astimezone(UTC)
        )

    async def remove(self, wait_ids: list[str]) -> None:
        for wait_id in wait_ids:
            self._kept.pop(wait_id, None)
