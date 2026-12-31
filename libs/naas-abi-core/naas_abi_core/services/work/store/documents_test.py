import asyncio
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.document.DocumentPort import (
    DocumentStorageError,
    FieldSpec,
    PartitionMismatch,
    UniqueViolation,
    VersionConflict,
)
from naas_abi_core.services.work.store.documents import (
    COUNTERS,
    Collection,
    DocumentShapeError,
    Partition,
    WorkStore,
    one_view,
)
from naas_abi_core.services.work.store.documents import Put as StorePut

pytestmark = pytest.mark.anyio

NOTES = Collection(
    "notes",
    "project",
    (
        FieldSpec(name="key", type="string", unique=True),
        FieldSpec(name="rank", type="int"),
    ),
)
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
P1 = Partition.project(1)


def test_each_partition_kind_gives_its_named_field_and_one_value():
    assert Partition.project(42).fields() == {"project": 42, "_partition": "project:42"}
    assert Partition.workspace("w1").fields() == {
        "workspace": "w1",
        "_partition": "workspace:w1",
    }
    assert Partition.organisation("o1").fields() == {
        "organisation": "o1",
        "_partition": "organisation:o1",
    }
    assert Partition.platform().fields() == {"_partition": "platform"}


@pytest.mark.parametrize(
    ("kind", "key"),
    [
        ("project", "42"),
        ("project", True),
        ("workspace", ""),
        ("workspace", "a/b"),
        ("workspace", "a b"),
        ("organisation", "o#1"),
        ("organisation", "é"),
        ("platform", "x"),
    ],
)
def test_a_partition_refuses_a_key_of_the_wrong_kind(kind, key):
    with pytest.raises(ValueError):
        Partition(kind, key)


@pytest.mark.parametrize(
    "partition",
    [
        Partition.project(42),
        Partition.project(-1),
        Partition.workspace("w:1"),
        Partition.organisation("o1"),
        Partition.platform(),
    ],
)
def test_a_partition_is_read_back_from_its_value(partition):
    assert Partition.parse(partition.value) == partition


@pytest.mark.parametrize("value", ["", "project:", "project:x", "workspace:", "team:1"])
def test_a_value_of_no_partition_is_refused(value):
    with pytest.raises(ValueError):
        Partition.parse(value)


def test_the_partition_field_is_the_partition_key_of_each_collection():
    assert NOTES.spec.partition_key == "_partition"


def test_a_document_lives_in_the_partition_kind_of_its_collection():
    with pytest.raises(ValueError, match="project partition"):
        NOTES.stored(Partition.workspace("w1"), {"text": "x"})
    with pytest.raises(ValueError, match="store sets"):
        NOTES.stored(Partition.project(1), {"_schema": 3})
    with pytest.raises(ValueError, match="another project"):
        NOTES.stored(Partition.project(1), {"project": 2})
    assert NOTES.stored(Partition.project(1), {"project": 1}) == {
        "project": 1,
        "_partition": "project:1",
        "_schema": 1,
    }


def test_a_collection_needs_an_upcast_from_every_older_shape():
    with pytest.raises(ValueError, match="no upcast from schema 1"):
        Collection("notes", "project", schema=2)


async def test_a_document_comes_back_without_the_store_s_fields(work_store):
    version = await work_store.put(
        NOTES, "n1", Partition.project(7), {"text": "hello", "at": T0}
    )

    stored = await work_store.get(NOTES, "n1")

    assert (stored.id, stored.version, stored.data, stored.partition) == (
        "n1",
        version,
        {"text": "hello", "at": T0, "project": 7},
        Partition.project(7),
    )
    assert await work_store.get(NOTES, "gone") is None


def _text_to_body(data):
    body = dict(data)
    body["body"] = body.pop("text")
    return body


