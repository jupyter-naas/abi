"""The workspace's changes in Nexus's ``workspace_activity`` table (migrations 0075, 0076)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.models import UserModel, WorkspaceActivityModel
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import (
    ActivityEntry,
    ActivityStorePort,
)
from sqlalchemy import and_, func, insert, or_, select, update

_T = WorkspaceActivityModel.__table__
_U = UserModel.__table__


def _naive(value: Any) -> datetime:
    """Rows are written as naive UTC; SQLite may hand them back as strings."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=None) if value.tzinfo else value


def _entry(row: Any) -> ActivityEntry:
    return ActivityEntry(
        id=row.id,
        workspace_id=row.workspace_id,
        actor_id=row.actor_id,
        action=row.action,
        resource_type=row.resource_type,
        resource_id=row.resource_id,
        summary=row.summary or "",
        created_at=_naive(row.created_at),
        actor_name=getattr(row, "actor_name", None) or "",
        label=row.resource_label or "",
    )


class SqlActivityStore(ActivityStorePort):
    def __init__(self, engine: Callable[[], Any]) -> None:
        # A callable: the app's AsyncEngine is created lazily at startup.
        self._engine = engine

    async def append(self, entry: ActivityEntry) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(
                insert(_T).values(
                    id=entry.id,
                    workspace_id=entry.workspace_id,
                    actor_id=entry.actor_id,
                    action=entry.action,
                    resource_type=entry.resource_type,
                    resource_id=entry.resource_id,
                    summary=entry.summary,
                    resource_label=entry.label,
                    created_at=entry.created_at,
                )
            )

    async def latest(
        self, workspace_id: str, resource_type: str, resource_id: str
    ) -> ActivityEntry | None:
        query = (
            select(_T)
            .where(
                _T.c.workspace_id == workspace_id,
                _T.c.resource_type == resource_type,
                _T.c.resource_id == resource_id,
            )
            .order_by(_T.c.created_at.desc(), _T.c.id.desc())
            .limit(1)
        )
        async with self._engine().connect() as conn:
            row = (await conn.execute(query)).first()
        return _entry(row) if row is not None else None

    async def touch(self, entry_id: str, *, summary: str, label: str, at: datetime) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(
                update(_T)
                .where(_T.c.id == entry_id)
                .values(summary=summary, resource_label=label, created_at=at)
            )

    async def page(
        self,
        workspace_id: str,
        *,
        resource_type: str | None = None,
        resource_id: str | None = None,
        before: tuple[datetime, str] | None = None,
        limit: int = 50,
    ) -> list[ActivityEntry]:
        actor_name = func.coalesce(_U.c.name, _U.c.email).label("actor_name")
        query = select(_T, actor_name).select_from(_T.outerjoin(_U, _U.c.id == _T.c.actor_id))
        query = query.where(_T.c.workspace_id == workspace_id)
        if resource_type is not None:
            query = query.where(_T.c.resource_type == resource_type)
        if resource_id is not None:
            query = query.where(_T.c.resource_id == resource_id)
        if before is not None:
            at, entry_id = before
            query = query.where(
                or_(_T.c.created_at < at, and_(_T.c.created_at == at, _T.c.id < entry_id))
            )
        query = query.order_by(_T.c.created_at.desc(), _T.c.id.desc()).limit(limit)
        async with self._engine().connect() as conn:
            rows = (await conn.execute(query)).all()
        return [_entry(row) for row in rows]
