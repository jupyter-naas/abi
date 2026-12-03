"""The multi-document write, on SQLite and PostgreSQL: a fixed order, and a repeat after a stop completes the work
without writing anything twice. Writes of one partition that fit one batch go as one batch, all or none; the others
(here: the old card in another partition) go one document at a time."""

import pytest

from naas_abi_core.services.document.DocumentPort import (
    MAX_BATCH_ENTRIES,
    PartitionMismatch,
    VersionConflict,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Delete,
    Partition,
    Put,
    WorkStore,
)

pytestmark = pytest.mark.anyio

BODIES = Collection("bodies", "project")
CARDS = Collection("cards", "project")
P = Partition.project(7)
Q = Partition.project(8)
# Where the old card lives: in the task's partition, the write is one batch; in another one, one document at a time.
OLD = pytest.mark.parametrize("old", [P, Q], ids=["one batch", "one at a time"])


class Stopped(Exception):
    """The process stopped between two writes."""


class StopsAfter:
    """The document service of a process that stops after `writes` writes. A batch is all or none: it stops before
    it when no write is left, else it commits and the process stops before its reply when it took the last ones."""

    def __init__(self, documents, writes: int) -> None:
        self._documents = documents
        self._left = writes
        self.calls: list[str] = []

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, *args, **kwargs):
        return self._write("put", self._documents.put, *args, **kwargs)

    def delete(self, *args, **kwargs):
        return self._write("delete", self._documents.delete, *args, **kwargs)

    def batch(self, partition, operations, **kwargs):
        self.calls.append("batch")
        if self._left == 0:
            raise Stopped()
        documents = self._documents.batch(partition, operations, **kwargs)
        if self._left < len(operations):
            raise Stopped()
        self._left -= len(operations)
        return documents

    def _write(self, name, write, *args, **kwargs):
        self.calls.append(name)
        if self._left == 0:
            raise Stopped()
        self._left -= 1
        return write(*args, **kwargs)


def new_task(old: Partition) -> list:
    """A task's body, then its card, both create-only; then the old card of the task it replaces goes."""
    return [
        Put(BODIES, "t1", P, {"description": "Fix the login"}, if_version=0),
        Put(CARDS, "t1", P, {"title": "Login", "stage": "ready"}, if_version=0),
        Delete(CARDS, "t0", old),
    ]


async def _state(store: WorkStore) -> dict:
    return {
        collection.name: {
            stored.id: (stored.data, stored.version)
            for stored in await store.all(collection)
        }
        for collection in (BODIES, CARDS)
    }


DONE = {
    "bodies": {"t1": ({"description": "Fix the login", "project": 7}, 1)},
    "cards": {"t1": ({"title": "Login", "stage": "ready", "project": 7}, 1)},
}


@OLD
async def test_the_writes_go_in_the_order_given_and_give_each_put_its_version(
    work_store, old
):
    await work_store.put(CARDS, "t0", old, {"title": "Old"})
    recording = StopsAfter(work_store.documents, 10)

    versions = await WorkStore(recording).write(new_task(old))

    assert versions == [1, 1, None]
    assert await _state(work_store) == DONE
    assert recording.calls == (["batch"] if old == P else ["put", "put", "delete"])


@OLD
@pytest.mark.parametrize("stop_after", [0, 1, 2])
async def test_a_repeat_after_a_stop_between_two_writes_completes_the_work_once(
    work_store, old, stop_after
):
    await work_store.put(CARDS, "t0", old, {"title": "Old"})
    stopping = WorkStore(StopsAfter(work_store.documents, stop_after))

    with pytest.raises(Stopped):
        await stopping.write(new_task(old))
    written = await _state(work_store)
    # What the stop left is a prefix of the writes, in their order: the body before the card.
    assert ("t1" in written["cards"]) <= ("t1" in written["bodies"])
    if old == P:
        # One batch: all of it or none.
        assert ("t1" in written["bodies"]) == ("t0" not in written["cards"])

    versions = await work_store.write(new_task(old))
    again = await work_store.write(new_task(old))

    assert versions == again == [1, 1, None]
    assert await _state(work_store) == DONE


async def test_a_cas_write_repeated_after_it_went_through_counts_as_done(work_store):
    version = await work_store.put(CARDS, "t1", P, {"stage": "ready"})
    move = [
        Put(CARDS, "t1", P, {"stage": "review"}, if_version=version),
        Put(BODIES, "t1", P, {"moves": 1}),
    ]

    first = await work_store.write(move)
    again = await work_store.write(move)

    assert first[0] == again[0] == version + 1  # the card moved once
    assert (await work_store.get(CARDS, "t1")).data["stage"] == "review"


async def test_a_write_that_finds_other_data_in_one_batch_writes_nothing(work_store):
    await work_store.put(CARDS, "t1", P, {"title": "Someone else's"})
    before = await _state(work_store)

    with pytest.raises(VersionConflict) as refused:
        await work_store.write(new_task(P))

    assert refused.value.index == 1
    assert await _state(work_store) == before


async def test_a_write_that_finds_other_data_one_at_a_time_stops_the_writes_after_it(
    work_store,
):
    await work_store.put(CARDS, "t0", Q, {"title": "Old"})
    await work_store.put(CARDS, "t1", P, {"title": "Someone else's"})

    with pytest.raises(VersionConflict) as refused:
        await work_store.write(new_task(Q))

    assert refused.value.index == 1
    written = await _state(work_store)
    assert set(written["bodies"]) == {"t1"}
    assert written["cards"]["t1"][0]["title"] == "Someone else's"
    assert "t0" in written["cards"]


