from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone

import pytest
from naas_abi_core.services.document.DocumentPort import (
    MAX_AGGREGATE_IN_VALUES,
    MAX_BATCH_BYTES,
    MAX_BATCH_ENTRIES,
    MAX_BATCH_WRITES,
    MAX_DOCUMENT_BYTES,
    MAX_INDEXED_STRING_UNITS,
    CollectionNotFound,
    CollectionSpec,
    Delete,
    DocumentNotFound,
    DocumentWrite,
    Event,
    FieldSpec,
    IDocumentAdapter,
    IDocumentOutbox,
    IndexSpec,
    PartitionMismatch,
    Put,
    UniqueViolation,
    VersionConflict,
    document_size,
)
from naas_abi_core.utils.aggregation import (
    Group,
    Grouping,
    Key,
    fold,
    paths_of,
)

ROUND_TRIP_VALUES = [
    True,
    False,
    0,
    -1,
    1.5,
    0.0,
    "",
    "caf\u00e9",
    None,
    [],
    {},
    [1, [2]],
    {"nested": {"deep": True}},
    datetime(2026, 1, 1, tzinfo=UTC),
    b"\x00\xff",
    {"$t": "bytes", "$v": "AA=="},
    {"a": [datetime(2026, 1, 1, tzinfo=UTC), b"\xff"]},
]


TASKS = CollectionSpec(
    name="tasks",
    partition_key="project",
    fields=(
        FieldSpec(name="project", type="string"),
        FieldSpec(name="slug", type="string", unique=True),
        FieldSpec(name="stage", type="string", indexed=True),
    ),
    unique_together=(("stage", "rank"),),
)
NOTES = CollectionSpec(name="notes", partition_key="project")


class PartitionContract:
    """Partition key, unique per partition, atomic batch and outbox events.

    ``outbox`` reads the events of the storage adapter behind ``adapter``
    (the adapter itself for a storage adapter)."""

    @pytest.fixture
    def outbox(self, adapter) -> IDocumentOutbox:
        assert isinstance(adapter, IDocumentOutbox)
        return adapter

    @pytest.fixture
    def tasks(self, docs):
        docs.ensure_collection("module", TASKS)
        docs.ensure_collection("module", NOTES)
        return docs

    def test_the_partition_value_is_required_at_create(self, tasks):
        for data in ({}, {"project": ""}, {"project": 5}, {"project": "x" * 1025}):
            with pytest.raises(ValueError):
                tasks.put("module", "tasks", "t1", data, None)
        assert tasks.count("module", "tasks", ()) == 0
        written = tasks.put("module", "tasks", "t1", {"project": "p" * 1024}, 0)
        assert written.data == {"project": "p" * 1024}

    def test_put_batch_writes_each_document_in_its_partition(self, tasks):
        """``put_batch`` crosses partitions; each document lands in the
        partition of its value, as a ``put`` does, and keeps its checks."""
        assert tasks.put_batch(
            "module",
            [
                DocumentWrite("tasks", "a1", {"project": "a"}, 0),
                DocumentWrite("tasks", "b1", {"project": "b"}, 0),
                DocumentWrite("notes", "a2", {"project": "a"}, 0),
            ],
        ) == [1, 1, 1]
        page = tasks.find("module", "tasks", [("project", "eq", "a")], None, 10, None)
        assert [d.id for d in page.items] == ["a1"]
        with pytest.raises(ValueError):
            tasks.put_batch("module", [DocumentWrite("tasks", "x", {"title": "none"})])
        assert tasks.count("module", "tasks", ()) == 2

    def test_the_partition_value_cannot_change(self, tasks):
        tasks.put("module", "tasks", "t1", {"project": "a", "title": "one"}, None)
        for version in (None, 1):
            with pytest.raises(PartitionMismatch):
                tasks.batch(
                    "module", "a", [Put("tasks", "t1", {"project": "b"}, version)], []
                )
        with pytest.raises(ValueError):
            tasks.put("module", "tasks", "t1", {"title": "no partition"}, 1)
        stored = tasks.get("module", "tasks", "t1")
        assert (stored.data, stored.version) == ({"project": "a", "title": "one"}, 1)
        assert tasks.put("module", "tasks", "t1", {"project": "a"}, 1).version == 2
        # A move between partitions is a create and a delete.
        tasks.batch("module", "b", [Put("tasks", "t1-b", {"project": "b"}, 0)], [])
        tasks.batch("module", "a", [Delete("tasks", "t1", 2)], [])
        assert tasks.count("module", "tasks", [("project", "eq", "a")]) == 0
        assert tasks.get("module", "tasks", "t1-b").data == {"project": "b"}

    def test_the_partition_key_is_set_at_create_and_never_changes(self, tasks):
        assert tasks.collection_spec("module", "tasks").partition_key == "project"
        tasks.ensure_collection("module", CollectionSpec(name="tasks"))
        assert tasks.collection_spec("module", "tasks").partition_key == "project"
        tasks.ensure_collection(
            "module", CollectionSpec(name="tasks", partition_key="project")
        )
        with pytest.raises(ValueError):
            tasks.ensure_collection(
                "module", CollectionSpec(name="tasks", partition_key="owner")
            )
        with pytest.raises(ValueError):
            tasks.ensure_collection(
                "module", CollectionSpec(name="records", partition_key="project")
            )
        assert tasks.collection_spec("module", "records").partition_key is None
        with pytest.raises(ValueError):
            CollectionSpec(
                name="other",
                partition_key="project",
                fields=(FieldSpec(name="project", type="int"),),
            )
        assert tasks.collection_spec("module", "tasks").partition_key == "project"

    def test_an_eq_find_on_the_partition_field_reads_that_partition(self, tasks):
        for index in range(7):
            project = "a" if index % 2 else "b"
            tasks.put(
                "module",
                "tasks",
                f"t{index}",
                {"project": project, "stage": "todo" if index < 4 else "done"},
                None,
            )
        tasks.put("module", "records", "r", {"project": "a"}, None)
        found = [
            d.id
            for d in tasks.find(
                "module", "tasks", [("project", "eq", "a")], None, 100, None
            ).items
        ]
        assert found == ["t1", "t3", "t5"]
        assert tasks.count("module", "tasks", [("project", "eq", "b")]) == 4
        assert (
            tasks.count(
                "module", "tasks", [("project", "eq", "b"), ("stage", "eq", "done")]
            )
            == 2
        )
        assert tasks.count("module", "tasks", [("project", "eq", "c")]) == 0
        assert tasks.count("module", "tasks", [("project", "eq", 1)]) == 0
        assert tasks.count("module", "tasks", [("project", "ne", "a")]) == 4
        assert tasks.count("module", "tasks", [("project", "in", ["a", "b"])]) == 7
        page = tasks.find(
            "module", "tasks", [("project", "eq", "b")], ("stage", "desc"), 2, None
        )
        rest = tasks.find(
            "module",
            "tasks",
            [("project", "eq", "b")],
            ("stage", "desc"),
            2,
            page.cursor,
        )
        assert [d.id for d in page.items + rest.items] == ["t2", "t0", "t6", "t4"]
        assert rest.cursor is None

    def test_unique_constraints_apply_per_partition(self, tasks):
        tasks.put("module", "tasks", "a1", {"project": "a", "slug": "x"}, None)
        tasks.put("module", "tasks", "b1", {"project": "b", "slug": "x"}, None)
        with pytest.raises(UniqueViolation):
            tasks.put("module", "tasks", "a2", {"project": "a", "slug": "x"}, None)
        row = {"stage": "todo", "rank": 1}
        tasks.put("module", "tasks", "a3", {"project": "a", **row}, None)
        tasks.put("module", "tasks", "b3", {"project": "b", **row}, None)
        with pytest.raises(UniqueViolation):
            tasks.put("module", "tasks", "a4", {"project": "a", **row}, None)
        assert tasks.count("module", "tasks", ()) == 4

    def test_unique_constraints_without_a_partition_key_stay_per_collection(
        self, tasks
    ):
        tasks.ensure_collection(
            "module",
            CollectionSpec(
                name="records",
                fields=(FieldSpec(name="slug", type="string", unique=True),),
            ),
        )
        tasks.put("module", "records", "a", {"project": "a", "slug": "x"}, None)
        with pytest.raises(UniqueViolation):
            tasks.put("module", "records", "b", {"project": "b", "slug": "x"}, None)

    def test_a_batch_writes_several_collections_of_one_partition_in_order(self, tasks):
        old = tasks.put("module", "notes", "n0", {"project": "a"}, None)
        result = tasks.batch(
            "module",
            "a",
            [
                Put("tasks", "t1", {"project": "a", "title": "one"}, 0),
                Delete("notes", "n0", old.version),
                Put("notes", "n1", {"project": "a", "task": "t1"}),
                Delete("notes", "absent"),
            ],
            [],
        )
        assert [type(item).__name__ for item in result] == [
            "Document",
            "NoneType",
            "Document",
            "NoneType",
        ]
        assert result[0] is not None and result[0].id == "t1"
        assert result[0].version == 1
        assert result[2] is not None and result[2].data == {
            "project": "a",
            "task": "t1",
        }
        assert tasks.get("module", "tasks", "t1") == result[0]
        with pytest.raises(DocumentNotFound):
            tasks.get("module", "notes", "n0")
        updated = tasks.batch(
            "module", "a", [Put("tasks", "t1", {"project": "a"}, 1)], []
        )
        assert updated[0] is not None and updated[0].version == 2
        assert updated[0].created_at == result[0].created_at

    @pytest.mark.parametrize(
        "failure",
        [
            "version_conflict",
            "create_only_conflict",
            "delete_version_conflict",
            "unique_violation",
            "put_in_other_partition",
            "missing_collection",
        ],
    )
    def test_a_batch_is_all_or_none_and_names_the_failed_operation(
        self, tasks, outbox, failure
    ):
        tasks.put("module", "tasks", "t1", {"project": "a", "slug": "taken"}, None)
        tasks.put("module", "tasks", "other", {"project": "b"}, None)
        failing, expected = {
            "version_conflict": (
                Put("tasks", "t1", {"project": "a"}, 7),
                VersionConflict,
            ),
            "create_only_conflict": (
                Put("tasks", "t1", {"project": "a"}, 0),
                VersionConflict,
            ),
            "delete_version_conflict": (Delete("tasks", "t1", 7), VersionConflict),
            "unique_violation": (
                Put("tasks", "t2", {"project": "a", "slug": "taken"}),
                UniqueViolation,
            ),
            "put_in_other_partition": (
                Put("tasks", "t3", {"project": "b"}),
                PartitionMismatch,
            ),
            "missing_collection": (
                Put("absent", "x", {"project": "a"}),
                CollectionNotFound,
            ),
        }[failure]
        with pytest.raises(expected) as raised:
            tasks.batch(
                "module",
                "a",
                [
                    Put("tasks", "new", {"project": "a"}),
                    Put("notes", "n1", {"project": "a"}),
                    failing,
                    Put("notes", "n2", {"project": "a"}),
                ],
                [Event("task.created", {"id": "new"})],
            )
        assert raised.value.index == 2
        assert "2" in str(raised.value)
        assert tasks.count("module", "tasks", ()) == 2
        assert tasks.count("module", "notes", ()) == 0
        assert tasks.get("module", "tasks", "t1").version == 1
        assert tasks.get("module", "tasks", "other").version == 1
        assert outbox.outbox_events("module", "a", 100) == []

    @pytest.mark.parametrize(
        "operations, events",
        [
            ([], []),
            ([], [Event("only.an.event")]),
            ([Put("tasks", f"t{i}", {"project": "a"}) for i in range(101)], []),
            (
                [Put("tasks", f"t{i}", {"project": "a"}) for i in range(90)],
                [Event("e")] * 11,
            ),
            (
                [Put("tasks", "t1", {"project": "a"}), Delete("tasks", "t1")],
                [],
            ),
            (
                [
                    Put("tasks", f"t{i}", {"project": "a", "body": "x" * 700_000})
                    for i in range(3)
                ],
                [],
            ),
            ([Put("tasks", "t1", {"project": "a"})], [Event("")]),
            ([Put("tasks", "t1", {"project": "a"})], [Event("x" * 201)]),
            (
                [Put("tasks", "t1", {"project": "a"})],
                [Event("big", {"x": "y" * 70_000})],
            ),
            (
                [Put("tasks", "t1", {"project": "a"})],
                [Event("e", {}, "broadcast")],  # type: ignore[arg-type]
            ),
        ],
        ids=[
            "no-operation",
            "events-only",
            "101-operations",
            "101-entries",
            "a-document-twice",
            "over-2-MB",
            "empty-event-type",
            "long-event-type",
            "event-payload-over-64-KB",
            "unknown-delivery",
        ],
    )
    def test_batch_limits_are_refused_before_any_write(
        self, tasks, outbox, operations, events
    ):
        assert MAX_BATCH_ENTRIES == 100 and MAX_BATCH_BYTES == 2 * 1024 * 1024
        with pytest.raises(ValueError):
            tasks.batch("module", "a", operations, events)
        assert tasks.count("module", "tasks", ()) == 0
        assert outbox.outbox_events("module", "a", 100) == []

    def test_a_batch_takes_only_partitioned_collections_of_its_namespace(self, tasks):
        with pytest.raises(ValueError) as raised:
            tasks.batch(
                "module",
                "a",
                [Put("tasks", "t1", {"project": "a"}), Put("records", "r", {})],
                [],
            )
        assert raised.value.index == 1  # type: ignore[attr-defined]
        with pytest.raises(CollectionNotFound):
            tasks.batch("another", "a", [Put("tasks", "t1", {"project": "a"})], [])
        with pytest.raises(ValueError):
            tasks.batch("module", "", [Put("tasks", "t1", {"project": ""})], [])
        assert tasks.count("module", "tasks", ()) == 0

    def test_the_events_of_a_committed_batch_are_in_the_outbox(self, tasks, outbox):
        tasks.batch(
            "module",
            "a",
            [Put("tasks", "t1", {"project": "a"})],
            [
                Event("task.created", {"id": "t1", "version": 1}),
                Event("task.wake", {"id": "t1"}, "enqueue"),
            ],
        )
        tasks.batch(
            "module",
            "b",
            [Put("tasks", "t2", {"project": "b"})],
            [Event("task.created", {"id": "t2"})],
        )
        tasks.batch("module", "a", [Put("tasks", "t3", {"project": "a"})], [])
        tasks.batch(
            "module",
            "a",
            [Delete("tasks", "t3")],
            [
                Event(
                    "task.deleted", {"id": "t3", "at": datetime(2026, 1, 1, tzinfo=UTC)}
                )
            ],
        )
        events = outbox.outbox_events("module", "a", 100)
        assert [(e.seq, e.type, e.payload, e.delivery) for e in events] == [
            (1, "task.created", {"id": "t1", "version": 1}, "publish"),
            (2, "task.wake", {"id": "t1"}, "enqueue"),
            (
                3,
                "task.deleted",
                {"id": "t3", "at": datetime(2026, 1, 1, tzinfo=UTC)},
                "publish",
            ),
        ]
        assert {(e.namespace, e.partition) for e in events} == {("module", "a")}
        assert all(e.created_at.utcoffset() == timedelta(0) for e in events)
        assert [e.seq for e in outbox.outbox_events("module", "b", 100)] == [1]
        assert ("module", "a") in outbox.outbox_partitions(100)
        # The outbox is not a collection.
        assert set(tasks.collections("module")) == {"records", "tasks", "notes"}
        outbox.delete_outbox_events("module", "a", 2)
        assert [e.seq for e in outbox.outbox_events("module", "a", 100)] == [3]
        tasks.batch(
            "module",
            "a",
            [Put("tasks", "t4", {"project": "a"})],
            [Event("task.created", {"id": "t4"})],
        )
        # Sent events are gone; the sequence goes on.
        assert [e.seq for e in outbox.outbox_events("module", "a", 100)] == [3, 4]

    def test_event_seq_follows_the_commit_order_of_a_partition(
        self, tasks, peer, outbox
    ):
        peer.ensure_collection("module", NOTES)
        tasks.put("module", "notes", "counter", {"project": "a", "n": 0}, None)

        def bump(adapter):
            for _ in range(5):
                while True:
                    current = adapter.get("module", "notes", "counter")
                    n = current.data["n"] + 1
                    try:
                        adapter.batch(
                            "module",
                            "a",
                            [
                                Put(
                                    "notes",
                                    "counter",
                                    {"project": "a", "n": n},
                                    current.version,
                                )
                            ],
                            [Event("counter", {"n": n})],
                        )
                        break
                    except VersionConflict:
                        continue

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(bump, [tasks, peer, tasks, peer]))
        events = outbox.outbox_events("module", "a", 100)
        assert [e.seq for e in events] == list(range(1, 21))
        assert [e.payload["n"] for e in events] == list(range(1, 21))

    def test_concurrent_batches_of_one_partition_get_distinct_ordered_seqs(
        self, tasks, peer, outbox
    ):
        peer.ensure_collection("module", NOTES)

        def write(index):
            adapter = tasks if index % 2 else peer
            adapter.batch(
                "module",
                "a",
                [Put("notes", f"n{index}", {"project": "a"})],
                [Event("note", {"i": index}), Event("note", {"i": index})],
            )

        with ThreadPoolExecutor(max_workers=6) as executor:
            list(executor.map(write, range(12)))
        events = outbox.outbox_events("module", "a", 100)
        assert [e.seq for e in events] == list(range(1, 25))
        # The two events of one batch are adjacent.
        pairs = [events[i : i + 2] for i in range(0, 24, 2)]
        assert all(a.payload == b.payload for a, b in pairs)
        assert sorted(a.payload["i"] for a, _ in pairs) == list(range(12))


