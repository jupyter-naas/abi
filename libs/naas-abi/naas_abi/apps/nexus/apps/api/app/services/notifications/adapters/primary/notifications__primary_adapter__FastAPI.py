"""``/api/notifications``: the signed-in user's inbox, switches and push devices.

Every route answers 404 while the platform does not offer the feature ``notifications``
(``runtime.require_offered``). Each calls the core ``notification`` service as ``api`` on
behalf of the signed-in user (``runtime.call``): the inbox is always the caller's own,
never a request field, and the service's IAM check (``notification:*`` on
``inbox/<caller>``, held through ``builtin.self``) applies. Each route declares the action
it performs, for the route matrix.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User, get_current_user_required
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.notifications import runtime
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, PermissionDeniedError
from naas_abi_core.services.notification.NotificationPorts import (
    CATEGORIES,
    Counts,
    DeviceNotFound,
    InvalidNotification,
    NotClosable,
    Notification,
    NotificationNotFound,
    NotificationsDisabled,
    Preferences,
    PushDevice,
    PushNotConfigured,
    StoreConflict,
    Switches,
)
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(
    dependencies=[Depends(get_current_user_required), Depends(runtime.require_offered)]
)

_CATALOG = "notification"


def _action(name: str):
    return declares(f"{_CATALOG}:{name}")


# -- schemas ----------------------------------------------------------------------------------


class CountsResponse(BaseModel):
    open_waits: int
    unread: int


class ItemResponse(BaseModel):
    id: str
    category: str
    title: str
    body: str
    link: str
    workspace_id: str | None = None
    workspace_name: str | None = None
    closable: bool
    open: bool
    unread: bool
    created_at: datetime
    updated_at: datetime
    read_at: datetime | None = None
    closed_at: datetime | None = None


class PageResponse(BaseModel):
    items: list[ItemResponse]
    cursor: str | None = None


class MarkRead(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=500)
    all: bool = False


class MarkReadResponse(BaseModel):
    changed: int
    counts: CountsResponse


class SwitchesBody(BaseModel):
    email: bool
    push: bool


class CategoryPreference(BaseModel):
    id: str
    label: str
    wait: bool
    email: bool
    push: bool


class PreferencesResponse(BaseModel):
    categories: list[CategoryPreference]


class PreferencesBody(BaseModel):
    categories: dict[str, SwitchesBody] = Field(max_length=len(CATEGORIES))


class VapidKeyResponse(BaseModel):
    key: str


class SubscriptionKeys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class DeviceBody(BaseModel):
    """A browser's ``PushSubscription.toJSON()``, and a label for the device list."""

    endpoint: str = Field(max_length=2000)
    keys: SubscriptionKeys
    label: str = Field(default="", max_length=100)


class DeviceResponse(BaseModel):
    id: str
    label: str
    added_at: datetime
    last_success_at: datetime | None = None
    failures: int
    # Subscribed with another VAPID key than the service's: it gets no push, and the user
    # turns push on again.
    stale: bool
    # Its endpoint is the one the request named (``?endpoint=``): this browser.
    current: bool


class DevicesResponse(BaseModel):
    devices: list[DeviceResponse]


# -- helpers ----------------------------------------------------------------------------------


def _refusal(exc: Exception) -> HTTPException:
    """The HTTP answer of a service error."""
    if isinstance(exc, NotificationNotFound | DeviceNotFound | NotificationsDisabled):
        return HTTPException(status_code=404, detail=str(exc) or "Not Found")
    if isinstance(exc, NotClosable):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, InvalidNotification):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, PushNotConfigured):
        return HTTPException(status_code=503, detail="Push is not configured")
    if isinstance(exc, StoreConflict):
        # Concurrent writes won each try: the request can be sent again.
        return HTTPException(
            status_code=409,
            detail="The item changed at the same time; try again",
            headers={"Retry-After": "1"},
        )
    if isinstance(exc, PermissionDeniedError):
        return HTTPException(status_code=403, detail="Not allowed")
    # IAMNotFoundError: a resource the caller cannot see, as if it did not exist.
    return HTTPException(status_code=404, detail="Not Found")


_SERVICE_ERRORS = (
    NotificationNotFound,
    DeviceNotFound,
    NotificationsDisabled,
    NotClosable,
    InvalidNotification,
    PushNotConfigured,
    StoreConflict,
    PermissionDeniedError,
    IAMNotFoundError,
)


