"""Announcements over HTTP (#2366).

The banner, for whoever is signed in:

* ``GET /api/announcements/current?workspace_id=&organization_id=``: what to show on a page of
  that workspace or organization, the platform's included, the most severe first. A place the
  caller does not belong to adds nothing.
* ``POST /api/announcements/{id}/close``: hides one from the caller, on every device.

The settings page, the same routes at each level, each deciding one action on its place:
``/api/platform/announcements`` (``ManagePlatformAnnouncements``),
``/api/organizations/{org_id}/announcements`` (``ManageOrganizationAnnouncements``) and
``/api/workspaces/{workspace_id}/announcements`` (``ManageWorkspaceAnnouncements``). Each
change is recorded as the settings' ``ConfigurationChange`` (``audited_change``): when it cannot
be recorded, nothing changes (503).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any, TypeVar

from fastapi import APIRouter, Depends, HTTPException
from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.services.announcements.port import (
    PLATFORM,
    Announcement,
    AnnouncementNotFound,
    Content,
    InvalidAnnouncement,
    Kind,
    Level,
    Phase,
    Place,
)
from naas_abi.apps.nexus.apps.api.app.services.announcements.service import (
    AnnouncementsService,
)
from naas_abi.apps.nexus.apps.api.app.services.audit import audited_change
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (  # noqa: E501
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi.apps.nexus.apps.api.app.services.view_as.confinement import (
    outside_this_organization,
)
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PlainSerializer

T = TypeVar("T")

AUDIT_PREFIX = "settings."
AUDIT_SERVICE = "announcements"
DENIED = "Only administrators manage the announcements"

_service: AnnouncementsService | None = None


async def get_announcements_service() -> AnnouncementsService:
    """The process's service: Nexus's database, IAM's people."""
    global _service
    if _service is None:
        from naas_abi.apps.nexus.apps.api.app.core import database
        from naas_abi.apps.nexus.apps.api.app.services.announcements.adapters.secondary.iam_audience import (  # noqa: E501
            IamAudience,
        )
        from naas_abi.apps.nexus.apps.api.app.services.announcements.adapters.secondary.sql import (  # noqa: E501
            SqlAnnouncementsStore,
        )

        store = SqlAnnouncementsStore(lambda: database.async_engine)
        _service = AnnouncementsService(store, IamAudience(store.workspaces_of))
    return _service


def _utc(value: datetime) -> str:
    return value.replace(tzinfo=UTC).isoformat()


# Kept naive UTC, answered with its zone.
UtcDatetime = Annotated[datetime, PlainSerializer(_utc, return_type=str)]


def _naive(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None)


class AnnouncementIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Kind
    title: str = Field(max_length=1000)
    # Markdown: the web app shows its bold, italics and links only.
    message: str = Field(default="", max_length=10_000)
    # null: from its publication.
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime

    def content(self) -> Content:
        return Content(
            kind=self.type,
            title=self.title,
            message=self.message,
            starts_at=_naive(self.starts_at) if self.starts_at else None,
            ends_at=_naive(self.ends_at),
        )


class AnnouncementOut(BaseModel):
    id: str
    type: Kind
    title: str
    message: str
    starts_at: UtcDatetime | None
    ends_at: UtcDatetime
    # "scheduled", "live" and "ended" follow from the dates.
    state: Phase
    published_at: UtcDatetime | None
    author: str | None


class AnnouncementsOut(BaseModel):
    announcements: list[AnnouncementOut]


class BannerOut(BaseModel):
    id: str
    # Sent back when it is closed.
    revision: int
    type: Kind
    title: str
    message: str


class BannersOut(BaseModel):
    announcements: list[BannerOut]


class CloseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=1)


def _out(found: Announcement, now: datetime) -> AnnouncementOut:
    content = found.content
    return AnnouncementOut(
        id=found.id,
        type=content.kind,
        title=content.title,
        message=content.message,
        starts_at=content.starts_at,
        ends_at=content.ends_at,
        state=found.phase(now),
        published_at=found.published_at,
        author=found.author,
    )


async def _answer(call: Awaitable[T]) -> T:
    """What the service answers, its refusals as HTTP ones."""
    try:
        return await call
    except AnnouncementNotFound as exc:
        raise HTTPException(status_code=404, detail="Announcement not found") from exc
    except InvalidAnnouncement as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


router = APIRouter(dependencies=[Depends(get_current_user_required)])


@router.get(
    "/current",
    response_model=BannersOut,
    dependencies=[declares("ListWorkspaceMembers"), declares("GetOrganization")],
)
async def current_announcements(
    workspace_id: str | None = None,
    organization_id: str | None = None,
    current_user: User = Depends(get_current_user_required),
    service: AnnouncementsService = Depends(get_announcements_service),
) -> BannersOut:
    if organization_id and (refusal := outside_this_organization(organization_id)):
        raise HTTPException(status_code=403, detail=refusal)
    shown = await service.current(
        current_user, workspace_id=workspace_id, organization_id=organization_id
    )
    return BannersOut(
        announcements=[
            BannerOut(
                id=a.id,
                revision=a.revision,
                type=a.content.kind,
                title=a.content.title,
                message=a.content.message,
            )
            for a in shown
        ]
    )


