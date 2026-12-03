"""The notification store in memory, for tests and a single process."""

from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime

from naas_abi_core.services.notification.NotificationPorts import (
    BUCKET_RECENT,
    Counts,
    InboxPage,
    INotificationStore,
    Notification,
    Preferences,
    PushDevice,
    StoreConflict,
)


class NotificationMemoryStore(INotificationStore):
    def __init__(self) -> None:
        self._items: dict[str, Notification] = {}
        self._preferences: dict[str, Preferences] = {}
        self._devices: dict[tuple[str, str], PushDevice] = {}
        self._lock = threading.Lock()

    def get(self, notification_id: str) -> Notification | None:
        with self._lock:
            return self._items.get(notification_id)

    def put(self, item: Notification) -> Notification:
        with self._lock:
            stored = self._items.get(item.id)
            if (stored.version if stored else 0) != item.version:
                raise StoreConflict(item.id)
            kept = replace(item, version=item.version + 1)
            self._items[item.id] = kept
            return kept

    def list_items(
        self,
        recipient: str,
        bucket: str,
        *,
        newest_first: bool,
        limit: int,
        cursor: str | None,
    ) -> InboxPage:
        with self._lock:
            rows = sorted(
                (
                    i
                    for i in self._items.values()
                    if i.recipient == recipient and i.bucket == bucket
                ),
                key=lambda i: (i.created_at, i.id),
                reverse=newest_first,
            )
        if cursor:
            created, _, last_id = cursor.partition("|")
            mark = (datetime.fromisoformat(created), last_id)
            rows = [
                i
                for i in rows
                if (
                    (i.created_at, i.id) < mark
                    if newest_first
                    else (i.created_at, i.id) > mark
                )
            ]
        page = rows[:limit]
        next_cursor = (
            f"{page[-1].created_at.isoformat()}|{page[-1].id}"
            if len(rows) > limit
            else None
        )
        return InboxPage(page, next_cursor)

    def open_with_key(self, key: str, source: str) -> list[Notification]:
        with self._lock:
            return [
                i
                for i in self._items.values()
                if i.key == key and i.source == source and i.is_open
            ]

    def unread(self, recipient: str, limit: int) -> list[Notification]:
        with self._lock:
            rows = [
                i
                for i in self._items.values()
                if i.recipient == recipient and i.is_unread
            ]
        return rows[:limit]

    def counts(self, recipient: str) -> Counts:
        with self._lock:
            mine = [i for i in self._items.values() if i.recipient == recipient]
        return Counts(
            open_waits=sum(1 for i in mine if i.is_wait and i.is_open),
            unread=sum(1 for i in mine if i.is_unread and i.is_open),
        )

    def email_due(self, now: datetime, limit: int) -> list[Notification]:
        with self._lock:
            rows = [
                i
                for i in self._items.values()
                if i.email_due_at is not None and i.email_due_at <= now
            ]
        return sorted(rows, key=lambda i: (i.email_due_at, i.id))[:limit]

    def remove_old(self, before: datetime, limit: int) -> int:
        with self._lock:
            old = [
                i.id
                for i in self._items.values()
                if i.bucket == BUCKET_RECENT
                and i.updated_at < before
                and (not i.is_unread or not i.is_open)
            ][:limit]
            for notification_id in old:
                del self._items[notification_id]
        return len(old)

    def get_preferences(self, recipient: str) -> Preferences | None:
        with self._lock:
            return self._preferences.get(recipient)

    def put_preferences(self, recipient: str, preferences: Preferences) -> None:
        with self._lock:
            self._preferences[recipient] = preferences

    def list_devices(self, recipient: str) -> list[PushDevice]:
        with self._lock:
            rows = [d for (r, _), d in self._devices.items() if r == recipient]
        return sorted(rows, key=lambda d: (d.added_at, d.id))

    def get_device(self, recipient: str, device_id: str) -> PushDevice | None:
        with self._lock:
            return self._devices.get((recipient, device_id))

    def put_device(self, device: PushDevice) -> PushDevice:
        with self._lock:
            stored = self._devices.get((device.recipient, device.id))
            kept = replace(device, version=(stored.version if stored else 0) + 1)
            self._devices[(device.recipient, device.id)] = kept
            return kept

    def update_device(self, device: PushDevice) -> PushDevice:
        with self._lock:
            stored = self._devices.get((device.recipient, device.id))
            if stored is None or stored.version != device.version:
                raise StoreConflict(device.id)
            kept = replace(device, version=device.version + 1)
            self._devices[(device.recipient, device.id)] = kept
            return kept

    def remove_device(self, recipient: str, device_id: str) -> bool:
        with self._lock:
            return self._devices.pop((recipient, device_id), None) is not None
