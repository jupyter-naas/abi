"""The multi-document write, on SQLite and PostgreSQL: a fixed order, and a repeat after a stop between two writes
completes the work without writing anything twice."""

import pytest

from naas_abi_core.services.document.DocumentPort import VersionConflict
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


class Stopped(Exception):
    """The process stopped between two writes."""


class StopsAfter:
    """The document service of a process that stops after `writes` writes."""

    def __init__(self, documents, writes: int) -> None:
        self._documents = documents
        self._left = writes

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, *args, **kwargs):
        return self._write(self._documents.put, *args, **kwargs)

    def delete(self, *args, **kwargs):
        return self._write(self._documents.delete, *args, **kwargs)

    def _write(self, write, *args, **kwargs):
        if self._left == 0:
            raise Stopped()
        self._left -= 1
        return write(*args, **kwargs)


def new_task() -> list:
    """A task's body, then its card, both create-only; then the old card of the task it replaces goes."""
    return [
        Put(BODIES, "t1", P, {"description": "Fix the login"}, if_version=0),
        Put(CARDS, "t1", P, {"title": "Login", "stage": "ready"}, if_version=0),
        Delete(CARDS, "t0"),
    ]


async def _state(store: WorkStore) -> dict:
    return {
        collection.name: {
            stored.id: (stored.data, stored.version)
            for stored in await store.all(collection)
        }
        for collection in (BODIES, CARDS)
    }


async def test_the_writes_go_in_the_order_given_and_give_each_put_its_version(
    work_store,
):
    await work_store.put(CARDS, "t0", P, {"title": "Old"})

    versions = await work_store.write(new_task())

    assert versions == [1, 1, None]
    assert await _state(work_store) == {
        "bodies": {"t1": ({"description": "Fix the login", "project": 7}, 1)},
        "cards": {"t1": ({"title": "Login", "stage": "ready", "project": 7}, 1)},
    }


@pytest.mark.parametrize("stop_after", [0, 1, 2])
async def test_a_repeat_after_a_stop_between_two_writes_completes_the_work_once(
    work_store, stop_after
):
    await work_store.put(CARDS, "t0", P, {"title": "Old"})
    stopping = WorkStore(StopsAfter(work_store.documents, stop_after))

    with pytest.raises(Stopped):
        await stopping.write(new_task())
    written = await _state(work_store)
    # What the stop left is a prefix of the writes, in their order: the body before the card.
    assert ("t1" in written["cards"]) <= ("t1" in written["bodies"])

    versions = await work_store.write(new_task())
    again = await work_store.write(new_task())

    assert versions == again == [1, 1, None]
    assert await _state(work_store) == {
        "bodies": {"t1": ({"description": "Fix the login", "project": 7}, 1)},
        "cards": {"t1": ({"title": "Login", "stage": "ready", "project": 7}, 1)},
    }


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


async def test_a_write_that_finds_other_data_stops_the_writes_after_it(work_store):
    await work_store.put(CARDS, "t1", P, {"title": "Someone else's"})

    with pytest.raises(VersionConflict):
        await work_store.write(new_task())

    written = await _state(work_store)
    assert set(written["bodies"]) == {"t1"}
    assert written["cards"]["t1"][0]["title"] == "Someone else's"


async def test_a_versioned_delete_of_a_document_gone_already_counts_as_done(work_store):
    version = await work_store.put(CARDS, "t0", P, {"title": "Old"})
    delete = [Delete(CARDS, "t0", if_version=version)]

    assert await work_store.write(delete) == [None]
    assert await work_store.write(delete) == [None]

    await work_store.put(CARDS, "t0", P, {"title": "New"})
    with pytest.raises(VersionConflict):
        await work_store.write([Delete(CARDS, "t0", if_version=version + 5)])


async def test_a_delete_that_must_find_its_document_is_refused_when_it_is_gone(
    work_store,
):
    version = await work_store.put(CARDS, "t0", P, {"title": "Old"})
    await work_store.delete(CARDS, "t0")

    with pytest.raises(VersionConflict):
        await work_store.write(
            [
                Put(CARDS, "t1", P, {"title": "Copy"}),
                Delete(CARDS, "t0", if_version=version, must_exist=True),
            ]
        )
    with pytest.raises(VersionConflict):
        await work_store.write([Delete(CARDS, "t0", must_exist=True)])


async def test_a_move_to_another_partition_is_a_create_then_a_delete(work_store):
    await work_store.put(CARDS, "t1", P, {"title": "Login"})
    there = Partition.project(8)

    await work_store.write(
        [
            Put(CARDS, "t1-moved", there, {"title": "Login"}, if_version=0),
            Delete(CARDS, "t1"),
        ]
    )

    assert [stored.data for stored in await work_store.all(CARDS)] == [
        {"title": "Login", "project": 8}
    ]