PORTABLE_FIELDS = (
    FieldSpec(name="project", type="string"),
    FieldSpec(name="title", type="string"),
    FieldSpec(name="label", type="string", indexed=True),
    FieldSpec(name="code", type="string", unique=True),
    FieldSpec(name="n", type="int", indexed=True),
    FieldSpec(name="score", type="float"),
    FieldSpec(name="done", type="bool"),
    FieldSpec(name="at", type="datetime"),
    FieldSpec(name="blob", type="bytes"),
    FieldSpec(name="meta", type="json"),
)
PORTABLE = CollectionSpec(
    name="portable",
    partition_key="project",
    fields=PORTABLE_FIELDS,
    unique_together=(("left", "right"),),
)
# The same declarations without a partition key: the rules do not apply.
UNPARTITIONED = CollectionSpec(
    name="unpartitioned",
    fields=PORTABLE_FIELDS,
    unique_together=(("left", "right"),),
)
LONG = "x" * (MAX_INDEXED_STRING_UNITS + 1)
# Each value that a collection with a partition key refuses: (id, data).
UNPORTABLE_DOCUMENTS = {
    "integer above 2**53 - 1": ("d1", {"n": 2**53}),
    "integer below -(2**53 - 1)": ("d1", {"other": -(2**53)}),
    "nested integer": ("d1", {"meta": {"deep": [1, 2**60]}}),
    "id with a slash": ("a/b", {}),
    "id with a percent sign": ("a%2Fb", {}),
    "id with a space": ("a b", {}),
    "id of 256 characters": ("i" * 256, {}),
    "id outside ASCII": ("café", {}),
    "indexed string of 801 code units": ("d1", {"label": LONG}),
    "unique string of 801 code units": ("d1", {"code": LONG}),
    "unique_together string of 801 code units": ("d1", {"left": LONG}),
    "supplementary characters count 2": (
        "d1",
        {"label": "\U0001f600" * 400 + "x"},
    ),
    "document above 2,000,000 bytes": (
        "d1",
        {"body": "b" * MAX_DOCUMENT_BYTES},
    ),
}


