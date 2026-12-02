"""Wire-level NATS contract shared by the notification primary and secondary
adapters: subjects, the auth header, the error codes, and the conversions
between the domain objects and ``naas_abi_proto.notification.v1``.

Its own module, owned by neither adapter (see the activity log's contract
module for why).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from naas_abi_proto.notification.v1 import notification_pb2 as pb

from naas_abi_core.services.notification.NotificationPorts import (
    Counts,
    DeviceNotFound,
    InboxPage,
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

SERVICE_NAME = "notification"
SERVICE_VERSION = "1.0.0"
SUBJECT_PREFIX = "abi.svc.notification.v1"
AUTH_HEADER = "Nats-Auth-Token"

OPERATIONS = (
    "notify",
    "close",
    "list_needs_you",
    "list_recent",
    "get",
    "counts",
    "mark_read",
    "close_wait",
    "get_preferences",
    "set_preferences",
    "list_devices",
    "add_device",
    "remove_device",
    "vapid_public_key",
    "send_test",
)

# Domain errors and their wire codes (both directions).
ERROR_CODES: tuple[tuple[type[Exception], str, bool], ...] = (
    (InvalidNotification, "INVALID_ARGUMENT", False),
    (NotificationNotFound, "NOTIFICATION_NOT_FOUND", False),
    (NotClosable, "NOT_CLOSABLE", False),
    (DeviceNotFound, "DEVICE_NOT_FOUND", False),
    (PushNotConfigured, "PUSH_NOT_CONFIGURED", False),
    (NotificationsDisabled, "NOTIFICATIONS_DISABLED", False),
    (StoreConflict, "CONFLICT", True),
)


def _stamped(message: Any, **times: datetime | None) -> Any:
    """``message`` with its Timestamp fields set from ``times`` (None stays unset)."""
    for field, value in times.items():
        if value is not None:
            getattr(message, field).FromDatetime(value)
    return message


def _dt(message: object, field: str) -> datetime | None:
    if not message.HasField(field):  # type: ignore[attr-defined]
        return None
    return getattr(message, field).ToDatetime(tzinfo=UTC)


def notification_to_pb(item: Notification) -> pb.Notification:
    message = pb.Notification(
        id=item.id,
        recipient=item.recipient,
        category=item.category,
        key=item.key,
        title=item.title,
        body=item.body,
        link=item.link,
        source=item.source,
        closable_by_recipient=item.closable_by_recipient,
    )
    _stamped(
        message,
        created_at=item.created_at,
        updated_at=item.updated_at,
        read_at=item.read_at,
        closed_at=item.closed_at,
    )
    if item.container is not None:
        message.container = item.container
    return message


def notification_from_pb(message: pb.Notification) -> Notification:
    return Notification(
        id=message.id,
        recipient=message.recipient,
        category=message.category,
        key=message.key,
        title=message.title,
        body=message.body,
        link=message.link,
        container=message.container if message.HasField("container") else None,
        source=message.source,
        closable_by_recipient=message.closable_by_recipient,
        created_at=_dt(message, "created_at"),  # type: ignore[arg-type]
        updated_at=_dt(message, "updated_at"),  # type: ignore[arg-type]
        read_at=_dt(message, "read_at"),
        closed_at=_dt(message, "closed_at"),
    )


def page_to_pb(page: InboxPage) -> pb.InboxPage:
    message = pb.InboxPage(items=[notification_to_pb(i) for i in page.items])
    if page.cursor is not None:
        message.cursor = page.cursor
    return message


def page_from_pb(message: pb.InboxPage) -> InboxPage:
    return InboxPage(
        [notification_from_pb(i) for i in message.items],
        message.cursor if message.HasField("cursor") else None,
    )


def counts_to_pb(counts: Counts) -> pb.Counts:
    return pb.Counts(open_waits=counts.open_waits, unread=counts.unread)


def counts_from_pb(message: pb.Counts) -> Counts:
    return Counts(open_waits=message.open_waits, unread=message.unread)


def preferences_to_pb(preferences: Preferences) -> pb.Preferences:
    message = pb.Preferences()
    for name, switches in preferences.categories.items():
        message.categories[name].CopyFrom(
            pb.Switches(email=switches.email, push=switches.push)
        )
    return message


def preferences_from_pb(message: pb.Preferences) -> Preferences:
    return Preferences(
        {
            name: Switches(email=value.email, push=value.push)
            for name, value in message.categories.items()
        }
    )


def device_to_pb(device: PushDevice) -> pb.PushDevice:
    return _stamped(
        pb.PushDevice(
            id=device.id,
            endpoint=device.endpoint,
            label=device.label,
            application_server_key=device.application_server_key,
            failures=device.failures,
        ),
        added_at=device.added_at,
        last_success_at=device.last_success_at,
    )


def device_from_pb(message: pb.PushDevice) -> PushDevice:
    return PushDevice(
        id=message.id,
        recipient="",
        endpoint=message.endpoint,
        p256dh="",
        auth="",
        label=message.label,
        added_at=_dt(message, "added_at"),  # type: ignore[arg-type]
        application_server_key=message.application_server_key,
        last_success_at=_dt(message, "last_success_at"),
        failures=message.failures,
    )