async def test_an_older_shape_is_upcast_when_it_is_read_and_a_newer_one_is_refused(
    work_store,
):
    await work_store.put(NOTES, "n1", Partition.project(7), {"text": "hello"})
    renamed = Collection("notes", "project", schema=2, upcasts={1: _text_to_body})

    assert (await work_store.get(renamed, "n1")).data == {"body": "hello", "project": 7}

    await work_store.put(renamed, "n2", Partition.project(7), {"body": "new"})
    with pytest.raises(DocumentShapeError, match="newer"):
        await work_store.get(NOTES, "n2")


async def test_create_only_and_cas_writes_refuse_a_changed_document(work_store):
    first = await work_store.put(
        NOTES, "n1", Partition.project(7), {"text": "a"}, if_version=0
    )

    with pytest.raises(VersionConflict):
        await work_store.put(
            NOTES, "n1", Partition.project(7), {"text": "b"}, if_version=0
        )
    second = await work_store.put(
        NOTES, "n1", Partition.project(7), {"text": "b"}, if_version=first
    )
    with pytest.raises(VersionConflict):
        await work_store.put(
            NOTES, "n1", Partition.project(7), {"text": "c"}, if_version=first
        )

    assert (await work_store.get(NOTES, "n1")).version == second


async def test_a_sparse_unique_field_refuses_a_second_document_with_the_value_in_its_partition(
    work_store,
):
    await work_store.put(NOTES, "n1", Partition.project(7), {"key": "fire-1"})
    await work_store.put(NOTES, "n2", Partition.project(7), {})
    await work_store.put(NOTES, "n3", Partition.project(7), {})

    with pytest.raises(UniqueViolation):
        await work_store.put(NOTES, "n4", Partition.project(7), {"key": "fire-1"})
    # A unique field applies per partition (the partition key).
    await work_store.put(NOTES, "n5", Partition.project(8), {"key": "fire-1"})


async def test_an_id_another_partition_holds_is_refused(work_store):
    await work_store.put(NOTES, "n1", Partition.project(7), {"text": "seven"})

    with pytest.raises(PartitionMismatch):
        await work_store.put(NOTES, "n1", Partition.project(8), {"text": "eight"})
    with pytest.raises(VersionConflict):
        await work_store.put(
            NOTES, "n1", Partition.project(8), {"text": "eight"}, if_version=0
        )

    assert (await work_store.get(NOTES, "n1")).data["text"] == "seven"


async def test_finds_read_one_partition_by_its_named_field_page_by_page(work_store):
    for number in range(5):
        await work_store.put(
            NOTES,
            f"n{number}",
            Partition.project(7 if number % 2 else 8),
            {"rank": number},
        )

    seven = await work_store.all(
        NOTES, [("project", "eq", 7)], order_by=("rank", "desc")
    )
    page, cursor = await work_store.find(
        NOTES, [("_partition", "eq", "project:8")], order_by=("rank", "asc"), limit=2
    )
    rest, end = await work_store.find(
        NOTES,
        [("_partition", "eq", "project:8")],
        order_by=("rank", "asc"),
        cursor=cursor,
    )

    assert [stored.id for stored in seven] == ["n3", "n1"]
    assert [stored.id for stored in page + rest] == ["n0", "n2", "n4"]
    assert end is None
    assert await work_store.count(NOTES, [("project", "eq", 7)]) == 2


async def test_deleting_without_a_version_is_safe_to_repeat(work_store):
    await work_store.put(NOTES, "n1", Partition.project(7), {})

    await work_store.delete(NOTES, "n1")
    await work_store.delete(NOTES, "n1")

    assert await work_store.get(NOTES, "n1") is None


async def test_a_counter_gives_each_caller_its_own_number_from_one(work_store):
    tasks = Partition.project(7)

    numbers = await asyncio.gather(
        *(work_store.next_number(tasks, "tasks") for _ in range(8))
    )

    assert sorted(numbers) == list(range(1, 9))
    assert await work_store.next_number(Partition.project(8), "tasks") == 1
    assert await work_store.number(tasks, "tasks") == 8
    assert await work_store.number(Partition.workspace("w1"), "tasks") == 0


