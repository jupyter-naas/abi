"""A workspace's Home widgets: read by its members, each seeing the widgets of the
features they may use; replaced by its admins (the route's guard), who never drop
the widgets they cannot see."""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.home_widgets.catalog import (
    MAX_WIDGETS,
    parse_layout,
    parse_widget,
    usable,
)
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.port import (
    FeatureAccessPort,
    HomeWidget,
    HomeWidgetsStorePort,
    InvalidLayout,
)


class HomeWidgetsService:
    def __init__(self, store: HomeWidgetsStorePort, features: FeatureAccessPort) -> None:
        self.store = store
        self.features = features

    async def _stored(self, workspace_id: str) -> list[HomeWidget]:
        """What is stored, skipping a widget an older or newer version wrote that this
        one cannot read (it is not shown, and a save keeps it out)."""
        widgets: list[HomeWidget] = []
        for raw in await self.store.get(workspace_id) or []:
            try:
                widgets.append(parse_widget(raw))
            except InvalidLayout:
                continue
        return widgets

    async def read(self, user: Any, workspace_id: str) -> list[HomeWidget]:
        features = await self.features.usable_features(user, workspace_id)
        return [w for w in await self._stored(workspace_id) if usable(w, features)]

    async def replace(self, user: Any, workspace_id: str, raw: Any) -> list[HomeWidget]:
        """Save ``raw`` as the layout. A widget of a feature the caller may not use
        is refused; those already there stay, after the new ones."""
        features = await self.features.usable_features(user, workspace_id)
        widgets = parse_layout(raw)
        refused = [w.type for w in widgets if not usable(w, features)]
        if refused:
            raise InvalidLayout(f"You cannot add a {refused[0]} widget in this workspace")
        ids = {w.id for w in widgets}
        hidden = [
            w
            for w in await self._stored(workspace_id)
            if not usable(w, features) and w.id not in ids
        ]
        if len(widgets) + len(hidden) > MAX_WIDGETS:
            raise InvalidLayout(f"A Home desk holds at most {MAX_WIDGETS} widgets")
        user_id = getattr(user, "id", None)
        await self.store.put(workspace_id, [w.as_dict() for w in [*widgets, *hidden]], by=user_id)
        return widgets
