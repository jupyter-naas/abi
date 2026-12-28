"""Announcements in memory (tests)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.announcements.port import (
    PLATFORM,
    Announcement,
    AnnouncementsStorePort,
    AudiencePort,
    Place,
    State,
)


class InMemoryAnnouncementsStore(AnnouncementsStorePort):
    def __init__(self) -> None:
        self.rows: dict[str, Announcement] = {}
        self.closed: dict[tuple[str, str], int] = {}

    async def add(self, announcement: Announcement) -> None:
        self.rows[announcement.id] = announcement

    async def save(self, announcement: Announcement) -> None:
        self.rows[announcement.id] = announcement

    async def delete(self, announcement_id: str) -> None:
        self.rows.pop(announcement_id, None)
        self.closed = {k: v for k, v in self.closed.items() if k[0] != announcement_id}

    async def get(self, announcement_id: str) -> Announcement | None:
        return self.rows.get(announcement_id)

    async def of_place(self, place: Place) -> list[Announcement]:
        return [a for a in reversed(self.rows.values()) if a.place == place]

    async def published(self, places: Sequence[Place], now: datetime) -> list[Announcement]:
        return [
            a
            for a in self.rows.values()
            if a.place in places and a.state is State.PUBLISHED and a.content.ends_at > now
        ]

    async def close(self, announcement_id: str, user_id: str, revision: int) -> None:
        key = (announcement_id, user_id)
        self.closed[key] = max(revision, self.closed.get(key, 0))

    async def closed_by(self, user_id: str, announcement_ids: Sequence[str]) -> dict[str, int]:
        return {
            a: revision
            for (a, user), revision in self.closed.items()
            if user == user_id and a in announcement_ids
        }


class FixedAudience(AudiencePort):
    """Who belongs where, as given."""

    def __init__(self, people: dict[Place, set[str]], organizations: dict[str, str]) -> None:
        self.people = people
        self.organizations = organizations

    async def sees(self, user: Any, place: Place) -> bool:
        return place == PLATFORM or user.id in self.people.get(place, set())

    async def organization_of(self, workspace_id: str) -> str | None:
        return self.organizations.get(workspace_id)