async def test_a_counter_is_raised_never_lowered(work_store):
    workflows = Partition.workspace("w1")

    assert await work_store.raise_number(workflows, "workflows", 2) == 2
    assert await work_store.raise_number(workflows, "workflows", 1) == 2
    assert await work_store.next_number(workflows, "workflows") == 3
    assert (
        work_store.documents.get(COUNTERS, "workspace:w1:workflows").data["workspace"]
        == "w1"
    )


async def test_the_store_on_the_engine_root_uses_the_work_namespace(document_root):
    store = WorkStore.on(document_root)

    await store.put(NOTES, "n1", Partition.project(7), {})

    assert "naas_abi_core.services.work" in document_root.namespaces()


class Counted:
    """The document service, with the reads it was asked."""

    def __init__(self, documents) -> None:
        self._documents = documents
        self.reads = 0

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def get(self, *args, **kwargs):
        self.reads += 1
        return self._documents.get(*args, **kwargs)

    def iterate(self, *args, **kwargs):
        self.reads += 1
        return self._documents.iterate(*args, **kwargs)


async def test_in_one_view_a_document_is_read_once_also_side_by_side(work_store):
    documents = Counted(work_store.documents)
    store = WorkStore(documents)
    await store.put(NOTES, "1", P1, {"task": 1, "text": "a"})

    with one_view():
        first, second = await asyncio.gather(
            store.get(NOTES, "1"), store.get(NOTES, "1")
        )
        assert first == second == await store.get(NOTES, "1")
        assert documents.reads == 1
        for _ in range(2):
            assert len(await store.all(NOTES, [("task", "eq", 1)])) == 1
        assert documents.reads == 2
    await store.get(NOTES, "1")
    await store.get(NOTES, "1")
    assert documents.reads == 4  # outside, each read is made


async def test_a_view_in_a_view_is_a_part_of_it(work_store):
    documents = Counted(work_store.documents)
    store = WorkStore(documents)
    await store.put(NOTES, "1", P1, {"task": 1, "text": "a"})

    with one_view():
        with one_view():
            await store.get(NOTES, "1")
        await store.get(NOTES, "1")

    assert documents.reads == 1


async def test_a_view_reads_again_after_a_write_and_when_it_is_told_to(work_store):
    store = WorkStore(work_store.documents)
    await store.put(NOTES, "1", P1, {"task": 1, "text": "a"})

    with one_view():
        await store.get(NOTES, "1")
        await store.put(NOTES, "1", P1, {"task": 1, "text": "b"})
        assert (await store.get(NOTES, "1")).data["text"] == "b"

        elsewhere = WorkStore(work_store.documents)
        await asyncio.to_thread(
            elsewhere._put, StorePut(NOTES, "1", P1, {"task": 1, "text": "c"})
        )
        assert (await store.get(NOTES, "1")).data["text"] == "b"
        store.look_again()
        assert (await store.get(NOTES, "1")).data["text"] == "c"


async def test_a_failed_read_is_not_kept_in_a_view(work_store):
    class FailsOnce(Counted):
        def get(self, *args, **kwargs):
            if self.reads == 0:
                self.reads += 1
                raise DocumentStorageError("away")
            return super().get(*args, **kwargs)

    await work_store.put(NOTES, "1", P1, {"task": 1, "text": "a"})
    store = WorkStore(FailsOnce(work_store.documents))

    with one_view():
        with pytest.raises(DocumentStorageError):
            await store.get(NOTES, "1")
        assert (await store.get(NOTES, "1")).data["text"] == "a"


async def test_work_that_goes_on_after_a_view_reads_the_store(work_store):
    store = WorkStore(work_store.documents)
    await store.put(NOTES, "1", P1, {"task": 1, "text": "a"})
    ended = asyncio.Event()

    async def later():
        await ended.wait()
        return [await store.get(NOTES, "1") for _ in range(2)]

    with one_view():
        await store.get(NOTES, "1")
        after = asyncio.create_task(later())
    await store.put(NOTES, "1", P1, {"task": 1, "text": "b"})
    ended.set()

    assert [read.data["text"] for read in await after] == ["b", "b"]
