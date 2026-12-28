"""Announcements: written by the administrators of a place (the routes' guards), shown as a
banner to the people of that place (``AudiencePort``) between their dates."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.services.announcements.port import (
    PLATFORM,
    Announcement,
    AnnouncementNotFound,
    AnnouncementsStorePort,
    AudiencePort,
    Content,
    InvalidAnnouncement,
    Kind,
    Level,
    Phase,
    Place,
    State,
)

MAX_TITLE = 120
MAX_MESSAGE = 1000
# The most severe first.
_ORDER = {Kind.CRITICAL: 0, Kind.WARNING: 1, Kind.INFO: 2}


def utc_now() -> datetime:
    """Now, naive UTC, as the database keeps it."""
    return datetime.now(UTC).replace(tzinfo=None)


def _checked(content: Content) -> Content:
    title = " ".join(content.title.split())
    message = content.message.strip()
    if not title:
        raise InvalidAnnouncement("An announcement needs a title")
    if len(title) > MAX_TITLE:
        raise InvalidAnnouncement(f"A title holds at most {MAX_TITLE} characters")
    if len(message) > MAX_MESSAGE:
        raise InvalidAnnouncement(f"A message holds at most {MAX_MESSAGE} characters")
    if content.starts_at is not None and content.ends_at <= content.starts_at:
        raise InvalidAnnouncement("An announcement ends after it starts")
    return replace(content, title=title, message=message)


class AnnouncementsService:
    def __init__(
        self,
        store: AnnouncementsStorePort,
        audience: AudiencePort,
        *,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.store = store
        self.audience = audience
        self.now = now

    # -- the settings page ---------------------------------------------------

    async def list(self, place: Place) -> list[Announcement]:
        return await self.store.of_place(place)

    async def _at(self, place: Place, announcement_id: str) -> Announcement:
        """The announcement, only when it was written at this place."""
        found = await self.store.get(announcement_id)
        if found is None or found.place != place:
            raise AnnouncementNotFound(announcement_id)
        return found

    async def _read_back(self, announcement: Announcement) -> Announcement:
        return await self.store.get(announcement.id) or announcement

    async def create(self, place: Place, content: Content, *, by: str | None) -> Announcement:
        """A new draft."""
        now = self.now()
        draft = Announcement(
            id=f"ann-{uuid.uuid4().hex}",
            place=place,
            content=_checked(content),
            state=State.DRAFT,
            revision=1,
            published_at=None,
            created_by=by,
            created_at=now,
            updated_at=now,
        )
        await self.store.add(draft)
        return await self._read_back(draft)

    async def edit(self, place: Place, announcement_id: str, content: Content) -> Announcement:
        """Replace the content. New words or another type show again to who closed it; new
        dates alone do not."""
        found = await self._at(place, announcement_id)
        new, old = _checked(content), found.content
        reads_differently = (new.kind, new.title, new.message) != (
            old.kind,
            old.title,
            old.message,
        )
        raised = found.published_at is not None and reads_differently
        changed = replace(
            found,
            content=new,
            revision=found.revision + 1 if raised else found.revision,
            updated_at=self.now(),
        )
        await self.store.save(changed)
        return await self._read_back(changed)

    async def publish(self, place: Place, announcement_id: str) -> Announcement:
        """Show it from its start to its end. One that was withdrawn is announced anew."""
        found = await self._at(place, announcement_id)
        now = self.now()
        if found.content.ends_at <= now:
            raise InvalidAnnouncement("Its end is past: choose a later one to publish it")
        if found.state is State.PUBLISHED:
            return found
        again = found.published_at is not None
        published = replace(
            found,
            state=State.PUBLISHED,
            published_at=now,
            revision=found.revision + 1 if again else found.revision,
            updated_at=now,
        )
        await self.store.save(published)
        return await self._read_back(published)

    async def withdraw(self, place: Place, announcement_id: str) -> Announcement:
        found = await self._at(place, announcement_id)
        if found.state is State.DRAFT:
            raise InvalidAnnouncement("A draft is not published: delete it instead")
        withdrawn = replace(found, state=State.WITHDRAWN, updated_at=self.now())
        await self.store.save(withdrawn)
        return await self._read_back(withdrawn)

    async def delete(self, place: Place, announcement_id: str) -> None:
        """A draft only: what was published stays in the list."""
        found = await self._at(place, announcement_id)
        if found.state is not State.DRAFT:
            raise InvalidAnnouncement("Only a draft is deleted: withdraw a published announcement")
        await self.store.delete(announcement_id)

    # -- the banner ----------------------------------------------------------

    async def _places(self, workspace_id: str | None, organization_id: str | None) -> list[Place]:
        """The places of a page of the workspace or of the organization."""
        organizations = {organization_id} if organization_id else set()
        places = [PLATFORM]
        if workspace_id:
            places.append(Place(Level.WORKSPACE, workspace_id))
            organization = await self.audience.organization_of(workspace_id)
            if organization:
                organizations.add(organization)
        return places + [Place(Level.ORGANIZATION, one) for one in sorted(organizations)]

    async def current(
        self,
        user: Any,
        *,
        workspace_id: str | None = None,
        organization_id: str | None = None,
    ) -> list[Announcement]:
        """What the banner goes through on a page of the workspace or of the organization: the
        most severe first, then the most recent, without those the person closed."""
        now = self.now()
        places = await self._places(workspace_id, organization_id)
        live = [a for a in await self.store.published(places, now) if a.phase(now) is Phase.LIVE]
        # Every open tab reads this each minute: IAM is asked about a place only when it has one.
        theirs = {place: await self.audience.sees(user, place) for place in {a.place for a in live}}
        live = [a for a in live if theirs[a.place]]
        if not live:
            return []
        closed = await self.store.closed_by(user.id, [a.id for a in live])
        shown = [
            a for a in live if a.content.kind is Kind.CRITICAL or closed.get(a.id, 0) < a.revision
        ]
        shown.sort(key=lambda a: a.shown_from or a.created_at, reverse=True)
        return sorted(shown, key=lambda a: _ORDER[a.content.kind])

    async def close(self, user: Any, announcement_id: str, revision: int) -> None:
        """Hide it from this person, on every device, while it reads the same.
        ``revision``: the one they had on screen, so an edit made meanwhile still shows."""
        found = await self.store.get(announcement_id)
        if (
            found is None
            or found.phase(self.now()) is not Phase.LIVE
            or not await self.audience.sees(user, found.place)
        ):
            raise AnnouncementNotFound(announcement_id)
        if found.content.kind is Kind.CRITICAL:
            raise InvalidAnnouncement("A critical announcement cannot be closed")
        await self.store.close(announcement_id, user.id, min(revision, found.revision))