class PortableValueContract:
    """The rules of portable values: they apply in each collection with a
    partition key and in each batch, and nowhere else."""

    @pytest.fixture
    def portable(self, docs):
        docs.ensure_collection("module", PORTABLE)
        docs.ensure_collection("module", UNPARTITIONED)
        return docs

    @pytest.mark.parametrize("case", sorted(UNPORTABLE_DOCUMENTS))
    def test_each_rule_refuses_its_value_before_any_write(self, portable, outbox, case):
        id_, data = UNPORTABLE_DOCUMENTS[case]
        with pytest.raises(ValueError):
            portable.put("module", "portable", id_, {"project": "a", **data}, None)
        with pytest.raises(ValueError):
            portable.batch(
                "module",
                "a",
                [Put("portable", id_, {"project": "a", **data})],
                [Event("portable.created", {"id": "x"})],
            )
        assert portable.count("module", "portable", ()) == 0
        assert outbox.outbox_events("module", "a", 100) == []
        # A collection without a partition key takes the same value.
        written = portable.put("module", "unpartitioned", id_, data, None)
        assert portable.get("module", "unpartitioned", id_).data == written.data

    def test_values_at_the_limits_are_accepted(self, portable):
        data = {
            "project": "a",
            "n": 2**53 - 1,
            "other": -(2**53 - 1),
            "flag": True,
            "label": "x" * MAX_INDEXED_STRING_UNITS,
            "code": "\U0001f600" * (MAX_INDEXED_STRING_UNITS // 2),
            "left": "y" * MAX_INDEXED_STRING_UNITS,
            "title": "z" * (MAX_INDEXED_STRING_UNITS + 1),
        }
        id_ = "".join(chr(c) for c in range(0x21, 0x7F) if chr(c) not in "/\\?#%")
        portable.put("module", "portable", id_, data, 0)
        assert portable.get("module", "portable", id_).data == data
        other = {**data, "code": "other"}
        assert (
            portable.batch("module", "a", [Put("portable", "i" * 255, other)], [])[
                0
            ].data
            == other
        )
        # A get or a delete of an id that no put takes finds no document.
        with pytest.raises(DocumentNotFound):
            portable.get("module", "portable", "a/b")
        portable.delete("module", "portable", "a/b", None)
        portable.batch("module", "a", [Delete("portable", "a b")], [])

    def test_a_document_at_the_size_limit_is_accepted(self, portable):
        id_ = "big"
        empty = document_size(id_, {"project": "a", "body": ""})
        data = {"project": "a", "body": "b" * (MAX_DOCUMENT_BYTES - empty)}
        assert document_size(id_, data) == MAX_DOCUMENT_BYTES
        portable.put("module", "portable", id_, data, None)
        data["body"] += "b"
        with pytest.raises(ValueError):
            portable.put("module", "portable", id_, data, None)
        assert len(portable.get("module", "portable", id_).data["body"]) == (
            MAX_DOCUMENT_BYTES - empty
        )

    def test_a_batch_event_with_a_large_integer_is_refused(self, portable, outbox):
        for payload in ({"n": 2**53}, {"deep": [{"n": -(2**60)}]}):
            with pytest.raises(ValueError):
                portable.batch(
                    "module",
                    "a",
                    [Put("portable", "t1", {"project": "a"})],
                    [Event("portable.created", payload)],
                )
        assert portable.count("module", "portable", ()) == 0
        assert outbox.outbox_events("module", "a", 100) == []
        portable.batch(
            "module",
            "a",
            [Put("portable", "t1", {"project": "a"})],
            [Event("portable.created", {"n": 2**53 - 1})],
        )
        assert [e.payload for e in outbox.outbox_events("module", "a", 100)] == [
            {"n": 2**53 - 1}
        ]

    @pytest.mark.parametrize(
        ("where", "order_by"),
        [
            ((), ("rank", "asc")),
            ((), ("meta", "desc")),
            ((), ("blob", "asc")),
            ((("rank", "gt", 1),), None),
            ((("meta", "lt", 1),), None),
            ((("blob", "gte", b"\x00"),), None),
            ((("title", "gte", b"\x00"),), None),
            ((("n", "gt", "1"),), None),
            ((("n", "gt", True),), None),
            ((("done", "gt", 0),), None),
            ((("at", "lt", "2026-01-01"),), None),
            ((("title", "lt", 1),), None),
            ((("n", "eq", 2**53),), None),
            ((("n", "in", [1, -(2**53)]),), None),
            ((("meta", "nin", [[2**60]]),), None),
            ((("meta", "contains", 2**53),), None),
            ((("n", "lte", 2**53),), None),
        ],
    )
    def test_a_query_that_is_not_portable_is_refused(self, portable, where, order_by):
        portable.put("module", "portable", "t1", {"project": "a", "n": 1}, None)
        with pytest.raises(ValueError):
            portable.find("module", "portable", where, order_by, 10, None)
        if order_by is None:
            with pytest.raises(ValueError):
                portable.count("module", "portable", where)
        # A collection without a partition key takes the same query.
        portable.find("module", "unpartitioned", where, order_by, 10, None)
        portable.count("module", "unpartitioned", where)

    def test_sort_and_range_on_declared_fields_still_work(self, portable):
        for index in range(4):
            portable.put(
                "module",
                "portable",
                f"t{index}",
                {
                    "project": f"p{index % 2}",
                    "title": f"title {3 - index}",
                    "n": index,
                    "score": index / 2,
                    "done": index % 2 == 1,
                    "at": datetime(2026, 1, 1 + index, tzinfo=UTC),
                },
                None,
            )

        def ids(where, order_by=None):
            page = portable.find("module", "portable", where, order_by, 10, None)
            return [document.id for document in page.items]

        assert ids((), ("title", "asc")) == ["t3", "t2", "t1", "t0"]
        assert ids((("n", "gte", 1.5),), ("n", "desc")) == ["t3", "t2"]
        assert ids((("score", "lt", 1),), ("score", "asc")) == ["t0", "t1"]
        assert ids((("done", "gt", False),), ("done", "asc")) == ["t1", "t3"]
        assert ids(
            (("at", "lte", datetime(2026, 1, 2, tzinfo=UTC)),), ("at", "desc")
        ) == ["t1", "t0"]
        assert ids((("project", "gt", "p0"),), ("project", "asc")) == ["t1", "t3"]
        assert ids((("n", "in", [0, 2**53 - 1]),)) == ["t0"]
        assert portable.count("module", "portable", (("n", "lt", 2),)) == 2
        # The default order (by id) needs no declaration.
        assert ids((("meta", "exists", False),)) == ["t0", "t1", "t2", "t3"]

    @pytest.mark.parametrize(
        "declaration",
        [
            CollectionSpec(
                name="portable",
                fields=(FieldSpec(name="title", type="string", indexed=True),),
            ),
            CollectionSpec(
                name="portable",
                fields=(FieldSpec(name="title", type="string", unique=True),),
            ),
            CollectionSpec(name="portable", unique_together=(("title", "n"),)),
            CollectionSpec(
                name="portable",
                fields=(FieldSpec(name="untyped", type="json", indexed=True),),
            ),
        ],
    )
    def test_ensure_collection_that_indexes_long_strings_is_refused(
        self, portable, declaration
    ):
        long_title = {"project": "a", "title": LONG, "untyped": LONG}
        portable.put("module", "portable", "long", long_title, None)
        before = portable.collection_spec("module", "portable")
        with pytest.raises(ValueError, match="'long'"):
            portable.ensure_collection("module", declaration)
        assert portable.collection_spec("module", "portable") == before
        # Without a partition key, the same declaration is accepted.
        portable.put("module", "unpartitioned", "long", long_title, None)
        portable.ensure_collection(
            "module", declaration.model_copy(update={"name": "unpartitioned"})
        )

    def test_a_large_float_survives_put_get_put(self, portable):
        data = {"project": "a", "x": 1e18, "nested": [1e18, {"y": -1e300}]}
        written = portable.put("module", "portable", "f", data, None)
        for read in (
            written,
            portable.get("module", "portable", "f"),
            portable.find("module", "portable", (), None, 10, None).items[0],
            portable.batch("module", "a", [Put("portable", "f", data)], [])[0],
        ):
            assert read is not None
            assert type(read.data["x"]) is float and read.data == data
            portable.put("module", "portable", "f", read.data, None)
        assert portable.count("module", "portable", (("x", "eq", 1e18),)) == 1


class SQLPartitionIdentity:
    """SQL adapters keep (namespace, collection, id) as a document's identity,
    so an id is held by one partition at a time and a write with the same id
    in another partition is refused. This is not in the portable contract:
    an adapter whose ids are unique per partition cannot see another
    partition's id. The port rule is that ids are unique across partitions
    by construction (random ids, or ids that start with the partition)."""

    @pytest.fixture
    def held(self, docs, outbox):
        docs.ensure_collection("module", TASKS)
        docs.put("module", "tasks", "t1", {"project": "a", "title": "one"}, None)
        return docs

    @pytest.mark.parametrize("if_version", [None, 1])
    def test_an_upsert_or_update_into_another_partition_is_refused(
        self, held, if_version
    ):
        with pytest.raises(PartitionMismatch):
            held.put("module", "tasks", "t1", {"project": "b"}, if_version)
        assert held.get("module", "tasks", "t1").data["project"] == "a"

    def test_a_create_only_put_of_an_id_held_elsewhere_is_a_version_conflict(
        self, held
    ):
        with pytest.raises(VersionConflict):
            held.put("module", "tasks", "t1", {"project": "b"}, 0)
        with pytest.raises(VersionConflict) as raised:
            held.batch("module", "b", [Put("tasks", "t1", {"project": "b"}, 0)], [])
        assert raised.value.index == 0

    @pytest.mark.parametrize(
        "operation",
        [
            Put("tasks", "t1", {"project": "b"}),
            Put("tasks", "t1", {"project": "b"}, 1),
            Delete("tasks", "t1"),
            Delete("tasks", "t1", 1),
        ],
        ids=["upsert", "update", "delete", "versioned-delete"],
    )
    def test_a_batch_naming_a_document_of_another_partition_is_refused(
        self, held, outbox, operation
    ):
        with pytest.raises(PartitionMismatch) as raised:
            held.batch(
                "module",
                "b",
                [Put("tasks", "new", {"project": "b"}), operation],
                [Event("x")],
            )
        assert raised.value.index == 1
        assert held.get("module", "tasks", "t1").version == 1
        assert held.count("module", "tasks", ()) == 1
        assert outbox.outbox_events("module", "b", 10) == []

    @pytest.mark.parametrize("if_version", [None, 1])
    def test_a_put_batch_into_another_partition_is_refused(self, held, if_version):
        with pytest.raises(PartitionMismatch):
            held.put_batch(
                "module",
                [
                    DocumentWrite("tasks", "new", {"project": "b"}, 0),
                    DocumentWrite("tasks", "t1", {"project": "b"}, if_version),
                ],
            )
        assert held.get("module", "tasks", "t1").data["project"] == "a"
        assert held.count("module", "tasks", ()) == 1

    def test_a_single_delete_by_id_reaches_any_partition(self, held):
        held.delete("module", "tasks", "t1", None)
        assert held.count("module", "tasks", ()) == 0


# --- Compound indexes ------------------------------------------------------

COLUMN = IndexSpec(equal=("project", "stage"), sort="rank")
LANE = IndexSpec(equal=("lane",), sort="rank")
# The sort field's type, its values (ties included) and a range on it.
ODD_STAGE = "s\\1'%\u00e9:"
SORT_KINDS = {
    "string": (["a", "b", "b", "c", "a\u00e9", "B\\'%", ""], ("rank", "gte", "b")),
    "float": ([2, 1.5, 1, 1.0, -3, 1e18, 0.0], ("rank", "lt", 2)),
    "int": ([5, -2, 5, 0, 7, 2**53, -(2**40)], ("rank", "gt", 0)),
    "bool": ([True, False, True, False, True, True, False], ("rank", "eq", True)),
    "datetime": (
        [
            datetime(2026, 1, 1, tzinfo=UTC),
            datetime(2025, 6, 1, 12, tzinfo=timezone(timedelta(hours=2))),
            datetime(2026, 1, 1, tzinfo=UTC),
            datetime(2027, 3, 4, 5, 6, 7, 891011, tzinfo=UTC),
            datetime(2024, 1, 1, tzinfo=UTC),
            datetime(2026, 1, 1, 0, 0, 1, tzinfo=UTC),
            datetime(2025, 6, 1, 10, tzinfo=UTC),
        ],
        ("rank", "lte", datetime(2026, 1, 1, tzinfo=UTC)),
    ),
}


def card_spec(name, kind, indexes=(), partition_key=None):
    return CollectionSpec(
        name=name,
        partition_key=partition_key,
        fields=(
            FieldSpec(name="project", type="string"),
            FieldSpec(name="stage", type="string", indexed=True),
            FieldSpec(name="lane", type="float"),
            FieldSpec(name="rank", type=kind),
        ),
        indexes=indexes,
    )


def card_documents(kind):
    """Three projects, two stages and documents without a stage (missing or
    null), ranks with ties, missing and null ranks; lanes 1 and 1.0."""
    values = SORT_KINDS[kind][0]
    documents = {}
    for index in range(60):
        data = {"project": f"p{index % 3}", "lane": 1 if index % 4 else 1.0}
        if index % 7 == 0:
            pass  # no stage
        elif index % 11 == 0:
            data["stage"] = None
        elif index % 17 == 0:
            data["stage"] = ODD_STAGE  # a backslash, a quote, % and ':'
        else:
            data["stage"] = f"s{index % 2}"
        if index % 9 == 0:
            pass  # no rank
        elif index % 13 == 0:
            data["rank"] = None
        else:
            data["rank"] = values[index % len(values)]
        if index % 5 == 0:
            data["flag"] = True
        data["body"] = "x" * (index * 37 % 400)
        documents[f"c{index:02}"] = data
    return documents


CARDS = CollectionSpec(
    name="cards",
    fields=(
        FieldSpec(name="project", type="string", indexed=True),
        FieldSpec(name="stage", type="string", indexed=True),
        FieldSpec(name="rank", type="string"),
    ),
    indexes=(COLUMN,),
)


def board_reads(adapter, spec=CARDS):
    """The SQL and parameters of a board column's reads on a SQL adapter:
    the first page (asc and desc), the next page by cursor, and the count of
    the column (project p3, stage s1, 100 cards a page)."""
    from contextlib import contextmanager

    reads: list[tuple[str, list]] = []
    transaction = adapter.transaction

    @contextmanager
    def recording(*, write=False):
        with transaction(write=write) as connection:

            class Recorder:
                read_only = True

                def execute(self, query, params=()):
                    if query.startswith(("SELECT id, data", "SELECT COUNT")):
                        reads.append((query, list(params)))
                    return connection.execute(query, params)

            yield Recorder()

    column = [("project", "eq", "p3"), ("stage", "eq", "s1")]
    adapter.transaction = recording
    try:
        first = adapter.find("module", spec.name, column, ("rank", "asc"), 100, None)
        adapter.find("module", spec.name, column, ("rank", "desc"), 100, None)
        assert first.cursor is not None
        adapter.find("module", spec.name, column, ("rank", "asc"), 100, first.cursor)
        adapter.count("module", spec.name, column)
    finally:
        del adapter.transaction
    assert len(reads) == 4
    return reads


class CompoundIndexContract:
    """Compound indexes: declaration, rules, merge, and the same results,
    order and pages with and without the index."""

    def test_a_collection_spec_gives_back_its_indexes(self, docs):
        docs.ensure_collection("module", card_spec("cards", "float", (COLUMN,)))
        assert docs.collection_spec("module", "cards").indexes == (COLUMN,)
        docs.ensure_collection("module", card_spec("cards", "float", (LANE, COLUMN)))
        docs.ensure_collection("module", CollectionSpec(name="cards"))
        assert docs.collection_spec("module", "cards").indexes == (COLUMN, LANE)

    @pytest.mark.parametrize(
        "spec",
        [
            CollectionSpec(name="cards", indexes=(COLUMN,)),  # undeclared
            card_spec("cards", "bytes", (COLUMN,)),
            card_spec("cards", "json", (COLUMN,)),
            card_spec("cards", "float", (IndexSpec(equal=("lane",), sort="title"),)),
        ],
    )
    def test_an_index_on_fields_without_a_scalar_type_changes_nothing(self, docs, spec):
        with pytest.raises(ValueError):
            docs.ensure_collection("module", spec)
        assert "cards" not in docs.collections("module")
        docs.ensure_collection("module", card_spec("cards", "float"))
        docs.put("module", "cards", "c1", {"project": "p", "rank": 1.5}, None)
        before = docs.collection_spec("module", "cards")
        # Invalid once merged: the new field is json. Its declaration fails
        # with the index, and the collection keeps its spec.
        with pytest.raises(ValueError):
            docs.ensure_collection(
                "module",
                CollectionSpec(
                    name="cards",
                    fields=(FieldSpec(name="note", type="json"),),
                    indexes=(COLUMN, IndexSpec(equal=("note",), sort="rank")),
                ),
            )
        assert docs.collection_spec("module", "cards") == before
        assert docs.get("module", "cards", "c1").version == 1

    def test_the_partition_key_cannot_be_the_sort_field_of_an_index(self, docs):
        docs.ensure_collection(
            "module", card_spec("cards", "string", partition_key="rank")
        )
        with pytest.raises(ValueError, match="partition key"):
            docs.ensure_collection(
                "module",
                card_spec(
                    "cards", "string", (IndexSpec(equal=("lane",), sort="rank"),)
                ),
            )
        assert docs.collection_spec("module", "cards").indexes == ()

    @pytest.mark.parametrize(
        "kind, partitioned",
        [(kind, False) for kind in sorted(SORT_KINDS)]
        + [("string", True), ("float", True)],
    )
    def test_the_same_results_order_and_pages_with_and_without_the_index(
        self, docs, kind, partitioned
    ):
        partition_key = "project" if partitioned else None
        docs.ensure_collection(
            "module", card_spec("plain", kind, partition_key=partition_key)
        )
        docs.ensure_collection(
            "module",
            card_spec("indexed", kind, (COLUMN, LANE), partition_key=partition_key),
        )
        for id, data in card_documents(kind).items():
            for collection in ("plain", "indexed"):
                docs.put("module", collection, id, data, None)
        range_ = SORT_KINDS[kind][1]
        column = [("project", "eq", "p1"), ("stage", "eq", "s1")]
        queries = [
            column,
            [("stage", "eq", "s0"), ("project", "eq", "p2")],
            [*column, range_],
            [*column, ("flag", "eq", True)],
            [*column, ("rank", "exists", False)],
            [("project", "eq", "p1"), ("stage", "eq", 1)],  # another type
            [("project", "eq", "p1"), ("stage", "eq", "none")],
            [("project", "eq", "p1"), ("stage", "eq", ODD_STAGE)],
            [("lane", "eq", 1.0)],  # 1 equals 1.0
            [("lane", "eq", 1)],
            [("lane", "eq", True)],  # a boolean is no number
            [("lane", "eq", "1")],
            [("project", "eq", "p0"), ("stage", "eq", "s1"), ("lane", "eq", 1)],
        ]
        for where in queries:
            assert docs.count("module", "plain", where) == docs.count(
                "module", "indexed", where
            ), where
            for order_by in (None, ("rank", "asc"), ("rank", "desc")):
                for limit, max_bytes in ((1000, None), (4, None), (5, 900)):
                    pages = {}
                    for collection in ("plain", "indexed"):
                        pages[collection] = []
                        cursor = None
                        while True:
                            page = docs.find(
                                "module",
                                collection,
                                where,
                                order_by,
                                limit,
                                cursor,
                                max_bytes=max_bytes,
                            )
                            pages[collection].append([d.id for d in page.items])
                            cursor = page.cursor
                            if cursor is None:
                                break
                    assert pages["plain"] == pages["indexed"], (where, order_by)
        everything = docs.find(
            "module", "indexed", column, ("rank", "asc"), 1000, None
        ).items
        assert everything and len(everything) == docs.count("module", "indexed", column)

    def test_a_cursor_made_before_the_index_continues_after_it(self, docs):
        docs.ensure_collection("module", card_spec("cards", "int"))
        for id, data in card_documents("int").items():
            docs.put("module", "cards", id, data, None)
        column = [("project", "eq", "p1"), ("stage", "eq", "s1")]
        for order_by in (("rank", "asc"), ("rank", "desc")):
            expected = [
                d.id
                for d in docs.find(
                    "module", "cards", column, order_by, 1000, None
                ).items
            ]
            assert len(expected) > 4
            first = docs.find("module", "cards", column, order_by, 3, None)
            docs.ensure_collection("module", card_spec("cards", "int", (COLUMN,)))
            found = [d.id for d in first.items]
            cursor = first.cursor
            while cursor is not None:
                page = docs.find("module", "cards", column, order_by, 3, cursor)
                found.extend(d.id for d in page.items)
                cursor = page.cursor
            assert found == expected


class DocumentSecondaryAdapterContract(
    PartitionContract, CompoundIndexContract, PortableValueContract, ABC
):
    @pytest.mark.parametrize("sign", [1, -1])
    def test_decimal_numeric_equality_ranges_uniqueness_and_paging(self, docs, sign):
        from naas_abi_core.services.document.DocumentService import DocumentService

        service = DocumentService(docs, "module")
        values = {
            "float": sign * 1.0000000000000001e18,
            "decimal": sign * 1000000000000000100,
            "binary": sign * 1000000000000000128,
        }
        service.ensure_collection(
            CollectionSpec(
                name="records",
                fields=(FieldSpec(name="x", type="float", indexed=True),),
            )
        )
        for id, value in values.items():
            service.put("records", id, {"x": value, "nested": [value]})
        for value in (values["float"], values["decimal"]):
            assert {
                d.id for d in service.find("records", where=[("x", "eq", value)]).items
            } == {"float", "decimal"}
            assert service.count("records", [("nested", "eq", [value])]) == 2
            assert service.count("records", [("nested", "contains", value)]) == 2
        assert service.get("records", "float").data["x"] == values["decimal"]
        for direction in ("asc", "desc"):
            expected = (
                ["decimal", "float", "binary"]
                if sign == 1
                else ["binary", "decimal", "float"]
            )
            if direction == "desc":
                expected.reverse()
            assert [
                d.id
                for d in service.iterate("records", order_by=("x", direction), batch=1)
            ] == expected
        assert [
            d.id
            for d in service.find(
                "records", where=[("x", "gt" if sign == 1 else "lt", values["float"])]
            ).items
        ] == ["binary"]
        service.ensure_collection(
            CollectionSpec(
                name="unique", fields=(FieldSpec(name="x", type="float", unique=True),)
            )
        )
        service.put("unique", "float", {"x": values["float"]})
        service.put("unique", "binary", {"x": values["binary"]})
        with pytest.raises(UniqueViolation):
            service.put("unique", "decimal", {"x": values["decimal"]})

    @pytest.mark.parametrize("kind", ["string", "bytes", "unicode"])
    def test_index_hint_accepts_long_incompressible_values(self, docs, kind):
        import random
        import string

        from naas_abi_core.services.document.DocumentService import DocumentService

        rng = random.Random(1258)
        prefix = "".join(rng.choices(string.ascii_letters + string.digits, k=5000))
        if kind == "unicode":
            prefix = "".join(chr(rng.randrange(0x10000, 0x10FFFF)) for _ in range(5000))
            kind = "string"
        values = [prefix + suffix for suffix in ("a", "b", "c")]
        if kind == "bytes":
            values = [value.encode() for value in values]
        service = DocumentService(docs, "module")
        service.put("records", "0", {"x": values[0]})
        service.ensure_collection(
            CollectionSpec(
                name="records", fields=(FieldSpec(name="x", type=kind, indexed=True),)
            )
        )
        for i, value in enumerate(values[1:], 1):
            service.put("records", str(i), {"x": value})
        service.ensure_collection(CollectionSpec(name="records"))
        assert service.count("records", [("x", "eq", values[1])]) == 1
        assert service.count("records", [("x", "gt", values[0])]) == 2
        for direction in ("asc", "desc"):
            expected = ["0", "1", "2"] if direction == "asc" else ["2", "1", "0"]
            assert [
                d.id
                for d in service.iterate("records", order_by=("x", direction), batch=1)
            ] == expected

    @pytest.mark.parametrize("kind", ["string", "bytes"])
    def test_unique_index_accepts_long_incompressible_values(self, docs, kind):
        import random
        import string

        from naas_abi_core.services.document.DocumentService import DocumentService

        rng = random.Random(1258)
        prefix = "".join(rng.choices(string.ascii_letters + string.digits, k=5000))
        values = [prefix + suffix for suffix in ("a", "b")]
        if kind == "bytes":
            values = [value.encode() for value in values]
        service = DocumentService(docs, "module")
        service.ensure_collection(
            CollectionSpec(
                name="records", fields=(FieldSpec(name="x", type=kind, unique=True),)
            )
        )
        service.put("records", "0", {"x": values[0]})
        service.put("records", "1", {"x": values[1]})
        with pytest.raises(UniqueViolation):
            service.put("records", "2", {"x": values[0]})

    def test_generator_filters_cannot_expand_bulk_deletion(self, docs):
        from naas_abi_core.services.document.DocumentService import DocumentService

        service = DocumentService(docs, "module")
        for id, keep in (("a", False), ("b", True), ("c", False), ("d", True)):
            service.put("records", id, {"keep": keep})
        where = [("keep", "eq", False)]
        assert service.count("records", iter(where)) == 2
        assert [
            doc.id for doc in service.iterate("records", where=iter(where), batch=1)
        ] == ["a", "c"]
        assert service.delete_many("records", iter(where)) == 2
        assert [doc.id for doc in service.iterate("records")] == ["b", "d"]

    def test_adapter_generator_filters_are_not_consumed_by_validation(self, docs):
        docs.put("module", "records", "one", {"x": 1}, None)
        docs.put("module", "records", "two", {"x": 2}, None)
        where = [("x", "eq", 1)]
        assert docs.count("module", "records", iter(where)) == 1
        assert [
            doc.id
            for doc in docs.find("module", "records", iter(where), None, 10, None).items
        ] == ["one"]

    def test_cursor_accepts_reordered_and_predicates(self, docs):
        for id in ("a", "b", "c"):
            docs.put("module", "records", id, {"x": 1, "y": True}, None)
        where = [("x", "eq", 1), ("y", "eq", True)]
        first = docs.find("module", "records", where, None, 1, None)
        second = docs.find("module", "records", where[::-1], None, 1, first.cursor)
        assert second.items[0].id == "b"

    def test_catalog_changes_from_peer_are_visible_after_prior_reads(self, docs, peer):
        docs.put("module", "records", "one", {"x": 1}, None)
        peer.ensure_collection(
            "module",
            CollectionSpec(name="records", fields=(FieldSpec(name="x", type="int"),)),
        )
        with pytest.raises(ValueError, match="type int"):
            docs.put("module", "records", "two", {"x": "bad"}, None)
        peer.drop_collection("module", "records")
        with pytest.raises(CollectionNotFound):
            docs.get("module", "records", "one")

    def test_invalid_type_declaration_preserves_existing_data_and_catalog(self, docs):
        docs.put("module", "records", "legacy", {"x": "text"}, None)
        spec = CollectionSpec(name="records", fields=(FieldSpec(name="x", type="int"),))
        with pytest.raises(ValueError, match="module.records.*legacy.*Migrate"):
            docs.ensure_collection("module", spec)
        docs.ensure_collection("module", CollectionSpec(name="records"))
        assert docs.get("module", "records", "legacy").data == {"x": "text"}
        docs.put("module", "records", "new", {"x": "still allowed"}, None)

    def test_delete_zero_is_a_version_conflict_even_for_absent_documents(self, docs):
        with pytest.raises(VersionConflict):
            docs.delete("module", "records", "absent", 0)

    @pytest.mark.parametrize(
        "field", ["a.b'\"$", 'quote"and\\slash', "line\nbreak", "$tag", "caf\u00e9"]
    )
    def test_literal_field_names_preserve_queries_and_uniqueness(self, adapter, field):
        adapter.ensure_collection(
            "module",
            CollectionSpec(
                name="literal",
                fields=(
                    FieldSpec(name=field, type="string", indexed=True, unique=True),
                ),
            ),
        )
        adapter.put("module", "literal", "first", {field: "value"}, None)
        with pytest.raises(UniqueViolation):
            adapter.put("module", "literal", "duplicate", {field: "value"}, None)
        assert adapter.count("module", "literal", [(field, "eq", "value")]) == 1
        assert (
            adapter.find(
                "module", "literal", [(field, "in", ["value"])], (field, "asc"), 1, None
            )
            .items[0]
            .id
            == "first"
        )

    def test_cursor_sort_keys_match_database_order_for_every_value_kind(self, docs):
        values = [
            None,
            False,
            True,
            -1,
            0,
            9,
            10,
            "",
            "a",
            "z",
            datetime(2026, 1, 1, tzinfo=UTC),
            b"",
            b"\x00",
            b"\xff",
            [],
            [1],
            {},
            {"a": 1},
        ]
        for index, value in enumerate(values):
            docs.put("module", "records", f"{index:02}", {"x": value}, None)
        for direction in ("asc", "desc"):
            found, cursor = [], None
            while True:
                page = docs.find("module", "records", (), ("x", direction), 1, cursor)
                found.extend(item.id for item in page.items)
                cursor = page.cursor
                if cursor is None:
                    break
            expected = [f"{index:02}" for index in range(len(values))]
            assert found == (expected if direction == "asc" else expected[::-1])

    @pytest.fixture
    @abstractmethod
    def adapter(self) -> IDocumentAdapter:
        raise NotImplementedError

    @pytest.fixture
    def docs(self, adapter):
        adapter.ensure_collection("module", CollectionSpec(name="records"))
        return adapter

    def test_a_collection_spec_reads_back_as_declared_and_merged(self, docs):
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="people",
                fields=(
                    FieldSpec(name="email", type="string", unique=True),
                    FieldSpec(name="age", type="int", indexed=True),
                ),
                unique_together=(("first", "last"),),
            ),
        )
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="people", fields=(FieldSpec(name="note", type="json"),)
            ),
        )

        spec = docs.collection_spec("module", "people")

        assert spec.name == "people"
        assert {f.name: (f.type, f.indexed, f.unique) for f in spec.fields} == {
            "email": ("string", False, True),
            "age": ("int", True, False),
            "note": ("json", False, False),
        }
        assert spec.unique_together == (("first", "last"),)
        assert docs.collection_spec("module", "records") == CollectionSpec(
            name="records"
        )
        with pytest.raises(CollectionNotFound):
            docs.collection_spec("module", "absent")
        with pytest.raises(CollectionNotFound):
            docs.collection_spec("another", "people")

    @pytest.mark.parametrize("value", ROUND_TRIP_VALUES)
    def test_every_value_round_trips(self, docs, value):
        written = docs.put("module", "records", "id", {"value": value}, None)
        read = docs.get("module", "records", "id")
        assert read == written
        assert read.data["value"] == value
        assert type(read.data["value"]) is type(value)
        assert read.created_at.utcoffset() == timedelta(0)
        assert read.updated_at >= read.created_at
        assert read.version == 1
        assert docs.count("module", "records", [("value", "eq", value)]) == 1

    def test_independent_adapters_share_data_constraints_and_atomic_writes(
        self, docs, peer
    ):
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="records", fields=(FieldSpec(name="x", type="int", unique=True),)
            ),
        )
        docs.put("module", "records", "id", {"x": 1}, None)
        peer.ensure_collection("module", CollectionSpec(name="records"))
        assert peer.get("module", "records", "id").data == {"x": 1}
        with pytest.raises(UniqueViolation):
            peer.put("module", "records", "duplicate", {"x": 1}, None)

        def update(adapter):
            try:
                adapter.put("module", "records", "id", {"x": 2}, 1)
                return True
            except VersionConflict:
                return False

        with ThreadPoolExecutor(max_workers=2) as executor:
            assert sum(executor.map(update, [docs, peer])) == 1
        assert peer.get("module", "records", "id").version == 2

    def test_concurrent_unconditional_writes_increment_every_version(self, docs, peer):
        def update(adapter):
            return adapter.put("module", "records", "id", {}, None).version

        with ThreadPoolExecutor(max_workers=4) as executor:
            assert sorted(executor.map(update, [docs, peer] * 5)) == list(range(1, 11))

    def test_cursor_rejects_other_queries_and_invalid_tokens(self, docs):
        for id in ("a", "b"):
            docs.put("module", "records", id, {"x": 1}, None)
        cursor = docs.find("module", "records", (), None, 1, None).cursor
        for invalid in ("not-a-cursor", "e30=", "bnVsbA==", cursor):
            with pytest.raises(ValueError, match="cursor"):
                docs.find("module", "records", [("x", "eq", 1)], None, 1, invalid)

    def test_typed_fields_reject_incompatible_values_and_type_changes(self, docs):
        docs.ensure_collection(
            "module",
            CollectionSpec(name="records", fields=(FieldSpec(name="x", type="int"),)),
        )
        for value in (True, "1", 1.5):
            with pytest.raises(ValueError, match="type"):
                docs.put("module", "records", "id", {"x": value}, None)
        with pytest.raises(ValueError, match="type"):
            docs.ensure_collection(
                "module",
                CollectionSpec(
                    name="records", fields=(FieldSpec(name="x", type="string"),)
                ),
            )

    def test_numeric_range_preserves_large_integer_precision(self, docs):
        for id, value in [("a", 2**53), ("b", 2**53 + 1), ("c", 2**63 - 1)]:
            docs.put("module", "records", id, {"x": value}, None)
        page = docs.find(
            "module", "records", [("x", "gt", float(2**53))], ("x", "asc"), 1, None
        )
        assert [doc.id for doc in page.items] == ["b"]
        page = docs.find(
            "module",
            "records",
            [("x", "gt", float(2**53))],
            ("x", "asc"),
            1,
            page.cursor,
        )
        assert [doc.id for doc in page.items] == ["c"]

    def test_large_finite_floats_remain_portable_after_read_and_during_paging(
        self, docs
    ):
        values = [
            -1.7976931348623157e308,
            -1e100,
            -1e20,
            1e20,
            1e100,
            1.7976931348623157e308,
        ]
        for index, value in enumerate(values):
            id = str(index)
            docs.put("module", "records", id, {"x": value, "nested": [value]}, None)
            stored = docs.get("module", "records", id)
            assert stored.data == {"x": value, "nested": [value]}
            docs.put("module", "records", id, stored.data, stored.version)
        cursor, found = None, []
        while True:
            page = docs.find("module", "records", (), ("x", "asc"), 1, cursor)
            found.extend(doc.id for doc in page.items)
            cursor = page.cursor
            if cursor is None:
                break
        assert found == [str(index) for index in range(len(values))]

    def test_byte_sort_and_exact_nested_array_membership(self, docs):
        for id, value in [("a", b"\xff"), ("b", b"\x00"), ("c", b"\x01")]:
            docs.put(
                "module", "records", id, {"x": value, "array": [{"a": [1, True]}]}, None
            )
        page = docs.find(
            "module",
            "records",
            [("array", "contains", {"a": [1.0, True]})],
            ("x", "asc"),
            10,
            None,
        )
        assert [doc.id for doc in page.items] == ["b", "c", "a"]
        assert (
            docs.count("module", "records", [("array", "contains", {"a": [1, 1]})]) == 0
        )

    def test_collection_lifecycle_and_namespaces(self, docs):
        docs.put("module", "records", "id", {}, None)
        docs.ensure_collection("module", CollectionSpec(name="records"))
        docs.ensure_collection("other", CollectionSpec(name="records"))
        assert docs.collections("module") == ["records"]
        assert docs.collections("unknown") == []
        with pytest.raises(DocumentNotFound):
            docs.get("other", "records", "id")
        docs.drop_collection("other", "records")
        assert docs.get("module", "records", "id").version == 1
        with pytest.raises(CollectionNotFound):
            docs.put("other", "records", "id", {}, None)
        docs.drop_collection("module", "records")
        docs.ensure_collection("module", CollectionSpec(name="records"))
        assert docs.count("module", "records", ()) == 0

    def test_namespaces_lists_each_namespace_holding_a_collection(self, adapter):
        adapter.ensure_collection("zeta.module", CollectionSpec(name="a"))
        adapter.ensure_collection("alpha.module", CollectionSpec(name="b"))
        adapter.ensure_collection("alpha.module", CollectionSpec(name="c"))
        adapter.put("alpha.module", "b", "id", {}, None)

        names = adapter.namespaces()

        assert {"alpha.module", "zeta.module"} <= set(names)
        assert names == sorted(names)
        assert len(names) == len(set(names))

        adapter.drop_collection("zeta.module", "a")
        assert "zeta.module" not in adapter.namespaces()
        assert "alpha.module" in adapter.namespaces()

    @pytest.mark.parametrize("operation", ["get", "put", "delete", "find", "count"])
    def test_missing_collection_raises(self, adapter, operation):
        args = {
            "get": ("id",),
            "put": ("id", {}, None),
            "delete": ("id", None),
            "find": ((), None, 10, None),
            "count": ((),),
        }
        with pytest.raises(CollectionNotFound):
            getattr(adapter, operation)("none", "missing", *args[operation])

    def test_compare_and_swap(self, docs):
        first = docs.put("module", "records", "id", {"old": True}, 0)
        second = docs.put("module", "records", "id", {"new": True}, first.version)
        assert second.version == 2
        assert second.created_at == first.created_at
        assert second.data == {"new": True}
        for version in (0, first.version):
            with pytest.raises(VersionConflict):
                docs.put("module", "records", "id", {}, version)
            with pytest.raises(VersionConflict):
                docs.delete("module", "records", "id", version)
        with pytest.raises(VersionConflict):
            docs.put("module", "records", "missing", {}, 1)
        docs.delete("module", "records", "id", second.version)
        with pytest.raises(DocumentNotFound):
            docs.get("module", "records", "id")
        docs.delete("module", "records", "id", None)
        with pytest.raises(VersionConflict):
            docs.delete("module", "records", "id", 2)

    # --- put_batch: every write in one transaction (#1847) ----------------------

    def test_a_batch_applies_its_writes_in_order_and_returns_their_versions(self, docs):
        docs.ensure_collection("module", CollectionSpec(name="other"))
        docs.put("module", "records", "existing", {"n": 0}, None)

        versions = docs.put_batch(
            "module",
            [
                DocumentWrite("records", "new", {"n": 1}, 0),
                DocumentWrite("records", "existing", {"n": 2}, 1),
                DocumentWrite("other", "loose", {"n": 3}),
                DocumentWrite("records", "new", {"n": 4}, 1),  # the write above
                DocumentWrite("other", "loose", {"n": 5}, None),
            ],
        )

        assert versions == [1, 2, 1, 2, 2]
        assert docs.get("module", "records", "new").data == {"n": 4}
        assert docs.get("module", "records", "existing").data == {"n": 2}
        loose = docs.get("module", "other", "loose")
        assert (loose.data, loose.version) == ({"n": 5}, 2)
        assert docs.put_batch("module", []) == []

    @pytest.mark.parametrize(
        "failing, error",
        [
            (DocumentWrite("records", "existing", {}, 0), VersionConflict),
            (DocumentWrite("records", "existing", {}, 7), VersionConflict),
            (DocumentWrite("records", "absent", {}, 1), VersionConflict),
            (DocumentWrite("missing", "x", {}), CollectionNotFound),
            (DocumentWrite("typed", "x", {"n": "text"}), ValueError),
            (DocumentWrite("typed", "x", {"email": "a@b"}), UniqueViolation),
            (DocumentWrite("records", "x", {"bad": "a\x00b"}), ValueError),
        ],
    )
    def test_a_batch_with_a_failing_write_writes_nothing(self, docs, failing, error):
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="typed",
                fields=(
                    FieldSpec(name="n", type="int"),
                    FieldSpec(name="email", type="string", unique=True),
                ),
            ),
        )
        docs.put("module", "records", "existing", {"n": 0}, None)
        docs.put("module", "typed", "taken", {"email": "a@b"}, None)

        with pytest.raises(error):
            docs.put_batch(
                "module",
                [
                    DocumentWrite("records", "first", {"n": 1}, 0),
                    DocumentWrite("records", "existing", {"n": 1}, 1),
                    failing,
                    DocumentWrite("typed", "last", {"n": 1}),
                ],
            )

        assert docs.count("module", "records", []) == 1
        existing = docs.get("module", "records", "existing")
        assert (existing.data, existing.version) == ({"n": 0}, 1)
        assert [
            d.id for d in docs.find("module", "typed", (), None, 10, None).items
        ] == ["taken"]

    def test_a_batch_creating_one_id_twice_conflicts_and_writes_nothing(self, docs):
        with pytest.raises(VersionConflict):
            docs.put_batch(
                "module",
                [
                    DocumentWrite("records", "a", {"n": 1}, 0),
                    DocumentWrite("records", "b", {"n": 1}, 0),
                    DocumentWrite("records", "a", {"n": 2}, 0),
                ],
            )
        assert docs.count("module", "records", []) == 0

    def test_a_full_batch_of_creations_across_collections(self, docs):
        docs.ensure_collection("module", CollectionSpec(name="other"))
        writes = [
            DocumentWrite(
                "records" if n % 300 < 200 else "other", f"d{n:04}", {"n": n}, 0
            )
            for n in range(MAX_BATCH_WRITES)
        ]

        assert docs.put_batch("module", writes) == [1] * MAX_BATCH_WRITES

        records = docs.count("module", "records", [])
        assert records + docs.count("module", "other", []) == MAX_BATCH_WRITES
        assert docs.get("module", "other", "d0250").data == {"n": 250}
        assert records == sum(1 for n in range(MAX_BATCH_WRITES) if n % 300 < 200)

    def test_a_batch_holds_at_most_the_limit(self, docs):
        with pytest.raises(ValueError, match="at most"):
            docs.put_batch(
                "module",
                [
                    DocumentWrite("records", f"d{n}", {})
                    for n in range(MAX_BATCH_WRITES + 1)
                ],
            )
        assert docs.count("module", "records", []) == 0

    def test_concurrent_batches_on_the_same_ids_have_one_winner(self, docs, peer):
        def write(adapter_and_tag):
            adapter, tag = adapter_and_tag
            try:
                adapter.put_batch(
                    "module",
                    [
                        DocumentWrite("records", f"d{n}", {"tag": tag}, 0)
                        for n in range(20)
                    ],
                )
                return True
            except VersionConflict:
                return False

        with ThreadPoolExecutor(max_workers=4) as executor:
            outcomes = list(
                executor.map(write, [(docs, 0), (peer, 1), (docs, 2), (peer, 3)])
            )

        assert sum(outcomes) == 1
        winner = outcomes.index(True)
        stored = docs.find("module", "records", (), None, 100, None).items
        assert len(stored) == 20
        assert {d.data["tag"] for d in stored} == {winner}

    def test_concurrent_cas_has_one_winner(self, docs):
        docs.put("module", "records", "id", {}, 0)

        def update(i):
            try:
                docs.put("module", "records", "id", {"winner": i}, 1)
                return True
            except VersionConflict:
                return False

        with ThreadPoolExecutor(max_workers=4) as executor:
            assert sum(executor.map(update, range(4))) == 1

    def test_ordering_is_numeric_and_paging_handles_ties_and_nulls(self, docs):
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="records", fields=(FieldSpec(name="n", type="int", indexed=True),)
            ),
        )
        for id, data in [
            ("a", {}),
            ("b", {"n": None}),
            ("c", {"n": 9}),
            ("d", {"n": 10}),
            ("e", {"n": 10}),
        ]:
            docs.put("module", "records", id, data, None)
        for direction, expected in [("asc", list("abcde")), ("desc", list("edcba"))]:
            cursor = None
            found = []
            while True:
                page = docs.find("module", "records", (), ("n", direction), 2, cursor)
                found.extend(doc.id for doc in page.items)
                cursor = page.cursor
                if cursor is None:
                    break
            assert found == expected

    def test_cursor_is_stable_after_insert_and_deleted_anchor(self, docs):
        for id in ("b", "d", "f"):
            docs.put("module", "records", id, {"n": ord(id)}, None)
        page = docs.find("module", "records", (), ("n", "asc"), 2, None)
        docs.put("module", "records", "a", {"n": 1}, None)
        docs.put("module", "records", "e", {"n": ord("e")}, None)
        docs.delete("module", "records", "d", None)
        page = docs.find("module", "records", (), ("n", "asc"), 2, page.cursor)
        assert [doc.id for doc in page.items] == ["e", "f"]
        assert page.cursor is None

    @pytest.mark.parametrize(
        ("where", "expected"),
        [
            ([("x", "eq", None)], ["null"]),
            ([("x", "ne", None)], ["array", "bool", "nine", "object", "ten", "text"]),
            ([("x", "exists", False)], ["missing"]),
            ([("x", "eq", True)], ["bool"]),
            ([("x", "gt", 9)], ["ten"]),
            ([("x", "gte", 9), ("x", "lte", 10)], ["nine", "ten"]),
            ([("x", "lt", 10)], ["nine"]),
            ([("x", "in", [9, None])], ["nine", "null"]),
            ([("x", "nin", [9, None])], ["array", "bool", "object", "ten", "text"]),
            ([("x", "in", [])], []),
            ([("x", "contains", 9)], ["array"]),
            ([("x", "contains", {"z": 2})], []),
            ([("x", "eq", {"z": 2, "a": 1})], ["object"]),
        ],
    )
    def test_predicates(self, docs, where, expected):
        for id, data in [
            ("missing", {}),
            ("null", {"x": None}),
            ("bool", {"x": True}),
            ("nine", {"x": 9}),
            ("ten", {"x": 10}),
            ("text", {"x": "10"}),
            ("array", {"x": [9, {"z": 2, "a": 1}]}),
            ("object", {"x": {"a": 1, "z": 2}}),
        ]:
            docs.put("module", "records", id, data, None)
        assert [
            doc.id
            for doc in docs.find("module", "records", where, None, 100, None).items
        ] == expected
        assert docs.count("module", "records", where) == len(expected)

    def test_unique_sparse_compound_and_additive_declarations(self, docs):
        spec = CollectionSpec(
            name="records",
            fields=(FieldSpec(name="email", type="string", unique=True),),
            unique_together=(("team", "slug"),),
        )
        docs.ensure_collection("module", spec)
        docs.ensure_collection("module", CollectionSpec(name="records"))
        for id, data in [
            ("a", {}),
            ("b", {}),
            ("c", {"email": None}),
            ("d", {"email": None}),
        ]:
            docs.put("module", "records", id, data, None)
        docs.put(
            "module", "records", "one", {"email": "a", "team": "t", "slug": "s"}, None
        )
        for data in ({"email": "a"}, {"team": "t", "slug": "s"}):
            with pytest.raises(UniqueViolation):
                docs.put("module", "records", "two", data, None)
        assert docs.count("module", "records", ()) == 5
        docs.ensure_collection("other", spec)
        docs.put(
            "other", "records", "one", {"email": "a", "team": "t", "slug": "s"}, None
        )

    def test_adding_unique_constraint_checks_existing_data_and_rolls_back(self, docs):
        for id in ("a", "b"):
            docs.put("module", "records", id, {"x": 1}, None)
        with pytest.raises(UniqueViolation):
            docs.ensure_collection(
                "module",
                CollectionSpec(
                    name="records",
                    fields=(FieldSpec(name="x", type="int", unique=True),),
                ),
            )
        docs.put("module", "records", "c", {"x": 1}, None)
        docs.delete("module", "records", "a", None)
        docs.delete("module", "records", "b", None)
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="records", fields=(FieldSpec(name="x", type="int", unique=True),)
            ),
        )

    def test_naive_datetime_is_rejected_recursively(self, docs):
        naive = datetime(2026, 1, 1)  # exercise naive-date rejection
        with pytest.raises(ValueError, match="timezone"):
            docs.put(
                "module",
                "records",
                "bad",
                {"nested": [naive]},
                None,
            )

    def test_datetime_comparison_normalizes_offsets(self, docs):
        first = datetime(2026, 1, 1, 1, tzinfo=timezone(timedelta(hours=2)))
        second = datetime(2026, 1, 1, tzinfo=UTC)
        docs.put("module", "records", "a", {"date": first}, None)
        docs.put("module", "records", "b", {"date": second}, None)
        page = docs.find(
            "module", "records", [("date", "lt", second)], ("date", "asc"), 10, None
        )
        assert [doc.id for doc in page.items] == ["a"]

    def test_names_and_predicate_values_are_not_sql(self, adapter):
        name = "x'%s?; DROP TABLE abi_documents; --"
        field = "a.b'\"$"
        adapter.ensure_collection(
            name,
            CollectionSpec(
                name=name, fields=(FieldSpec(name=field, type="string", unique=True),)
            ),
        )
        adapter.put(name, name, name, {field: name}, None)
        page = adapter.find(name, name, [(field, "eq", name)], (field, "asc"), 1, None)
        assert page.items[0].id == name

    # ------------------------------------------------------------------
    # max_bytes: pages bounded by size as well as by count.
    # ------------------------------------------------------------------

    def _pages(self, docs, order_by, limit, max_bytes):
        pages, cursor = [], None
        while True:
            page = docs.find(
                "module", "records", [], order_by, limit, cursor, max_bytes=max_bytes
            )
            pages.append(page)
            cursor = page.cursor
            if cursor is None:
                return pages

    @pytest.mark.parametrize("order_by", [None, ("n", "desc")])
    def test_max_bytes_cuts_pages_and_cursors_continue_without_gap_or_repeat(
        self, docs, order_by
    ):
        for n in range(10):
            docs.put(
                "module", "records", f"d{n:02d}", {"n": n, "text": "x" * 1000}, None
            )

        pages = self._pages(docs, order_by, limit=10, max_bytes=3_000)

        assert len(pages) > 1
        assert all(1 <= len(page.items) <= 3 for page in pages)  # ~1 KB each
        ids = [doc.id for page in pages for doc in page.items]
        expected = [f"d{n:02d}" for n in range(10)]
        assert ids == (expected if order_by is None else expected[::-1])

    def test_an_item_larger_than_max_bytes_comes_back_alone(self, docs):
        docs.put("module", "records", "a", {"text": "small"}, None)
        docs.put("module", "records", "b", {"text": "x" * 10_000}, None)
        docs.put("module", "records", "c", {"text": "small"}, None)

        pages = self._pages(docs, None, limit=10, max_bytes=1_000)

        assert [[doc.id for doc in page.items] for page in pages] == [
            ["a"],
            ["b"],
            ["c"],
        ]
        assert (
            docs.find(
                "module",
                "records",
                [("text", "ne", "small")],
                None,
                10,
                None,
                max_bytes=1,
            )
            .items[0]
            .id
            == "b"
        )

    def test_limit_still_caps_a_page_within_max_bytes(self, docs):
        for id in "abcde":
            docs.put("module", "records", id, {"text": "small"}, None)

        page = docs.find("module", "records", [], None, 2, None, max_bytes=1_000_000)

        assert [doc.id for doc in page.items] == ["a", "b"] and page.cursor

    # -- aggregate: the figures of the matching documents, computed in the store ----

    @staticmethod
    def _aggregate(docs, *groupings, where=(), order_by=None, limit=None):
        figures = docs.aggregate("module", "records", where, groupings, order_by, limit)
        by_key = [
            {group.keys: group for group in groups} for groups in figures.groupings
        ]
        return (*by_key, figures.truncated)

    def test_aggregate_counts_dates_and_ranks_fields_inside_objects(self, docs):
        base = datetime(2026, 1, 1, tzinfo=UTC)
        for n in range(1, 11):
            docs.put(
                "module",
                "records",
                f"d{n}",
                {
                    "at": base + timedelta(seconds=n),
                    "who": "ada" if n % 2 else "bob",
                    "attributes": {"ms": n * 1.5, "code": 200 if n < 9 else 500},
                },
                None,
            )
        ms, code = ("attributes", "ms"), Key(("attributes", "code"))
        everything, steps, people, truncated = self._aggregate(
            docs,
            Grouping(quantile_of=ms, quantile=0.95),
            Grouping(by=(Key(("at",), since=base, step_seconds=5), code)),
            Grouping(by=(Key(("who",)),), latest=("at",), quantile_of=ms, quantile=0.5),
        )
        assert everything == {(): Group((), 10, None, 15.0)}
        assert {keys: group.count for keys, group in steps.items()} == {
            (base, 200): 4,
            (base + timedelta(seconds=5), 200): 4,
            (base + timedelta(seconds=5), 500): 1,
            (base + timedelta(seconds=10), 500): 1,
        }
        assert people == {
            ("ada",): Group(("ada",), 5, base + timedelta(seconds=9), 7.5),
            ("bob",): Group(("bob",), 5, base + timedelta(seconds=10), 9.0),
        }
        assert truncated is False

    def test_aggregate_reads_only_what_matches_and_the_first_ones_in_order(self, docs):
        for n in range(6):
            docs.put("module", "records", f"d{n}", {"n": n, "even": n % 2 == 0}, None)
        largest = Grouping(quantile_of=("n",), quantile=1)
        even = [("even", "eq", True)]
        assert self._aggregate(docs, largest, where=even) == (
            {(): Group((), 3, None, 4)},
            False,
        )
        assert self._aggregate(
            docs, largest, where=even, order_by=("n", "asc"), limit=2
        ) == ({(): Group((), 2, None, 2)}, True)
        assert self._aggregate(
            docs, largest, where=even, order_by=("n", "desc"), limit=3
        ) == ({(): Group((), 3, None, 4)}, False)
        assert self._aggregate(docs, largest, where=[("n", "gt", 9)]) == ({}, False)
        assert self._aggregate(docs, Grouping()) == ({(): Group((), 6)}, False)

    def test_aggregate_limits_a_range_of_dates_in_its_order(self, docs):
        base = datetime(2026, 1, 1, tzinfo=UTC)
        for n in range(6):
            data = {"at": base + timedelta(hours=n), "n": n}
            docs.put("module", "records", f"d{n}", data, None)
        largest = Grouping(latest=("at",), quantile_of=("n",), quantile=1)
        where = [("at", "gte", base + timedelta(hours=1))]
        for direction, newest in (("asc", 2), ("desc", 5)):
            at = base + timedelta(hours=newest)
            assert self._aggregate(
                docs, largest, where=where, order_by=("at", direction), limit=2
            ) == ({(): Group((), 2, at, newest)}, True)

    def test_aggregate_without_an_order_limits_by_id(self, docs):
        base = datetime(2026, 1, 1, tzinfo=UTC)
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="records",
                fields=(FieldSpec(name="at", type="datetime", indexed=True),),
            ),
        )
        for n in range(4):
            data = {"at": base - timedelta(hours=n), "n": n}
            docs.put("module", "records", f"d{n}", data, None)
        largest = Grouping(quantile_of=("n",), quantile=1)
        where = [("at", "lte", base)]
        assert self._aggregate(docs, largest, where=where, limit=2) == (
            {(): Group((), 2, None, 1)},
            True,
        )

    def test_aggregate_reads_an_indexed_range_of_dates_as_find_does(self, docs):
        base = datetime(2026, 1, 1, tzinfo=UTC)
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="records",
                fields=(FieldSpec(name="at", type="json", indexed=True),),
            ),
        )
        for n in range(8):
            data = {"at": base + timedelta(hours=n), "n": n, "who": "ab"[n % 2]}
            docs.put("module", "records", f"d{n}", {**data, "even": n % 2 == 0}, None)
        for n, other in enumerate(
            ("2026-01-01", 5, None, True, b"~", [base], {"a": 1})
        ):
            docs.put("module", "records", f"x{n}", {"at": other, "n": 99}, None)
        docs.put("module", "records", "absent", {"n": 99}, None)
        docs.ensure_collection("other", CollectionSpec(name="records"))
        docs.put("other", "records", "d", {"at": base, "n": 99}, None)

        two, five = base + timedelta(hours=2), base + timedelta(hours=5)
        paris = timezone(timedelta(hours=1))
        for where in (
            [("at", "gte", two), ("at", "lte", five)],
            [("at", "gt", two), ("at", "lt", five)],
            [("at", "gte", two), ("at", "gt", base), ("at", "lt", five)],
            [("at", "gte", two.astimezone(paris))],
            [("at", "lt", five)],
            [("at", "gte", base), ("who", "eq", "a")],
            [("at", "gte", base), ("who", "in", ["a", "z"])],
            [("at", "gte", base), ("who", "in", [])],
            [("at", "gte", base), ("who", "eq", "a"), ("even", "eq", False)],
            [("at", "gte", base), ("n", "gt", 3), ("who", "ne", "a")],
            [("at", "gt", five + timedelta(days=9))],
        ):
            for direction in ("asc", "desc"):
                order = ("at", direction)
                found = docs.find("module", "records", where, order, 100, None).items
                numbers = [doc.data["n"] for doc in found]
                by_number = Grouping(by=(Key(("n",)),))
                every, _ = self._aggregate(docs, by_number, where=where)
                assert set(every) == {(n,) for n in numbers}, where
                for limit in (1, 2, 50):
                    first, truncated = self._aggregate(
                        docs, by_number, where=where, order_by=order, limit=limit
                    )
                    assert set(first) == {(n,) for n in numbers[:limit]}, where
                    assert truncated == (len(numbers) > limit)

    def test_aggregate_groups_values_as_they_are_stored(self, docs):
        values = [True, 1, 1.0, "1", None, [1], {"$t": "datetime"}, b"1", 2**63 - 1]
        for n, value in enumerate(values):
            docs.put("module", "records", f"d{n}", {"x": {"y": value}}, None)
        docs.put("module", "records", "absent", {"x": [0]}, None)
        (groups,) = docs.aggregate(
            "module", "records", (), (Grouping(by=(Key(("x", "y")),)),), None, None
        ).groupings
        # 1 and 1.0 are one number, True is not it; what is not a scalar is None.
        kinds = {
            (type(group.keys[0]) is bool, group.keys[0]): group.count
            for group in groups
        }
        assert kinds == {
            (True, True): 1,
            (False, 1): 2,
            (False, "1"): 1,
            (False, 2**63 - 1): 1,
            (False, None): 5,
        }
        # An index into a list is not a field.
        zeroth, _ = self._aggregate(docs, Grouping(by=(Key(("x", "0")),)))
        assert set(zeroth) == {(None,)}

    @pytest.mark.parametrize(
        "key", ["a.b", "$t", "$", 'quo"te', "back\\slash", "it's", "café", "a%s?"]
    )
    def test_aggregate_takes_field_names_literally(self, docs, key):
        docs.put("module", "records", "d", {key: {key: "deep"}, "a": {"b": "no"}}, None)
        found, _ = self._aggregate(docs, Grouping(by=(Key((key, key)),)))
        assert set(found) == {("deep",)}

    def test_aggregate_answers_the_figures_of_the_python_fold(self, docs):
        """The SQL of each store against ``fold``, the reference, over every kind
        of value: groups, newest dates, ranks, steps before and after ``since``."""
        base = datetime(2026, 1, 1, tzinfo=UTC)
        numbers = [
            *(0, 1, 1.0, -3, 2.5, 0.1, 0.30000000000000004, 1e-7, 5e-324, 1e300),
            *(2**53, 2.0**53, 2**53 + 1, 2**63 - 1, -(2**63), 1e19, -1e19),
            *(1.0000000000000001e18, 10**18 + 100, 10**18 + 128),
        ]
        others = [
            *(True, False, None, "", "1", "true", "null", "é", 'a"b', b"1", b""),
            *([], [1], {}, {"$t": "datetime", "$v": "2026"}, {"ms": 1}),
        ]
        dates = [
            base,
            base.astimezone(timezone(timedelta(hours=-5))),
            base - timedelta(microseconds=1),
            base + timedelta(seconds=7, microseconds=999_999),
            base + timedelta(seconds=14),
            datetime(2, 1, 1, tzinfo=UTC),
            datetime(9999, 12, 31, 23, 59, 59, 999_999, tzinfo=UTC),
        ]
        values = [*numbers, *others, *dates]
        total = 3 * len(values)
        for n in range(total):
            data = {
                "n": n,
                "x": {"y": values[n % len(values)]},
                "ms": values[(n * 7) % len(values)],
                "at": dates[n % len(dates)] if n % 5 else values[n % len(values)],
                "who": "abc"[n % 3],
            }
            if n % 11 == 0:
                del data["x"]
            docs.put("module", "records", f"d{n:04}", data, None)

        x, ms, at, who = ("x", "y"), ("ms",), ("at",), ("who",)
        step = Key(at, since=base, step_seconds=7)
        groupings = (
            Grouping(),
            Grouping(latest=at, quantile_of=ms, quantile=1),
            Grouping(by=(Key(x),), latest=at, quantile_of=ms, quantile=0.5),
            Grouping(by=(Key(who),), quantile_of=ms, quantile=0.95),
            Grouping(by=(Key(who),), quantile_of=ms, quantile=1e-9),
            Grouping(by=(step, Key(who)), quantile_of=x, quantile=0.3),
            Grouping(by=(Key(at, datetime(1, 1, 1, tzinfo=UTC), 10**10),)),
            Grouping(by=(Key(at),), latest=x),
            Grouping(by=(Key(ms), Key(x))),
        )
        read = docs.find("module", "records", (), ("n", "asc"), 1_000, None).items
        assert len(read) == total

        def at_path(value, path):
            for name in path:
                value = value.get(name) if isinstance(value, dict) else None
            return value

        rows = [
            [at_path(doc.data, path) for path in paths_of(groupings)] for doc in read
        ]

        def by_group(figures):
            return [
                {
                    tuple((type(key) is bool, key) for key in group.keys): group
                    for group in groups
                }
                for groups in figures.groupings
            ]

        for limit in (None, 1, total - 1, total):
            found = docs.aggregate(
                "module", "records", (), groupings, ("n", "asc"), limit
            )
            expected = fold(rows, groupings, limit)
            assert found.truncated == expected.truncated
            for grouping, ours, theirs in zip(
                groupings, by_group(found), by_group(expected), strict=True
            ):
                assert ours == theirs, (grouping, limit)

    def test_aggregate_reads_a_partition_as_find_does(self, docs):
        """A partition, a compound index and portable numbers (a whole float
        past 2**53 stays a float), with and without the index and a limit."""
        fields = (
            FieldSpec(name="project", type="string"),
            FieldSpec(name="stage", type="string"),
            FieldSpec(name="rank", type="int"),
            FieldSpec(name="ms", type="float"),
        )
        index = IndexSpec(equal=("project", "stage"), sort="rank")
        for name, indexes in (("plain", ()), ("indexed", (index,))):
            docs.ensure_collection(
                "module",
                CollectionSpec(
                    name=name, partition_key="project", fields=fields, indexes=indexes
                ),
            )
            for n in range(24):
                data = {
                    "project": "ab"[n % 2],
                    "stage": ("todo", "done")[n % 3 == 0],
                    "rank": n,
                    "ms": (1e18, 2.0**53, 1, 0.5)[n % 4],
                }
                docs.put("module", name, f"d{n:02}", data, None)
        ms = ("ms",)
        groupings = (Grouping(by=(Key(ms),)), Grouping(quantile_of=ms, quantile=1))
        where = [("project", "eq", "a"), ("stage", "eq", "todo")]
        for name in ("plain", "indexed"):
            read = docs.find("module", name, where, ("rank", "asc"), 100, None).items
            assert len(read) == 8
            rows = [[doc.data["ms"]] for doc in read]
            for limit in (None, 3, 8):
                found = docs.aggregate(
                    "module", name, where, groupings, ("rank", "asc"), limit
                )
                expected = fold(rows, groupings, limit)
                assert found.truncated == expected.truncated
                for ours, theirs in zip(
                    found.groupings, expected.groupings, strict=True
                ):
                    assert set(ours) == set(theirs)
                    assert {type(group.keys[0]) for group in ours if group.keys} <= {
                        float,
                        int,
                    }
                (largest,) = found.groupings[1]
                assert type(largest.quantile) is float
            with pytest.raises(ValueError):
                docs.aggregate(
                    "module", name, [("rank", "eq", 2**53)], groupings, None, None
                )

    @pytest.mark.parametrize("operator", ["in", "nin"])
    def test_aggregate_filters_on_more_values_than_a_page_does(self, docs, operator):
        base = datetime(2026, 1, 1, tzinfo=UTC)
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="records",
                fields=(FieldSpec(name="at", type="datetime", indexed=True),),
            ),
        )
        kinds = ["who-1", 7, 7.0, True, 1, None, base, b"1", [1], {"a": 1}, "other"]
        for n, value in enumerate(kinds):
            data = {"at": base + timedelta(hours=n), "n": n, "x": value}
            docs.put("module", "records", f"d{n}", data, None)
        docs.put("module", "records", "absent", {"at": base, "n": 99}, None)
        absent = [f"absent-{n}" for n in range(MAX_AGGREGATE_IN_VALUES - 7)]
        many = [*absent, "who-1", 7, True, None, base, [1], {"a": 1}]
        matched = {0, 1, 2, 3, 5, 6, 8, 9}
        if operator == "nin":
            matched = set(range(len(kinds))) - matched
        for where in ([], [("at", "gte", base)]):
            found, _ = self._aggregate(
                docs, Grouping(by=(Key(("n",)),)), where=[*where, ("x", operator, many)]
            )
            assert set(found) == {(n,) for n in matched}
        with pytest.raises(ValueError):
            self._aggregate(docs, Grouping(), where=[("x", operator, [*many, "more"])])

    def test_aggregate_refuses_what_find_refuses(self, docs):
        with pytest.raises(CollectionNotFound):
            docs.aggregate("module", "unknown", (), (Grouping(),), None, None)
        for groupings, limit in (((), None), ((Grouping(),), 0)):
            with pytest.raises(ValueError):
                docs.aggregate("module", "records", (), groupings, None, limit)
