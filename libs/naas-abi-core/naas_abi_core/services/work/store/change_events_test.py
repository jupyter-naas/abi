"""The change events of the work store, on SQLite and PostgreSQL: each committed write of a project's or a
workspace's documents, and of an organisation's documents of one person, puts one event in the outbox, in its batch; a
refused write puts none; a write sent one document at a time puts the event of each partition with its last write
there; the relay publishes it on the work namespace's outbox topic, with the partition as the routing key. A document of
one person names that person."""

import json

import pytest

from naas_abi_core.services.document.DocumentOutboxRelay import DocumentOutboxRelay
from naas_abi_core.services.document.DocumentPort import (
    MAX_BATCH_ENTRIES,
    MAX_EVENT_PAYLOAD_BYTES,
    IDocumentOutbox,
    VersionConflict,
    document_size,
    outbox_route,
    outbox_topic,
)
from naas_abi_core.services.work.store.change_events import (
    EVENT_TYPE,
    Change,
    OutboxChangeEvents,
)
from naas_abi_core.services.work.store.documents import (
    NAMESPACE,
    Collection,
    Delete,
    Partition,
    Put,
    WorkStore,
)

pytestmark = pytest.mark.anyio

CARDS = Collection("cards", "project")
BODIES = Collection("bodies", "project")
WORKFLOWS = Collection("flows", "workspace")
SETTINGS = Collection("org_settings", "organisation")
PROJECTS = Collection("projects", "workspace")


def _owner(document_id, data):
    """A document's person: its `owner` field's; else its id's last part (`<thing>:<person>`)."""
    if data is not None:
        return data.get("owner")
    return document_id.rpartition(":")[2] or None


CHATS = Collection("chats", None, person=_owner)
P = Partition.project(7)
Q = Partition.project(8)
W = Partition.workspace("w1")


def outbox(store: WorkStore, partition: Partition) -> list[dict]:
    adapter = store.documents.adapter
    assert isinstance(adapter, IDocumentOutbox)
    found = []
    for event in adapter.outbox_events(NAMESPACE, partition.value, 1000):
        assert (event.type, event.delivery) == (EVENT_TYPE, "publish")
        found.append(event.payload)
    return found


@pytest.fixture
async def store(work_store) -> WorkStore:
    # Project 7 is in workspace w1, project 8 in w2: an event names its project's workspace.
    await work_store.put(PROJECTS, "7", W, {"project": 7})
    await work_store.put(
        PROJECTS, "8", Partition.workspace("w2"), {"project": 8, "workspace": "w2"}
    )
    adapter = work_store.documents.adapter
    for partition in (W, Partition.workspace("w2")):
        adapter.delete_outbox_events(NAMESPACE, partition.value, 10**9)
    return work_store


async def test_a_put_puts_one_event_naming_its_document_and_version(store):
    await store.put(CARDS, "t1", P, {"title": "Login"}, if_version=0)
    await store.put(CARDS, "t1", P, {"title": "Login page"}, if_version=1)
    await store.put(CARDS, "t2", P, {"title": "Logout"})

    assert outbox(store, P) == [
        {
            "workspace": "w1",
            "project": 7,
            "documents": [{"collection": "cards", "id": "t1", "version": 1}],
        },
        {
            "workspace": "w1",
            "project": 7,
            "documents": [{"collection": "cards", "id": "t1", "version": 2}],
        },
        # A put that replaces whatever is there names no version.
        {
            "workspace": "w1",
            "project": 7,
            "documents": [{"collection": "cards", "id": "t2"}],
        },
    ]


async def test_a_delete_puts_its_event_and_one_of_nothing_puts_none(store):
    await store.put(CARDS, "t1", P, {"title": "Login"})
    adapter = store.documents.adapter
    adapter.delete_outbox_events(NAMESPACE, P.value, 10**9)

    await store.delete(CARDS, "t1")
    await store.delete(CARDS, "t1")

    assert outbox(store, P) == [
        {
            "workspace": "w1",
            "project": 7,
            "documents": [{"collection": "cards", "id": "t1", "deleted": True}],
        }
    ]


async def test_a_refused_write_puts_no_event(store):
    await store.put(CARDS, "t1", P, {"title": "Login"}, if_version=0)
    store.documents.adapter.delete_outbox_events(NAMESPACE, P.value, 10**9)

    with pytest.raises(VersionConflict):
        await store.put(CARDS, "t1", P, {"title": "Stale"}, if_version=0)
    with pytest.raises(VersionConflict):
        await store.write(
            [
                Put(BODIES, "b1", P, {"text": "New"}, if_version=0),
                Put(CARDS, "t1", P, {"title": "Stale"}, if_version=7),
            ]
        )
    with pytest.raises(VersionConflict):
        await store.delete(CARDS, "t1", if_version=9)

    assert outbox(store, P) == []
    assert await store.get(BODIES, "b1") is None


