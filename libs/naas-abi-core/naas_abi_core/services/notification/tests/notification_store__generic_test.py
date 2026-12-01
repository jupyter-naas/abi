"""The contract every notification store passes: in memory, and on the
Document Service (SQLite, and PostgreSQL with DOCUMENT_TEST_POSTGRES_DSN)."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.notification.adapters.secondary.NotificationDocumentStore import (
    NAMESPACE,
    NotificationDocumentStore,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (
    NotificationMemoryStore,
)
from naas_abi_core.services.notification.NotificationPorts import (
    AGENT_FINISHED,
    NEEDS_YOU,
    Counts,
    Notification,
    Preferences,
    PushDevice,
    StoreConflict,
    Switches,
    item_id,
)

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _postgres_store():
    dsn = os.environ.get("DOCUMENT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set DOCUMENT_TEST_POSTGRES_DSN to run on PostgreSQL documents")
    from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterPostgreSQL import (
        DocumentSecondaryAdapterPostgreSQL,
    )

    adapter = DocumentSecondaryAdapterPostgreSQL(
        dsn=dsn, schema="notification_test_" + uuid4().hex
    )
    return DocumentService._for_engine(adapter), adapter


@pytest.fixture(params=["memory", "document_sqlite", "document_postgresql"])
def store(request, tmp_path):
    if request.param == "memory":
        yield NotificationMemoryStore()
        return
    if request.param == "document_sqlite":
        adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
        root = DocumentService._for_engine(adapter)
    else:
        root, adapter = _postgres_store()
    store = NotificationDocumentStore()
    store.wire_services(SimpleNamespace(document=root))
    yield store
    adapter.close()


def item(
    recipient: str = "bob",
    key: str = "k1",
    *,
    category: str = NEEDS_YOU,
    created: datetime = T0,
    source: str = "engine",
    updated: datetime | None = None,
    **values,
) -> Notification:
    return Notification(
        id=item_id(recipient, source, key),
        source=source,
        recipient=recipient,
        category=category,
        key=key,
        title="Approve the plan",
        body="A short body",
        link="/workspace/w1/tasks/1",
        created_at=created,
        updated_at=updated or created,
        **values,
    )


def test_a_put_is_create_only_at_version_zero_then_compare_and_set(store):
    first = store.put(item())
    assert first.version >= 1
    assert store.get(first.id) == first
    with pytest.raises(StoreConflict):
        store.put(item())  # version 0: create-only
    second = store.put(first.changed(title="New title"))
    assert second.title == "New title" and second.version > first.version
    with pytest.raises(StoreConflict):
        store.put(first.changed(title="Stale"))
    assert store.get("missing") is None


def test_every_field_is_kept(store):
    kept = store.put(
        item(
            category=AGENT_FINISHED,
            container="abi:nexus:organization/o/workspace/w",
            source="engine",
            closable_by_recipient=True,
            read_at=T0 + timedelta(minutes=1),
            closed_at=T0 + timedelta(minutes=2),
            email_due_at=T0 + timedelta(minutes=15),
            emailed_at=T0 + timedelta(minutes=16),
            email_attempts=2,
        )
    )
    read = store.get(kept.id)
    assert read == kept
    assert read.created_at.tzinfo is not None


def test_the_two_inbox_lists_and_their_pages(store):
    for n in range(5):
        store.put(item(key=f"wait{n}", created=T0 + timedelta(minutes=n)))
        store.put(
            item(
                key=f"done{n}",
                category=AGENT_FINISHED,
                created=T0 + timedelta(minutes=n),
            )
        )
    store.put(item(key="closed", closed_at=T0, created=T0 + timedelta(hours=1)))
    store.put(item("carol", key="wait0"))

    first = store.list_items(
        "bob", "needs_you", newest_first=False, limit=3, cursor=None
    )
    assert [i.key for i in first.items] == ["wait0", "wait1", "wait2"]
    assert first.cursor is not None
    rest = store.list_items(
        "bob", "needs_you", newest_first=False, limit=3, cursor=first.cursor
    )
    assert [i.key for i in rest.items] == ["wait3", "wait4"]
    assert rest.cursor is None

    recent = store.list_items("bob", "recent", newest_first=True, limit=10, cursor=None)
    assert [i.key for i in recent.items] == [
        "closed",
        "done4",
        "done3",
        "done2",
        "done1",
        "done0",
    ]


def test_open_items_by_key_for_every_recipient(store):
    for who in ("bob", "carol", "dave"):
        store.put(item(who, key="approve-1"))
    store.put(item("erin", key="approve-1", closed_at=T0))
    store.put(item("bob", key="other"))
    store.put(item("bob", key="approve-1", source="module/other"))
    found = store.open_with_key("approve-1", "engine")
    assert sorted(i.recipient for i in found) == ["bob", "carol", "dave"]
    assert {i.source for i in found} == {"engine"}
    [other] = store.open_with_key("approve-1", "module/other")
    assert other.recipient == "bob" and other.id != found[0].id


def test_counts_and_unread(store):
    store.put(item(key="w1"))
    store.put(item(key="w2", read_at=T0))
    store.put(item(key="w3", closed_at=T0))  # closed: neither
    store.put(item(key="n1", category=AGENT_FINISHED))
    store.put(item(key="n2", category=AGENT_FINISHED, read_at=T0))
    assert store.counts("bob") == Counts(open_waits=2, unread=2)
    assert store.counts("nobody") == Counts(open_waits=0, unread=0)
    assert sorted(i.key for i in store.unread("bob", 10)) == ["n1", "w1", "w3"]


def test_email_due(store):
    store.put(item(key="later", email_due_at=T0 + timedelta(minutes=30)))
    store.put(item(key="due2", email_due_at=T0 + timedelta(minutes=10)))
    store.put(item(key="due1", email_due_at=T0 + timedelta(minutes=5)))
    store.put(item(key="none"))
    due = store.email_due(T0 + timedelta(minutes=15), 10)
    assert [i.key for i in due] == ["due1", "due2"]
    assert [i.key for i in store.email_due(T0 + timedelta(minutes=15), 1)] == ["due1"]


def test_remove_old_keeps_open_waits_and_unread_items(store):
    old = T0 - timedelta(days=100)
    store.put(item(key="old-read", category=AGENT_FINISHED, created=old, read_at=old))
    store.put(item(key="old-closed", created=old, closed_at=old))
    store.put(item(key="old-open-wait", created=old, read_at=old))
    store.put(item(key="old-unread", category=AGENT_FINISHED, created=old))
    store.put(item(key="new-read", category=AGENT_FINISHED, read_at=T0))
    # A wait open for months, closed today: its age is from its last change.
    store.put(item(key="long-wait-closed-now", created=old, updated=T0, closed_at=T0))
    assert store.remove_old(T0 - timedelta(days=90), 100) == 2
    left = {
        i.key
        for i in store.list_items(
            "bob", "recent", newest_first=True, limit=10, cursor=None
        ).items
    }
    left |= {
        i.key
        for i in store.list_items(
            "bob", "needs_you", newest_first=False, limit=10, cursor=None
        ).items
    }
    assert left == {"old-open-wait", "old-unread", "new-read", "long-wait-closed-now"}


def test_preferences(store):
    assert store.get_preferences("bob") is None
    store.put_preferences(
        "bob", Preferences({NEEDS_YOU: Switches(email=False, push=True)})
    )
    assert store.get_preferences("bob") == Preferences(
        {NEEDS_YOU: Switches(email=False, push=True)}
    )
    assert store.get_preferences("carol") is None


def test_devices_belong_to_their_recipient(store):
    device = PushDevice(
        id="d1",
        recipient="bob",
        endpoint="https://fcm.googleapis.com/fcm/send/x",
        p256dh="key",
        auth="auth",
        label="Laptop",
        added_at=T0,
        application_server_key="vapid",
    )
    kept = store.put_device(device)
    assert store.list_devices("bob") == [kept]
    assert store.get_device("bob", "d1") == kept
    assert store.get_device("carol", "d1") is None
    assert store.list_devices("carol") == []
    assert not store.remove_device("carol", "d1")
    updated = store.put_device(kept.__class__(**{**kept.__dict__, "failures": 2}))
    assert store.get_device("bob", "d1").failures == 2 == updated.failures
    assert store.remove_device("bob", "d1")
    assert store.list_devices("bob") == []


def test_document_store_uses_its_own_namespace(tmp_path):
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    root = DocumentService._for_engine(adapter)
    store = NotificationDocumentStore()
    store.wire_services(SimpleNamespace(document=root))
    store.put(item())
    assert NAMESPACE in root.namespaces()
    assert NAMESPACE.startswith("naas_abi_core.")  # sealed to the engine
    adapter.close()


def test_update_device_never_brings_back_a_removed_device(store):
    device = store.put_device(
        PushDevice(
            id="d1",
            recipient="bob",
            endpoint="https://fcm.googleapis.com/fcm/send/x",
            p256dh="key",
            auth="auth",
            label="Laptop",
            added_at=T0,
        )
    )
    updated = store.update_device(
        device.__class__(**{**device.__dict__, "failures": 1})
    )
    assert updated.failures == 1 and updated.version > device.version
    with pytest.raises(StoreConflict):
        store.update_device(device)  # stale version
    assert store.remove_device("bob", "d1")
    with pytest.raises(StoreConflict):
        store.update_device(updated)
    assert store.list_devices("bob") == []
