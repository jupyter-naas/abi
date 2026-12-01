"""Notifications in the engine's Document Service.

Namespace ``naas_abi_core.services.notification`` (core namespaces are sealed
to the engine: a module cannot read them, whatever its document policy). The
service reads and writes it as the engine: callers are authorized on the
notification catalog, not on its storage.

Collections:

- ``items``: one document per (recipient, key), id ``item_id(recipient, key)``.
  Indexed for the two inbox lists (``recipient``, ``bucket``, ``created_at``),
  ``close`` by key (``key``, ``closed``), the counts (``unread``) and the email
  job (``email_due_at``).
- ``preferences``: one document per recipient, id the principal id. Missing:
  the defaults.
- ``devices``: one document per push subscription, indexed by ``recipient``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.document.DocumentPort import (
    MAX_PAGE_SIZE,
    CollectionSpec,
    DocumentNotFound,
    FieldSpec,
    Value,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.enforcement import own_storage
from naas_abi_core.services.notification.NotificationPorts import (
    BUCKET_NEEDS_YOU,
    BUCKET_RECENT,
    Counts,
    InboxPage,
    INotificationStore,
    Notification,
    Preferences,
    PushDevice,
    StoreConflict,
    Switches,
)

NAMESPACE = "naas_abi_core.services.notification"
ITEMS = "items"
PREFERENCES = "preferences"
DEVICES = "devices"


def _utc(value: Any) -> datetime | None:
    if value is None:
        return None
    assert isinstance(value, datetime)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _item_data(item: Notification) -> dict[str, Value]:
    return {
        "recipient": item.recipient,
        "category": item.category,
        "key": item.key,
        "title": item.title,
        "body": item.body,
        "link": item.link,
        "container": item.container,
        "source": item.source,
        "closable_by_recipient": item.closable_by_recipient,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
        "read_at": item.read_at,
        "closed_at": item.closed_at,
        "email_due_at": item.email_due_at,
        "emailed_at": item.emailed_at,
        "email_attempts": item.email_attempts,
        # Derived, for the indexes.
        "bucket": item.bucket,
        "unread": item.is_unread,
        "closed": not item.is_open,
    }


def _item(id: str, data: dict[str, Value], version: int) -> Notification:
    return Notification(
        id=id,
        recipient=str(data["recipient"]),
        category=str(data["category"]),
        key=str(data["key"]),
        title=str(data["title"]),
        body=str(data.get("body") or ""),
        link=str(data.get("link") or ""),
        container=data.get("container") or None,  # type: ignore[arg-type]
        source=str(data.get("source") or ""),
        closable_by_recipient=bool(data.get("closable_by_recipient")),
        created_at=_utc(data["created_at"]),  # type: ignore[arg-type]
        updated_at=_utc(data["updated_at"]),  # type: ignore[arg-type]
        read_at=_utc(data.get("read_at")),
        closed_at=_utc(data.get("closed_at")),
        email_due_at=_utc(data.get("email_due_at")),
        emailed_at=_utc(data.get("emailed_at")),
        email_attempts=int(data.get("email_attempts") or 0),  # type: ignore[arg-type]
        version=version,
    )


def _device_data(device: PushDevice) -> dict[str, Value]:
    return {
        "recipient": device.recipient,
        "endpoint": device.endpoint,
        "p256dh": device.p256dh,
        "auth": device.auth,
        "label": device.label,
        "added_at": device.added_at,
        "application_server_key": device.application_server_key,
        "last_success_at": device.last_success_at,
        "failures": device.failures,
    }


def _device(id: str, data: dict[str, Value], version: int) -> PushDevice:
    return PushDevice(
        id=id,
        recipient=str(data["recipient"]),
        endpoint=str(data["endpoint"]),
        p256dh=str(data["p256dh"]),
        auth=str(data["auth"]),
        label=str(data.get("label") or ""),
        added_at=_utc(data["added_at"]),  # type: ignore[arg-type]
        application_server_key=str(data.get("application_server_key") or ""),
        last_success_at=_utc(data.get("last_success_at")),
        failures=int(data.get("failures") or 0),  # type: ignore[arg-type]
        version=version,
    )


class NotificationDocumentStore(INotificationStore):
    def __init__(self, documents: DocumentService | None = None) -> None:
        """``documents``: bound to this store's namespace; the engine binds it
        through ``wire_services`` instead."""
        self._documents = documents
        self._ensured = False

    def wire_services(self, services: Any) -> None:
        self._documents = own_storage(services.document.for_namespace(NAMESPACE))
        self._ensured = False

    def _store(self) -> DocumentService:
        documents = self._documents
        if documents is None:
            raise RuntimeError(
                "The notification store is not wired to a Document Service"
            )
        if not self._ensured:
            documents.ensure_collection(
                CollectionSpec(
                    name=ITEMS,
                    fields=(
                        FieldSpec(name="recipient", type="string", indexed=True),
                        FieldSpec(name="bucket", type="string", indexed=True),
                        FieldSpec(name="key", type="string", indexed=True),
                        FieldSpec(name="source", type="string", indexed=True),
                        FieldSpec(name="unread", type="bool", indexed=True),
                        FieldSpec(name="closed", type="bool", indexed=True),
                        FieldSpec(name="created_at", type="datetime", indexed=True),
                        FieldSpec(name="updated_at", type="datetime", indexed=True),
                        FieldSpec(name="email_due_at", type="datetime", indexed=True),
                    ),
                )
            )
            documents.ensure_collection(CollectionSpec(name=PREFERENCES))
            documents.ensure_collection(
                CollectionSpec(
                    name=DEVICES,
                    fields=(FieldSpec(name="recipient", type="string", indexed=True),),
                )
            )
            self._ensured = True
        return documents

    # -- items -----------------------------------------------------------------------

    def get(self, notification_id: str) -> Notification | None:
        try:
            doc = self._store().get(ITEMS, notification_id)
        except DocumentNotFound:
            return None
        return _item(doc.id, doc.data, doc.version)

    def put(self, item: Notification) -> Notification:
        try:
            doc = self._store().put(
                ITEMS, item.id, _item_data(item), if_version=item.version
            )
        except VersionConflict as exc:
            raise StoreConflict(item.id) from exc
        return _item(doc.id, doc.data, doc.version)

    def list_items(
        self,
        recipient: str,
        bucket: str,
        *,
        newest_first: bool,
        limit: int,
        cursor: str | None,
    ) -> InboxPage:
        page = self._store().find(
            ITEMS,
            where=[("recipient", "eq", recipient), ("bucket", "eq", bucket)],
            order_by=("created_at", "desc" if newest_first else "asc"),
            limit=limit,
            cursor=cursor,
        )
        return InboxPage(
            [_item(d.id, d.data, d.version) for d in page.items], page.cursor
        )

    def open_with_key(self, key: str, source: str) -> list[Notification]:
        return [
            _item(d.id, d.data, d.version)
            for d in self._store().iterate(
                ITEMS,
                where=[
                    ("key", "eq", key),
                    ("source", "eq", source),
                    ("closed", "eq", False),
                ],
            )
        ]

    def unread(self, recipient: str, limit: int) -> list[Notification]:
        page = self._store().find(
            ITEMS,
            where=[("recipient", "eq", recipient), ("unread", "eq", True)],
            limit=min(limit, MAX_PAGE_SIZE),
        )
        return [_item(d.id, d.data, d.version) for d in page.items]

    def counts(self, recipient: str) -> Counts:
        store = self._store()
        return Counts(
            open_waits=store.count(
                ITEMS,
                [("recipient", "eq", recipient), ("bucket", "eq", BUCKET_NEEDS_YOU)],
            ),
            unread=store.count(
                ITEMS,
                [
                    ("recipient", "eq", recipient),
                    ("unread", "eq", True),
                    ("closed", "eq", False),
                ],
            ),
        )

    def email_due(self, now: datetime, limit: int) -> list[Notification]:
        page = self._store().find(
            ITEMS,
            where=[("email_due_at", "lte", now)],
            order_by=("email_due_at", "asc"),
            limit=min(limit, MAX_PAGE_SIZE),
        )
        return [_item(d.id, d.data, d.version) for d in page.items]

    def remove_old(self, before: datetime, limit: int) -> int:
        store = self._store()
        removed = 0
        for doc in store.iterate(
            ITEMS,
            where=[("bucket", "eq", BUCKET_RECENT), ("updated_at", "lt", before)],
        ):
            if removed >= limit:
                break
            if doc.data.get("unread") and not doc.data.get("closed"):
                continue  # unread and open: kept
            try:
                store.delete(ITEMS, doc.id, if_version=doc.version)
            except (VersionConflict, DocumentNotFound):
                continue  # changed since: the next run decides
            removed += 1
        return removed

    # -- preferences ---------------------------------------------------------------------

    def get_preferences(self, recipient: str) -> Preferences | None:
        try:
            doc = self._store().get(PREFERENCES, recipient)
        except DocumentNotFound:
            return None
        categories = doc.data.get("categories") or {}
        assert isinstance(categories, dict)
        return Preferences(
            {
                name: Switches(
                    email=bool(value.get("email")), push=bool(value.get("push"))
                )  # type: ignore[union-attr]
                for name, value in categories.items()
                if isinstance(value, dict)
            }
        )

    def put_preferences(self, recipient: str, preferences: Preferences) -> None:
        self._store().put(
            PREFERENCES,
            recipient,
            {
                "categories": {
                    name: {"email": s.email, "push": s.push}
                    for name, s in preferences.categories.items()
                }
            },
        )

    # -- devices ------------------------------------------------------------------------------

    def list_devices(self, recipient: str) -> list[PushDevice]:
        rows = [
            _device(d.id, d.data, d.version)
            for d in self._store().iterate(
                DEVICES, where=[("recipient", "eq", recipient)]
            )
        ]
        return sorted(rows, key=lambda d: (d.added_at, d.id))

    def get_device(self, recipient: str, device_id: str) -> PushDevice | None:
        try:
            doc = self._store().get(DEVICES, device_id)
        except DocumentNotFound:
            return None
        device = _device(doc.id, doc.data, doc.version)
        return device if device.recipient == recipient else None

    def put_device(self, device: PushDevice) -> PushDevice:
        doc = self._store().put(DEVICES, device.id, _device_data(device))
        return _device(doc.id, doc.data, doc.version)

    def update_device(self, device: PushDevice) -> PushDevice:
        current = self.get_device(device.recipient, device.id)
        if current is None:
            raise StoreConflict(device.id)  # removed (or another user's)
        try:
            doc = self._store().put(
                DEVICES, device.id, _device_data(device), if_version=device.version
            )
        except (VersionConflict, DocumentNotFound) as exc:
            raise StoreConflict(device.id) from exc
        return _device(doc.id, doc.data, doc.version)

    def remove_device(self, recipient: str, device_id: str) -> bool:
        if self.get_device(recipient, device_id) is None:
            return False
        try:
            self._store().delete(DEVICES, device_id)
        except DocumentNotFound:
            return False
        return True
