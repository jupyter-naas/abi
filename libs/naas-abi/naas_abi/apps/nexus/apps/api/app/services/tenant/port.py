"""Secondary port: the platform's colors a platform admin set (Platform Settings › General).

What is stored takes over the configuration's ``tenant.primary_color`` and
``tenant.accent_color``; a color not stored (None) is the configuration's.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class PlatformColors:
    """The platform's own colors, each ``#rrggbb`` or None for the configuration's."""

    primary_color: str | None = None
    accent_color: str | None = None

    @property
    def customized(self) -> bool:
        return self.primary_color is not None or self.accent_color is not None


class PlatformColorsStorePort(ABC):
    @abstractmethod
    async def get(self) -> PlatformColors:
        """The stored colors; ``PlatformColors()`` when none is stored."""

    @abstractmethod
    async def save(self, colors: PlatformColors, *, user_id: str | None) -> None:
        """Replace the stored colors."""

    @abstractmethod
    async def reset(self) -> None:
        """Forget the stored colors: the configuration's apply again."""