async def _call(user: User, operation: Any) -> Any:
    try:
        return await runtime.call(str(user.id), operation)
    except _SERVICE_ERRORS as exc:
        raise _refusal(exc) from exc


def _workspace_of(container: str | None) -> str | None:
    """The workspace an item comes from: its container's, when that is a workspace."""
    if not container:
        return None
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_of

    try:
        return workspace_of(container)
    except Exception:  # noqa: BLE001 - a container of another form: no workspace
        return None


async def _workspace_names(db: AsyncSession, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
    from sqlalchemy import select

    rows = await db.execute(
        select(WorkspaceModel.id, WorkspaceModel.name).where(WorkspaceModel.id.in_(ids))
    )
    return {str(row[0]): str(row[1]) for row in rows.all()}


async def _items(db: AsyncSession, items: list[Notification]) -> list[ItemResponse]:
    workspaces = {item.id: _workspace_of(item.container) for item in items}
    names = await _workspace_names(db, {w for w in workspaces.values() if w})
    return [
        ItemResponse(
            id=item.id,
            category=item.category,
            title=item.title,
            body=item.body,
            link=item.link,
            workspace_id=workspaces[item.id],
            workspace_name=names.get(workspaces[item.id] or ""),
            closable=item.is_wait and item.is_open and item.closable_by_recipient,
            open=item.is_open,
            unread=item.is_unread,
            created_at=item.created_at,
            updated_at=item.updated_at,
            read_at=item.read_at,
            closed_at=item.closed_at,
        )
        for item in items
    ]


def _counts(counts: Counts) -> CountsResponse:
    return CountsResponse(open_waits=counts.open_waits, unread=counts.unread)


def _preferences(preferences: Preferences) -> PreferencesResponse:
    return PreferencesResponse(
        categories=[
            CategoryPreference(
                id=spec.id,
                label=spec.label,
                wait=spec.wait,
                email=preferences.switches(spec.id).email,
                push=preferences.switches(spec.id).push,
            )
            for spec in CATEGORIES
        ]
    )


def _device(device: PushDevice, key: str | None, endpoint: str | None) -> DeviceResponse:
    return DeviceResponse(
        id=device.id,
        label=device.label,
        added_at=device.added_at,
        last_success_at=device.last_success_at,
        failures=device.failures,
        # The service's own rule: a device it does not push to is stale.
        stale=bool(key) and not device.works_with(key or ""),
        current=bool(endpoint) and device.endpoint == endpoint,
    )


def _public_key(service: Any) -> str | None:
    """The service's VAPID public key, or None when push is not configured."""
    try:
        return service.vapid_public_key()
    except PushNotConfigured:
        return None


# -- the inbox --------------------------------------------------------------------------------


@router.get("/counts", response_model=CountsResponse, dependencies=[_action("List")])
async def get_counts(
    user: User = Depends(get_current_user_required),
    service: Any = Depends(runtime.notification_service),
) -> CountsResponse:
    """Open waits, and unread items that are not closed: what the bell shows."""
    return _counts(await _call(user, service.counts))


@router.get("", response_model=PageResponse, dependencies=[_action("List")])
async def list_notifications(
    list_name: Literal["needs_you", "recent"] = Query("needs_you", alias="list"),
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = Query(None, max_length=500),
    user: User = Depends(get_current_user_required),
    service: Any = Depends(runtime.notification_service),
    db: AsyncSession = Depends(get_db),
) -> PageResponse:
    """ "Needs you" (open waits, oldest first) or "Recent" (every other item, newest
    first), a page at a time."""
    lister = service.list_needs_you if list_name == "needs_you" else service.list_recent
    page = await _call(user, lambda: lister(limit=limit, cursor=cursor))
    return PageResponse(items=await _items(db, page.items), cursor=page.cursor)


@router.post("/read", response_model=MarkReadResponse, dependencies=[_action("MarkRead")])
async def mark_read(
    body: MarkRead,
    user: User = Depends(get_current_user_required),
    service: Any = Depends(runtime.notification_service),
) -> MarkReadResponse:
    """Mark the given items (or every unread one, ``all``) read."""
    if not body.all and not body.ids:
        raise HTTPException(status_code=400, detail="Name the items to mark read, or all")

    def mark() -> tuple[int, Counts]:
        changed = service.mark_read(None, all=True) if body.all else service.mark_read(body.ids)
        return changed, service.counts()

    changed, counts = await _call(user, mark)
    return MarkReadResponse(changed=changed, counts=_counts(counts))


@router.post("/test", response_model=ItemResponse, dependencies=[_action("SendTest")])
async def send_test(
    user: User = Depends(get_current_user_required),
    service: Any = Depends(runtime.notification_service),
    db: AsyncSession = Depends(get_db),
) -> ItemResponse:
    """A wait to the caller that the caller may close, linked to Account › Notifications."""
    item = await _call(user, service.send_test)
    return (await _items(db, [item]))[0]


@router.post(
    "/{notification_id}/close", response_model=ItemResponse, dependencies=[_action("CloseWait")]
)
async def close_wait(
    notification_id: str,
    user: User = Depends(get_current_user_required),
    service: Any = Depends(runtime.notification_service),
    db: AsyncSession = Depends(get_db),
) -> ItemResponse:
    """Close a wait its producer marked closable by its recipient."""
    item = await _call(user, lambda: service.close_wait(notification_id))
    return (await _items(db, [item]))[0]


# -- the switches -----------------------------------------------------------------------------


@router.get(
    "/preferences", response_model=PreferencesResponse, dependencies=[_action("GetPreferences")]
)
async def get_preferences(
    user: User = Depends(get_current_user_required),
    service: Any = Depends(runtime.notification_service),
) -> PreferencesResponse:
    """The Email and Push switches of the four categories; the defaults for a new user."""
    return _preferences(await _call(user, service.get_preferences))


@router.put(
    "/preferences", response_model=PreferencesResponse, dependencies=[_action("SetPreferences")]
)
async def set_preferences(
    body: PreferencesBody,
    user: User = Depends(get_current_user_required),
    service: Any = Depends(runtime.notification_service),
) -> PreferencesResponse:
    """Change the given categories' switches; all four as saved."""
    wanted = Preferences(
        {
            key: Switches(email=value.email, push=value.push)
            for key, value in body.categories.items()
        }
    )
    return _preferences(await _call(user, lambda: service.set_preferences(wanted)))


# -- push devices -----------------------------------------------------------------------------


@router.get(
    "/vapid-public-key", response_model=VapidKeyResponse, dependencies=[_action("GetPreferences")]
)
async def vapid_public_key(
    user: User = Depends(get_current_user_required),
    service: Any = Depends(runtime.notification_service),
) -> VapidKeyResponse:
    """The application server key the browser subscribes with (base64url)."""
    return VapidKeyResponse(key=await _call(user, service.vapid_public_key))


@router.get("/devices", response_model=DevicesResponse, dependencies=[_action("ListDevices")])
async def list_devices(
    endpoint: str | None = Query(None, max_length=2000),
    user: User = Depends(get_current_user_required),
    service: Any = Depends(runtime.notification_service),
) -> DevicesResponse:
    """The caller's push devices; ``endpoint`` (this browser's subscription) marks its own."""

    def read() -> tuple[list[PushDevice], str | None]:
        return service.list_devices(), _public_key(service)

    devices, key = await _call(user, read)
    return DevicesResponse(devices=[_device(d, key, endpoint) for d in devices])


@router.post("/devices", response_model=DeviceResponse, dependencies=[_action("AddDevice")])
async def add_device(
    body: DeviceBody,
    user: User = Depends(get_current_user_required),
    service: Any = Depends(runtime.notification_service),
) -> DeviceResponse:
    """Keep this browser's push subscription: the service pushes to it from now on."""

    def add() -> tuple[PushDevice, str | None]:
        device = service.add_device(body.endpoint, body.keys.p256dh, body.keys.auth, body.label)
        return device, _public_key(service)

    device, key = await _call(user, add)
    return _device(device, key, body.endpoint)


@router.delete("/devices/{device_id}", status_code=204, dependencies=[_action("RemoveDevice")])
async def remove_device(
    device_id: str,
    user: User = Depends(get_current_user_required),
    service: Any = Depends(runtime.notification_service),
) -> Response:
    """Stop pushing to one of the caller's devices."""
    await _call(user, lambda: service.remove_device(device_id))
    return Response(status_code=204)
