from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.tenant.port import (
    PlatformColors,
    PlatformColorsStorePort,
)


class InMemoryPlatformColorsStore(PlatformColorsStorePort):
    """For tests and local runs without a database. ``saved`` lists each save, with who."""

    def __init__(self) -> None:
        self._colors = PlatformColors()
        self.saved: list[tuple[PlatformColors, str | None]] = []

    async def get(self) -> PlatformColors:
        return self._colors

    async def save(self, colors: PlatformColors, *, user_id: str | None) -> None:
        self._colors = colors
        self.saved.append((colors, user_id))

    async def reset(self) -> None:
        self._colors = PlatformColors()