async def test_a_batch_of_writes_puts_one_event_naming_them_all(store):
    await store.write(
        [
            Put(BODIES, "b1", P, {"text": "Fix it"}, if_version=0),
            Put(CARDS, "t1", P, {"title": "Login"}, if_version=0),
            Delete(CARDS, "t0", P),
        ]
    )

    assert outbox(store, P) == [
        {
            "workspace": "w1",
            "project": 7,
            "documents": [
                {"collection": "bodies", "id": "b1", "version": 1},
                {"collection": "cards", "id": "t1", "version": 1},
                {"collection": "cards", "id": "t0", "deleted": True},
            ],
        }
    ]


async def test_the_atomic_batch_adds_the_change_event_to_its_own(store):
    from naas_abi_core.services.document.DocumentPort import Event

    await store.batch(
        P,
        [Put(CARDS, "t1", P, {"title": "Login"}, if_version=0)],
        events=[Event("task.created", {"task": 1})],
    )

    adapter = store.documents.adapter
    events = adapter.outbox_events(NAMESPACE, P.value, 10)
    assert [e.type for e in events] == ["task.created", EVENT_TYPE]
    # It is one more entry of the batch.
    with pytest.raises(ValueError, match="at most"):
        await store.batch(
            P,
            [
                Put(CARDS, f"n{n}", P, {"n": n}, if_version=0)
                for n in range(MAX_BATCH_ENTRIES)
            ],
        )


async def test_a_write_across_partitions_puts_each_event_with_its_last_write_there(
    store,
):
    await store.put(CARDS, "t8", Q, {"title": "Old"})
    store.documents.adapter.delete_outbox_events(NAMESPACE, Q.value, 10**9)
    await store.write(
        [
            Put(CARDS, "t1", P, {"title": "Moved"}, if_version=0),
            Put(BODIES, "b1", P, {"text": "Moved"}, if_version=0),
            Delete(CARDS, "t8", Q),
            Put(WORKFLOWS, "f1", W, {"name": "Standard"}, if_version=0),
        ]
    )

    assert outbox(store, P) == [
        {
            "workspace": "w1",
            "project": 7,
            "documents": [
                {"collection": "cards", "id": "t1", "version": 1},
                {"collection": "bodies", "id": "b1", "version": 1},
            ],
        }
    ]
    assert outbox(store, Q) == [
        {
            "workspace": "w2",
            "project": 8,
            "documents": [{"collection": "cards", "id": "t8", "deleted": True}],
        }
    ]
    assert outbox(store, W) == [
        {
            "workspace": "w1",
            "project": None,
            "documents": [{"collection": "flows", "id": "f1", "version": 1}],
        }
    ]


async def test_a_write_over_the_limit_puts_one_event_with_its_last_document(store):
    count = MAX_BATCH_ENTRIES  # with its event, one entry too many for a batch
    versions = await store.write(
        [Put(CARDS, f"t{n}", P, {"n": n}, if_version=0) for n in range(count)]
    )

    assert versions == [1] * count
    [event] = outbox(store, P)
    assert len(event["documents"]) == count
    assert event["documents"][-1] == {
        "collection": "cards",
        "id": f"t{count - 1}",
        "version": 1,
    }


async def test_a_stop_before_the_last_write_of_a_partition_leaves_no_event(store):
    await store.put(CARDS, "t9", P, {"title": "Taken"}, if_version=0)
    await store.put(CARDS, "t8", Q, {"title": "Old"})
    for partition in (P, Q):
        store.documents.adapter.delete_outbox_events(NAMESPACE, partition.value, 10**9)

    with pytest.raises(VersionConflict):
        await store.write(
            [
                Put(BODIES, "b1", P, {"text": "Kept"}, if_version=0),
                Delete(CARDS, "t8", Q),
                Put(CARDS, "t9", P, {"title": "Other"}, if_version=0),
            ]
        )

    # The body stays written, as `write` says; its event was to go with the card.
    assert await store.get(BODIES, "b1") is not None
    assert outbox(store, P) == []
    assert len(outbox(store, Q)) == 1


async def test_no_event_for_an_organisation_the_platform_or_a_counter(store):
    org = Partition.organisation("o1")
    await store.put(SETTINGS, "o1", org, {"text": "Hello"})
    await store.put(CHATS, "c1", Partition.platform(), {"owner": "usr_ann"})
    await store.next_number(P, "notes")
    await store.next_number(Partition.platform(), "tasks")

    assert outbox(store, org) == []
    assert outbox(store, P) == []
    assert outbox(store, Partition.platform()) == []