@router.post("/{announcement_id}/close", status_code=204)
async def close_announcement(
    announcement_id: str,
    body: CloseIn,
    current_user: User = Depends(get_current_user_required),
    service: AnnouncementsService = Depends(get_announcements_service),
) -> None:
    await _answer(service.close(current_user, announcement_id, body.revision))


def _management(base: str, allowed: Any, place_of: Callable[..., Place]) -> APIRouter:
    """The settings page's routes at one level: ``allowed`` decides, ``place_of`` names it."""
    routes = APIRouter(dependencies=[Depends(get_current_user_required), allowed])

    async def audited(
        operation: str,
        place: Place,
        user: User,
        call: Callable[[], Awaitable[T]],
        *,
        id: str | None = None,
        title: str = "",
    ) -> T:
        """Recorded on the announcement; a new one, which has no id yet, on its place."""
        where = f"{place.level.value} {place.id}" if place.id else place.level.value
        return await _answer(
            audited_change(
                AUDIT_PREFIX,
                AUDIT_SERVICE,
                operation,
                id or place.id or place.level.value,
                call,
                user=user,
                detail=f"{where}: {title}" if title else where,
            )
        )

    @routes.get(base, response_model=AnnouncementsOut)
    async def list_announcements(
        place: Place = Depends(place_of),
        service: AnnouncementsService = Depends(get_announcements_service),
    ) -> AnnouncementsOut:
        now = service.now()
        found = await service.list(place)
        return AnnouncementsOut(announcements=[_out(a, now) for a in found])

    @routes.post(base, response_model=AnnouncementOut, status_code=201)
    async def create_announcement(
        body: AnnouncementIn,
        place: Place = Depends(place_of),
        current_user: User = Depends(get_current_user_required),
        service: AnnouncementsService = Depends(get_announcements_service),
    ) -> AnnouncementOut:
        """A new draft."""
        created = await audited(
            "create_announcement",
            place,
            current_user,
            lambda: service.create(place, body.content(), by=current_user.id),
            title=body.title,
        )
        return _out(created, service.now())

    @routes.put(base + "/{announcement_id}", response_model=AnnouncementOut)
    async def edit_announcement(
        announcement_id: str,
        body: AnnouncementIn,
        place: Place = Depends(place_of),
        current_user: User = Depends(get_current_user_required),
        service: AnnouncementsService = Depends(get_announcements_service),
    ) -> AnnouncementOut:
        edited = await audited(
            "edit_announcement",
            place,
            current_user,
            lambda: service.edit(place, announcement_id, body.content()),
            id=announcement_id,
            title=body.title,
        )
        return _out(edited, service.now())

    @routes.post(base + "/{announcement_id}/publish", response_model=AnnouncementOut)
    async def publish_announcement(
        announcement_id: str,
        place: Place = Depends(place_of),
        current_user: User = Depends(get_current_user_required),
        service: AnnouncementsService = Depends(get_announcements_service),
    ) -> AnnouncementOut:
        published = await audited(
            "publish_announcement",
            place,
            current_user,
            lambda: service.publish(place, announcement_id),
            id=announcement_id,
        )
        return _out(published, service.now())

    @routes.post(base + "/{announcement_id}/withdraw", response_model=AnnouncementOut)
    async def withdraw_announcement(
        announcement_id: str,
        place: Place = Depends(place_of),
        current_user: User = Depends(get_current_user_required),
        service: AnnouncementsService = Depends(get_announcements_service),
    ) -> AnnouncementOut:
        withdrawn = await audited(
            "withdraw_announcement",
            place,
            current_user,
            lambda: service.withdraw(place, announcement_id),
            id=announcement_id,
        )
        return _out(withdrawn, service.now())

    @routes.delete(base + "/{announcement_id}", status_code=204)
    async def delete_announcement(
        announcement_id: str,
        place: Place = Depends(place_of),
        current_user: User = Depends(get_current_user_required),
        service: AnnouncementsService = Depends(get_announcements_service),
    ) -> None:
        """A draft only."""
        await audited(
            "delete_announcement",
            place,
            current_user,
            lambda: service.delete(place, announcement_id),
            id=announcement_id,
        )

    return routes


def _platform() -> Place:
    return PLATFORM


def _organization(org_id: str) -> Place:
    return Place(Level.ORGANIZATION, org_id)


def _workspace(workspace_id: str) -> Place:
    return Place(Level.WORKSPACE, workspace_id)


platform_router = _management(
    "/announcements",
    guard("ManagePlatformAnnouncements", workspace=None, denied=DENIED),
    _platform,
)
organization_router = _management(
    "/{org_id}/announcements",
    guard("ManageOrganizationAnnouncements", org="org_id", denied=DENIED),
    _organization,
)
workspace_router = _management(
    "/{workspace_id}/announcements",
    guard("ManageWorkspaceAnnouncements", denied=DENIED),
    _workspace,
)
