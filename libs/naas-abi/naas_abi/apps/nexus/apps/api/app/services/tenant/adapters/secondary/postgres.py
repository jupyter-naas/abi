"""``PlatformColorsStorePort`` on Nexus's ``platform_settings`` table (migration 0082).

``platform_settings`` holds the platform's own settings, one JSON document per key, as
``maps_settings`` holds a workspace's: the colors are the ``colors`` row,
``{"primary_color": ..., "accent_color": ...}``. Reset deletes the row.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
from naas_abi.apps.nexus.apps.api.app.models import PlatformSettingModel
from naas_abi.apps.nexus.apps.api.app.services.tenant.port import (
    PlatformColors,
    PlatformColorsStorePort,
)

logger = logging.getLogger(__name__)

COLORS_KEY = "colors"


def _color(document: dict[str, Any], name: str) -> str | None:
    value = document.get(name)
    return value if isinstance(value, str) and value else None


class PostgresPlatformColorsStore(PlatformColorsStorePort):
    def __init__(self, session_factory: Any = None) -> None:
        # Read at each call: tests hand their own factory, the app its AsyncSessionLocal.
        self._session_factory = session_factory

    def _session(self) -> Any:
        return (self._session_factory or AsyncSessionLocal)()

    async def get(self) -> PlatformColors:
        async with self._session() as db:
            row = await db.get(PlatformSettingModel, COLORS_KEY)
            raw = None if row is None else str(row.value)
        if raw is None:
            return PlatformColors()
        try:
            document = json.loads(raw)
        except ValueError:
            logger.warning("platform_settings.colors is not JSON: the configuration's apply")
            return PlatformColors()
        if not isinstance(document, dict):
            return PlatformColors()
        return PlatformColors(_color(document, "primary_color"), _color(document, "accent_color"))

    async def save(self, colors: PlatformColors, *, user_id: str | None) -> None:
        document = json.dumps(
            {"primary_color": colors.primary_color, "accent_color": colors.accent_color}
        )
        async with self._session() as db:
            row = await db.get(PlatformSettingModel, COLORS_KEY)
            if row is None:
                db.add(PlatformSettingModel(key=COLORS_KEY, value=document, updated_by=user_id))
            else:
                row.value = document  # type: ignore[assignment]
                row.updated_by = user_id  # type: ignore[assignment]
            await db.commit()

    async def reset(self) -> None:
        async with self._session() as db:
            row = await db.get(PlatformSettingModel, COLORS_KEY)
            if row is not None:
                await db.delete(row)
            await db.commit()