async def test_a_document_of_one_person_names_them(store):
    await store.put(CHATS, "c2:usr_bob", W, {"owner": "usr_bob"})
    store.documents.adapter.delete_outbox_events(NAMESPACE, W.value, 10**9)
    await store.put(CHATS, "c1", P, {"owner": "usr_ann"}, if_version=0)
    await store.delete(CHATS, "c2:usr_bob")
    await store.put(CHATS, "c3", W, {"text": "no owner"})

    assert outbox(store, P) == [
        {
            "workspace": "w1",
            "project": 7,
            "documents": [
                {"collection": "chats", "id": "c1", "version": 1, "person": "usr_ann"}
            ],
        }
    ]
    assert outbox(store, W) == [
        {
            "workspace": "w1",
            "project": None,
            "documents": [
                {
                    "collection": "chats",
                    "id": "c2:usr_bob",
                    "deleted": True,
                    "person": "usr_bob",
                }
            ],
        },
        {
            "workspace": "w1",
            "project": None,
            "documents": [{"collection": "chats", "id": "c3"}],
        },
    ]


async def test_an_organisation_event_names_only_the_documents_of_a_person(store):
    org = Partition.organisation("o1")
    await store.write(
        [
            Put(SETTINGS, "o1", org, {"text": "Hello"}),
            Put(CHATS, "c1", org, {"owner": "usr_ann"}),
        ]
    )
    await store.put(SETTINGS, "o1", org, {"text": "Bye"})

    assert outbox(store, org) == [
        {
            "workspace": None,
            "project": None,
            "organisation": "o1",
            "documents": [{"collection": "chats", "id": "c1", "person": "usr_ann"}],
        }
    ]


async def test_a_person_that_cannot_be_read_names_no_one(store):
    def broken(document_id, data):
        raise KeyError("owner")

    odd = Collection("odd", None, person=broken)
    await store.put(odd, "x", P, {"text": "Hi"})
    await store.put(odd, "y", Partition.organisation("o1"), {"text": "Hi"})

    assert outbox(store, P)[0]["documents"] == [{"collection": "odd", "id": "x"}]
    assert outbox(store, Partition.organisation("o1")) == []


async def test_the_relay_publishes_it_on_the_work_topic_by_partition(store):
    await store.put(CARDS, "t1", P, {"title": "Login"}, if_version=0)
    await store.put(WORKFLOWS, "f1", W, {"name": "Standard"}, if_version=0)

    class Bus:
        def __init__(self) -> None:
            self.sent: list[tuple[str, str, dict]] = []

        def publish(self, topic, routing_key, payload):
            self.sent.append((topic, routing_key, json.loads(payload)))

        def enqueue(self, topic, routing_key, payload):  # pragma: no cover
            raise AssertionError("change events are published")

    bus = Bus()
    adapter = store.documents.adapter
    relay = DocumentOutboxRelay(adapter, adapter, bus)
    try:
        relay.run_once()
    finally:
        relay.stop()

    topic = outbox_topic(NAMESPACE)
    assert topic == "abi.document.outbox.naas_abi_core~2Eservices~2Ework"
    sent = {
        routing_key: envelope
        for sent_topic, routing_key, envelope in bus.sent
        if sent_topic == topic
    }
    project_key = outbox_route(NAMESPACE, P.value)[1]
    workspace_key = outbox_route(NAMESPACE, W.value)[1]
    assert sent[project_key]["partition"] == "project:7"
    assert sent[project_key]["payload"]["documents"] == [
        {"collection": "cards", "id": "t1", "version": 1}
    ]
    assert sent[workspace_key]["payload"]["project"] is None
    assert outbox(store, P) == []


def test_an_organisation_payload_too_large_names_no_document():
    changes = [
        Change("coordinator_log", f"o1:{n}", n, person="usr_ann")
        for n in range(1, 3000)
    ]

    event = OutboxChangeEvents().event(Partition.organisation("o1"), None, changes)

    assert event is not None
    assert event.payload == {
        "workspace": None,
        "project": None,
        "organisation": "o1",
        "documents": [],
        "all": True,
    }


def test_a_payload_too_large_names_no_document():
    changes = [Change("task_cards", f"{n:08d}", n) for n in range(3000)]

    event = OutboxChangeEvents().event(P, "w1", changes)

    assert event is not None
    assert event.payload == {
        "workspace": "w1",
        "project": 7,
        "documents": [],
        "all": True,
    }
    assert document_size("", event.payload) <= MAX_EVENT_PAYLOAD_BYTES
