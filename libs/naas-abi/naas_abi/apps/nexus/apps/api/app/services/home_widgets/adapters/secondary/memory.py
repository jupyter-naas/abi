"""Layouts in memory (tests)."""

from __future__ import annotations

import copy
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.home_widgets.port import (
    FeatureAccessPort,
    HomeWidgetsStorePort,
)


class InMemoryHomeWidgetsStore(HomeWidgetsStorePort):
    def __init__(self) -> None:
        self.layouts: dict[str, list[dict[str, Any]]] = {}
        self.by: dict[str, str | None] = {}

    async def get(self, workspace_id: str) -> list[dict[str, Any]] | None:
        layout = self.layouts.get(workspace_id)
        return copy.deepcopy(layout) if layout is not None else None

    async def put(self, workspace_id: str, layout: list[dict[str, Any]], *, by: str | None) -> None:
        self.layouts[workspace_id] = copy.deepcopy(layout)
        self.by[workspace_id] = by


class FixedFeatures(FeatureAccessPort):
    """Each user's features, as given."""

    def __init__(self, features: dict[str, set[str]]) -> None:
        self.features = features

    async def usable_features(self, user: Any, workspace_id: str) -> set[str]:
        return set(self.features.get(getattr(user, "id", user), set()))
