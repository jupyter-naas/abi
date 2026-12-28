"""Announcements: what one holds, where it is shown, and the ports the service depends on."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any


class Level(StrEnum):
    PLATFORM = "platform"
    ORGANIZATION = "organization"
    WORKSPACE = "workspace"


class Kind(StrEnum):
    INFO = "info"
    WARNING = "warning"
    # Cannot be closed: it stays until it ends or is withdrawn.
    CRITICAL = "critical"


class State(StrEnum):
    """What the administrator did. "Scheduled" and "ended" follow from the dates (``Phase``)."""

    DRAFT = "draft"
    PUBLISHED = "published"
    WITHDRAWN = "withdrawn"


class Phase(StrEnum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    LIVE = "live"
    ENDED = "ended"
    WITHDRAWN = "withdrawn"


@dataclass(frozen=True)
class Place:
    """Where an announcement is written and shown: the platform, an organization or a workspace."""

    level: Level
    # The organization's or the workspace's id; None for the platform.
    id: str | None = None


PLATFORM = Place(Level.PLATFORM)


@dataclass(frozen=True)
class Content:
    """What an administrator writes. Datetimes are naive UTC."""

    kind: Kind
    title: str
    message: str
    # None: from its publication.
    starts_at: datetime | None
    ends_at: datetime


@dataclass(frozen=True)
class Announcement:
    id: str
    place: Place
    content: Content
    state: State
    # Raised when what people read changes after publication: a closed banner shows again.
    revision: int
    published_at: datetime | None
    created_by: str | None
    created_at: datetime
    updated_at: datetime
    # The author's name as the account has it now; None when the account is gone.
    author: str | None = None

    @property
    def shown_from(self) -> datetime | None:
        """When it starts to show; None while it was never published."""
        if self.published_at is None:
            return None
        return max(self.content.starts_at or self.published_at, self.published_at)

    def phase(self, now: datetime) -> Phase:
        if self.state is State.DRAFT:
            return Phase.DRAFT
        if self.state is State.WITHDRAWN:
            return Phase.WITHDRAWN
        if now >= self.content.ends_at:
            return Phase.ENDED
        start = self.shown_from
        return Phase.LIVE if start is not None and now >= start else Phase.SCHEDULED


class InvalidAnnouncement(ValueError):
    """The content or the change was refused; the message says why."""


class AnnouncementNotFound(LookupError):
    """No such announcement here, or not one the caller may see."""


class AnnouncementsStorePort(ABC):
    @abstractmethod
    async def add(self, announcement: Announcement) -> None:
        """Keep a new announcement."""

    @abstractmethod
    async def save(self, announcement: Announcement) -> None:
        """Replace the announcement of the same id."""

    @abstractmethod
    async def delete(self, announcement_id: str) -> None:
        """Remove a draft: nobody saw it, so nobody closed it."""

    @abstractmethod
    async def get(self, announcement_id: str) -> Announcement | None:
        """One announcement, with its author's name."""

    @abstractmethod
    async def of_place(self, place: Place) -> list[Announcement]:
        """Every announcement written at a place, the newest first."""

    @abstractmethod
    async def published(self, places: Sequence[Place], now: datetime) -> list[Announcement]:
        """Those published at any of the places that have not ended at ``now``."""

    @abstractmethod
    async def close(self, announcement_id: str, user_id: str, revision: int) -> None:
        """Remember that the person closed this revision."""

    @abstractmethod
    async def closed_by(self, user_id: str, announcement_ids: Sequence[str]) -> dict[str, int]:
        """The last revision the person closed, by announcement."""


class AudiencePort(ABC):
    @abstractmethod
    async def sees(self, user: Any, place: Place) -> bool:
        """Whether the person is among those an announcement at ``place`` is for."""

    @abstractmethod
    async def organization_of(self, workspace_id: str) -> str | None:
        """The organization the workspace belongs to; None for none."""
