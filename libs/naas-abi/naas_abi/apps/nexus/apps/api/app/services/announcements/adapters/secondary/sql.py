"""Announcements in Nexus's ``announcements`` and ``announcement_closings`` tables
(migration 0093)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.models import (
    AnnouncementClosingModel,
    AnnouncementModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.announcements.port import (
    Announcement,
    AnnouncementsStorePort,
    Content,
    Kind,
    Level,
    Place,
    State,
)
from sqlalchemy import and_, delete, insert, or_, select, update

_T = AnnouncementModel.__table__
_C = AnnouncementClosingModel.__table__
_U = UserModel.__table__
_W = WorkspaceModel.__table__


def _at(place: Place) -> Any:
    if place.level is Level.WORKSPACE:
        return _T.c.workspace_id == place.id
    if place.level is Level.ORGANIZATION:
        return _T.c.organization_id == place.id
    return and_(_T.c.workspace_id.is_(None), _T.c.organization_id.is_(None))


def _values(announcement: Announcement) -> dict[str, Any]:
    content, place = announcement.content, announcement.place
    return {
        "organization_id": place.id if place.level is Level.ORGANIZATION else None,
        "workspace_id": place.id if place.level is Level.WORKSPACE else None,
        "kind": content.kind.value,
        "title": content.title,
        "message": content.message,
        "starts_at": content.starts_at,
        "ends_at": content.ends_at,
        "state": announcement.state.value,
        "revision": announcement.revision,
        "published_at": announcement.published_at,
        "created_by": announcement.created_by,
        "created_at": announcement.created_at,
        "updated_at": announcement.updated_at,
    }


def _place(row: Any) -> Place:
    if row.workspace_id is not None:
        return Place(Level.WORKSPACE, row.workspace_id)
    if row.organization_id is not None:
        return Place(Level.ORGANIZATION, row.organization_id)
    return Place(Level.PLATFORM)


def _announcement(row: Any) -> Announcement:
    return Announcement(
        id=row.id,
        place=_place(row),
        content=Content(
            kind=Kind(row.kind),
            title=row.title,
            message=row.message,
            starts_at=row.starts_at,
            ends_at=row.ends_at,
        ),
        state=State(row.state),
        revision=row.revision,
        published_at=row.published_at,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        author=row.author,
    )


def _select() -> Any:
    return select(_T, _U.c.name.label("author")).select_from(
        _T.outerjoin(_U, _U.c.id == _T.c.created_by)
    )


class SqlAnnouncementsStore(AnnouncementsStorePort):
    def __init__(self, engine: Callable[[], Any]) -> None:
        # A callable: the app's AsyncEngine is created lazily at startup.
        self._engine = engine

    async def _read(self, query: Any) -> list[Announcement]:
        async with self._engine().connect() as conn:
            return [_announcement(row) for row in (await conn.execute(query)).all()]

    async def add(self, announcement: Announcement) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(insert(_T).values(id=announcement.id, **_values(announcement)))

    async def save(self, announcement: Announcement) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(
                update(_T).where(_T.c.id == announcement.id).values(**_values(announcement))
            )

    async def delete(self, announcement_id: str) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(delete(_C).where(_C.c.announcement_id == announcement_id))
            await conn.execute(delete(_T).where(_T.c.id == announcement_id))

    async def get(self, announcement_id: str) -> Announcement | None:
        found = await self._read(_select().where(_T.c.id == announcement_id))
        return found[0] if found else None

    async def of_place(self, place: Place) -> list[Announcement]:
        return await self._read(
            _select().where(_at(place)).order_by(_T.c.created_at.desc(), _T.c.id)
        )

    async def published(self, places: Sequence[Place], now: datetime) -> list[Announcement]:
        if not places:
            return []
        return await self._read(
            _select().where(
                _T.c.state == State.PUBLISHED.value,
                _T.c.ends_at > now,
                or_(*[_at(place) for place in places]),
            )
        )

    async def close(self, announcement_id: str, user_id: str, revision: int) -> None:
        mine = and_(_C.c.announcement_id == announcement_id, _C.c.user_id == user_id)
        # Delete then insert in one transaction: the same on PostgreSQL and SQLite.
        async with self._engine().begin() as conn:
            before = (await conn.execute(select(_C.c.revision).where(mine))).scalar()
            await conn.execute(delete(_C).where(mine))
            await conn.execute(
                insert(_C).values(
                    announcement_id=announcement_id,
                    user_id=user_id,
                    revision=max(revision, before or 0),
                )
            )

    async def closed_by(self, user_id: str, announcement_ids: Sequence[str]) -> dict[str, int]:
        if not announcement_ids:
            return {}
        query = select(_C.c.announcement_id, _C.c.revision).where(
            _C.c.user_id == user_id, _C.c.announcement_id.in_(list(announcement_ids))
        )
        async with self._engine().connect() as conn:
            return {row.announcement_id: row.revision for row in (await conn.execute(query)).all()}

    async def workspaces_of(self, organization_id: str) -> list[str]:
        """The ids of the organization's workspaces (``IamAudience``)."""
        async with self._engine().connect() as connection:
            rows = await connection.execute(
                select(_W.c.id).where(_W.c.organization_id == organization_id)
            )
            return list(rows.scalars())