async def test_a_stale_version_in_the_middle_of_one_batch_leaves_no_half_state(
    work_store,
):
    version = await work_store.put(CARDS, "t0", P, {"title": "Old"})
    before = await _state(work_store)

    with pytest.raises(VersionConflict) as refused:
        await work_store.write(
            [
                Put(BODIES, "t1", P, {"description": "New"}, if_version=0),
                Put(CARDS, "t0", P, {"title": "Stale"}, if_version=version + 3),
                Put(CARDS, "t2", P, {"title": "Other"}, if_version=0),
            ]
        )

    assert refused.value.index == 1
    assert await _state(work_store) == before


async def test_writes_over_the_limit_of_a_batch_go_one_at_a_time_in_order(
    work_store,
):
    count = MAX_BATCH_ENTRIES + 1
    await work_store.put(CARDS, "c60", P, {"title": "Someone else's"})
    recording = StopsAfter(work_store.documents, 1000)

    with pytest.raises(VersionConflict) as refused:
        await WorkStore(recording).write(
            [Put(CARDS, f"c{n}", P, {"n": n}, if_version=0) for n in range(count)]
        )

    assert refused.value.index == 60
    assert recording.calls == ["put"] * 61
    stored = {s.id for s in await work_store.all(CARDS)}
    assert stored == {f"c{n}" for n in range(61)}


async def test_writes_over_the_bytes_of_a_batch_go_one_at_a_time(work_store):
    recording = StopsAfter(work_store.documents, 10)
    big = [
        Put(BODIES, "t1", P, {"text": "x" * 1_100_000}),
        Put(BODIES, "t2", P, {"text": "y" * 1_100_000}),
    ]

    assert await WorkStore(recording).write(big) == [1, 1]
    assert recording.calls == ["put", "put"]


async def test_a_versioned_delete_of_a_document_gone_already_counts_as_done(work_store):
    version = await work_store.put(CARDS, "t0", P, {"title": "Old"})
    delete = [Delete(CARDS, "t0", P, if_version=version)]

    assert await work_store.write(delete) == [None]
    assert await work_store.write(delete) == [None]

    await work_store.put(CARDS, "t0", P, {"title": "New"})
    with pytest.raises(VersionConflict):
        await work_store.write([Delete(CARDS, "t0", P, if_version=version + 5)])


async def test_a_delete_that_must_find_its_document_is_refused_when_it_is_gone(
    work_store,
):
    version = await work_store.put(CARDS, "t0", P, {"title": "Old"})
    await work_store.delete(CARDS, "t0")

    with pytest.raises(VersionConflict):
        await work_store.write(
            [
                Put(CARDS, "t1", P, {"title": "Copy"}),
                Delete(CARDS, "t0", P, if_version=version, must_exist=True),
            ]
        )
    with pytest.raises(VersionConflict):
        await work_store.write([Delete(CARDS, "t0", P, must_exist=True)])


async def test_a_move_to_another_partition_is_a_create_then_a_delete(work_store):
    await work_store.put(CARDS, "t1", P, {"title": "Login"})
    recording = StopsAfter(work_store.documents, 10)

    await WorkStore(recording).write(
        [
            Put(CARDS, "t1-moved", Q, {"title": "Login"}, if_version=0),
            Delete(CARDS, "t1", P),
        ]
    )

    assert recording.calls == ["put", "delete"]
    assert [stored.data for stored in await work_store.all(CARDS)] == [
        {"title": "Login", "project": 8}
    ]


@pytest.mark.parametrize("put_in", [Q, P], ids=["one batch", "one at a time"])
async def test_a_delete_that_names_another_partition_is_refused_on_both_paths(
    work_store, put_in
):
    """The same caller bug, the same refusal: t0 is in P, its delete names Q. With the put in Q, the writes are one
    batch; with the put in P, they are in two partitions and go one document at a time."""
    await work_store.put(CARDS, "t0", P, {"title": "Old"})
    before = await _state(work_store)

    with pytest.raises(PartitionMismatch) as refused:
        await work_store.write(
            [
                Put(CARDS, "t1", put_in, {"title": "New"}, if_version=0),
                Delete(CARDS, "t0", Q),
            ]
        )

    assert refused.value.index == 1
    after = await _state(work_store)
    assert after["cards"]["t0"] == before["cards"]["t0"]  # never deleted
    # One batch writes nothing; one at a time keeps the put before the refusal.
    assert ("t1" in after["cards"]) == (put_in == P)


async def test_a_delete_one_at_a_time_reads_again_when_the_document_changes_meanwhile(
    work_store,
):
    await work_store.put(CARDS, "t0", P, {"title": "Old"})
    documents = work_store.documents
    changed = []

    class ChangesBeforeTheDelete:
        def __getattr__(self, name):
            return getattr(documents, name)

        def delete(self, collection, document_id, *, if_version=None):
            if not changed:
                changed.append(True)
                there = documents.get(collection, document_id)
                documents.put(collection, document_id, there.data)  # a new version
            return documents.delete(collection, document_id, if_version=if_version)

    await WorkStore(ChangesBeforeTheDelete()).write(
        [Put(CARDS, "t1", Q, {"title": "New"}), Delete(CARDS, "t0", P)]
    )

    assert changed == [True]
    assert {s.id for s in await work_store.all(CARDS)} == {"t1"}
