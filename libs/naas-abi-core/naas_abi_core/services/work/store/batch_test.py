"""The atomic batch of the work store, on SQLite and PostgreSQL: one partition, all or none, its change events in the
outbox in the same transaction, safe to repeat after a reply that was lost, and refused before any I/O when it
cannot be one batch."""

import pytest

from naas_abi_core.services.document.DocumentPort import (
    MAX_BATCH_ENTRIES,
    DocumentStorageError,
    Event,
    IDocumentOutbox,
    PartitionMismatch,
    VersionConflict,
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


@pytest.fixture
def work_store(document_root) -> WorkStore:
    """Without change events: these tests count the events their own batches give (`change_events_test.py` tests
    the store's)."""
    return WorkStore(document_root.for_namespace(NAMESPACE))


BODIES = Collection("bodies", "project")
CARDS = Collection("cards", "project")
P = Partition.project(7)
Q = Partition.project(8)


class Records:
    """A document service that records each call it takes."""

    def __init__(self, documents) -> None:
        self._documents = documents
        self.calls: list[str] = []

    def __getattr__(self, name):
        found = getattr(self._documents, name)
        if not callable(found):
            return found

        def call(*args, **kwargs):
            self.calls.append(name)
            return found(*args, **kwargs)

        return call


class LosesReplies:
    """A document service whose batches commit, then lose their reply."""

    def __init__(self, documents) -> None:
        self._documents = documents

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def batch(self, *args, **kwargs):
        self._documents.batch(*args, **kwargs)
        raise DocumentStorageError("The connection closed before the reply.")


def outbox(store: WorkStore, partition: Partition = P) -> list[tuple[str, dict]]:
    adapter = store.documents.adapter
    assert isinstance(adapter, IDocumentOutbox)
    return [
        (event.type, event.payload)
        for event in adapter.outbox_events(NAMESPACE, partition.value, 1000)
    ]


async def _state(store: WorkStore) -> dict:
    return {
        collection.name: {
            stored.id: (stored.data, stored.version)
            for stored in await store.all(collection)
        }
        for collection in (BODIES, CARDS)
    }


def new_task() -> list:
    return [
        Put(BODIES, "t1", P, {"description": "Fix the login"}, if_version=0),
        Put(CARDS, "t1", P, {"title": "Login"}, if_version=0),
        Delete(CARDS, "t0", P),
    ]


async def test_a_batch_writes_all_its_writes_and_gives_each_put_its_version(
    work_store,
):
    await work_store.put(CARDS, "t0", P, {"title": "Old"})

    versions = await work_store.batch(P, new_task())

    assert versions == [1, 1, None]
    assert await _state(work_store) == {
        "bodies": {"t1": ({"description": "Fix the login", "project": 7}, 1)},
        "cards": {"t1": ({"title": "Login", "project": 7}, 1)},
    }


async def test_a_refusal_in_the_middle_of_a_batch_writes_nothing_and_names_its_write(
    work_store,
):
    version = await work_store.put(CARDS, "t0", P, {"title": "Old"})
    before = await _state(work_store)

    with pytest.raises(VersionConflict) as refused:
        await work_store.batch(
            P,
            [
                Put(BODIES, "t1", P, {"description": "New"}, if_version=0),
                Put(CARDS, "t0", P, {"title": "Stale"}, if_version=version + 3),
                Put(CARDS, "t2", P, {"title": "Other"}, if_version=0),
            ],
        )

    assert refused.value.index == 1
    assert str(refused.value).startswith("Batch operation 1")
    assert await _state(work_store) == before


async def test_a_refusal_after_writes_that_hold_their_result_names_its_place_in_the_writes(
    work_store,
):
    await work_store.put(BODIES, "t1", P, {"description": "Same"})
    version = await work_store.put(CARDS, "t0", P, {"title": "Old"})
    before = await _state(work_store)

    with pytest.raises(VersionConflict) as refused:
        await work_store.batch(
            P,
            [
                # Holds its result already: dropped, and the rest sent again.
                Put(BODIES, "t1", P, {"description": "Same"}, if_version=0),
                Put(CARDS, "t0", P, {"title": "Stale"}, if_version=version + 3),
            ],
        )

    assert refused.value.index == 1
    assert str(refused.value).startswith("Batch operation 1")
    assert await _state(work_store) == before


async def test_a_batch_sent_again_after_its_reply_was_lost_writes_nothing_twice(
    work_store,
):
    await work_store.put(CARDS, "t0", P, {"title": "Old"})
    events = [Event("task.created", {"task": 1})]
    losing = WorkStore(LosesReplies(work_store.documents))

    with pytest.raises(DocumentStorageError):
        await losing.batch(P, new_task(), events)
    written = await _state(work_store)
    versions = await work_store.batch(P, new_task(), events)
    again = await work_store.write(new_task())

    assert versions == again == [1, 1, None]
    assert await _state(work_store) == written
    assert outbox(work_store) == [("task.created", {"task": 1})]


async def test_a_versioned_write_repeated_after_it_went_through_counts_as_done(
    work_store,
):
    version = await work_store.put(CARDS, "t1", P, {"stage": "ready"})
    move = [
        Put(CARDS, "t1", P, {"stage": "review"}, if_version=version),
        Delete(BODIES, "t9", P, if_version=4),
    ]

    first = await work_store.batch(P, move)
    again = await work_store.batch(P, move)

    assert first == again == [version + 1, None]


async def test_a_batch_puts_its_events_in_the_outbox_in_its_transaction(work_store):
    await work_store.batch(
        P,
        [Put(CARDS, "t1", P, {"title": "Login"}, if_version=0)],
        [
            Event("task.created", {"task": 1}),
            Event("task.queued", {"task": 1}, delivery="enqueue"),
        ],
    )

    with pytest.raises(VersionConflict):
        await work_store.batch(
            P,
            [Put(CARDS, "t1", P, {"title": "Other"}, if_version=0)],
            [Event("task.created", {"task": 2})],
        )

    assert outbox(work_store) == [
        ("task.created", {"task": 1}),
        ("task.queued", {"task": 1}),
    ]


@pytest.mark.parametrize(
    "writes",
    [
        pytest.param(
            [
                Put(CARDS, "t1", P, {"title": "Here"}),
                Put(CARDS, "t2", Q, {"title": "There"}),
            ],
            id="two partitions",
        ),
        pytest.param([Delete(CARDS, "t2", Q)], id="a delete of another partition"),
        pytest.param(
            [Put(CARDS, f"t{n}", P, {"n": n}) for n in range(MAX_BATCH_ENTRIES + 1)],
            id="too many entries",
        ),
        pytest.param(
            [
                Put(CARDS, "t1", P, {"text": "x" * 1_100_000}),
                Put(CARDS, "t2", P, {"text": "y" * 1_100_000}),
            ],
            id="too many bytes",
        ),
        pytest.param(
            [Delete(CARDS, "t1", P, must_exist=True)],
            id="a must-exist delete without a version",
        ),
    ],
)
async def test_a_batch_that_cannot_be_one_fails_clearly_before_any_io(
    work_store, writes
):
    recording = Records(work_store.documents)

    with pytest.raises(ValueError, match="[Bb]atch"):
        await WorkStore(recording).batch(P, writes)

    assert recording.calls == []


async def test_a_batch_with_too_many_entries_counts_its_events(work_store):
    recording = Records(work_store.documents)
    writes = [Put(CARDS, f"t{n}", P, {"n": n}) for n in range(MAX_BATCH_ENTRIES)]

    with pytest.raises(ValueError, match="at most 100 entries"):
        await WorkStore(recording).batch(P, writes, [Event("cards.added")])

    assert recording.calls == []


async def test_a_batch_refuses_a_document_another_partition_holds(work_store):
    await work_store.put(CARDS, "t1", Q, {"title": "There"})

    with pytest.raises(PartitionMismatch) as refused:
        await work_store.batch(
            P,
            [
                Put(BODIES, "t1", P, {"description": "Here"}),
                Put(CARDS, "t1", P, {"title": "Here"}),
            ],
        )

    assert refused.value.index == 1
    assert await work_store.get(BODIES, "t1") is None


async def test_a_must_exist_delete_with_its_version_is_refused_when_it_is_gone(
    work_store,
):
    version = await work_store.put(CARDS, "t0", P, {"title": "Old"})
    gone = [Delete(CARDS, "t0", P, if_version=version, must_exist=True)]

    assert await work_store.batch(P, gone) == [None]
    with pytest.raises(VersionConflict):
        await work_store.batch(P, gone)


async def test_a_batch_whose_writes_another_writer_made_returns_and_sends_no_events(
    work_store,
):
    """The limit of a repeat: writes that hold their result say nothing of the events. Here another writer wrote the
    same data, with no events, so this call's events are not sent. A caller gives events that its writes make sure
    of (data that only its change writes)."""
    await work_store.batch(P, [Put(CARDS, "t1", P, {"title": "Login"}, if_version=0)])

    versions = await work_store.batch(
        P,
        [Put(CARDS, "t1", P, {"title": "Login"}, if_version=0)],
        [Event("task.created", {"task": 1})],
    )

    assert versions == [1]
    assert outbox(work_store) == []
