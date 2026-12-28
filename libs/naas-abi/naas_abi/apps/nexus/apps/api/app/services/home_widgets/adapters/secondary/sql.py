"""Layouts in Nexus's ``workspace_home_widgets`` table (migration 0083)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.models import WorkspaceHomeWidgetsModel
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.port import HomeWidgetsStorePort
from sqlalchemy import delete, insert, select

_T = WorkspaceHomeWidgetsModel.__table__


class SqlHomeWidgetsStore(HomeWidgetsStorePort):
    def __init__(self, engine: Callable[[], Any]) -> None:
        # A callable: the app's AsyncEngine is created lazily at startup.
        self._engine = engine

    async def get(self, workspace_id: str) -> list[dict[str, Any]] | None:
        async with self._engine().connect() as conn:
            row = (
                await conn.execute(select(_T.c.layout).where(_T.c.workspace_id == workspace_id))
            ).first()
        if row is None:
            return None
        try:
            layout = json.loads(row.layout or "[]")
        except ValueError:
            return []
        return layout if isinstance(layout, list) else []

    async def put(self, workspace_id: str, layout: list[dict[str, Any]], *, by: str | None) -> None:
        # Delete then insert in one transaction: the same on PostgreSQL and SQLite.
        async with self._engine().begin() as conn:
            await conn.execute(delete(_T).where(_T.c.workspace_id == workspace_id))
            await conn.execute(
                insert(_T).values(
                    workspace_id=workspace_id,
                    layout=json.dumps(layout),
                    updated_at=datetime.now(UTC).replace(tzinfo=None),
                    updated_by=by,
                )
            )
