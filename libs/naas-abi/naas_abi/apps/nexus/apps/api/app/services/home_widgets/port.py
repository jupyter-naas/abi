"""Ports of the Home widgets: where a workspace's layout is kept, and which features a
person may use in a workspace."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class InvalidLayout(ValueError):
    """A layout, a widget or its config was refused; the message says why."""


@dataclass(frozen=True)
class HomeWidget:
    id: str
    type: str
    size: str = "small"
    config: dict[str, Any] = field(default_factory=dict)
    # Its cell on the desk grid (column, row), chosen by dragging it; None: the web app
    # places it in the first free cell.
    x: int | None = None
    y: int | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "type": self.type,
            "size": self.size,
            "config": self.config,
        }
        if self.x is not None and self.y is not None:
            out["x"], out["y"] = self.x, self.y
        return out


class HomeWidgetsStorePort(ABC):
    @abstractmethod
    async def get(self, workspace_id: str) -> list[dict[str, Any]] | None:
        """The stored layout, as written; None when the workspace has none."""

    @abstractmethod
    async def put(self, workspace_id: str, layout: list[dict[str, Any]], *, by: str | None) -> None:
        """Replace the workspace's layout."""


class FeatureAccessPort(ABC):
    @abstractmethod
    async def usable_features(self, user: Any, workspace_id: str) -> set[str]:
        """The features ``user`` may use in the workspace (``nexus:UseFeature``)."""
