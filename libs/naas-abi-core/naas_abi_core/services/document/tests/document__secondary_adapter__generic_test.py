from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone

import pytest
from naas_abi_core.services.document.DocumentPort import (
    MAX_AGGREGATE_IN_VALUES,
    MAX_BATCH_WRITES,
    CollectionNotFound,
    CollectionSpec,
    DocumentNotFound,
    DocumentWrite,
    FieldSpec,
    IDocumentAdapter,
    UniqueViolation,
    VersionConflict,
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


class DocumentSecondaryAdapterContract(ABC):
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
