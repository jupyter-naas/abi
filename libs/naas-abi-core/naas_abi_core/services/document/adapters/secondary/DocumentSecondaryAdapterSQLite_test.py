import base64
import json
import sqlite3
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from threading import Event, Thread
from unittest.mock import Mock, patch

import pytest
from naas_abi_core.services.document.adapters.secondary.document_codec import (
    sqlite_field,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentPort import (
    CollectionSpec,
    DocumentStorageError,
    DocumentWrite,
    FieldSpec,
    UniqueViolation,
)
from naas_abi_core.services.document.tests.document__secondary_adapter__generic_test import (
    DocumentSecondaryAdapterContract,
)
from naas_abi_core.utils.aggregation import Grouping, Key


class TestDocumentSecondaryAdapterSQLite(DocumentSecondaryAdapterContract):
    @pytest.mark.parametrize("duplicates", [False, True])
    def test_numeric_index_upgrade_rebuilds_legacy_equality_keys(
        self, docs, duplicates
    ):
        spec = CollectionSpec(
            name="records", fields=(FieldSpec(name="x", type="float", unique=True),)
        )
        docs.ensure_collection("module", spec)
        name, statement = docs.index_statements("module", spec)[0]
        with docs.transaction(write=True) as connection:
            connection.execute(f"DROP INDEX {name}")
            connection.execute(
                statement.replace("document_json_key_v2", "document_json_key")
            )
        docs.put("module", "records", "float", {"x": 1.0000000000000001e18}, None)
        if duplicates:
            docs.put("module", "records", "decimal", {"x": 1000000000000000100}, None)
            with pytest.raises(UniqueViolation):
                docs.ensure_collection("module", spec)
            # Rollback retains usable old index semantics, including deletion.
            docs.delete("module", "records", "decimal", None)
        docs.ensure_collection("module", spec)
        with pytest.raises(UniqueViolation):
            docs.put("module", "records", "decimal", {"x": 1000000000000000100}, None)
        docs.put("module", "records", "binary", {"x": 1000000000000000128}, None)
        assert docs.count("module", "records", [("x", "eq", 1000000000000000100)]) == 1

    def test_busy_timeout_uses_portable_storage_error_without_replaying(
        self, docs, tmp_path
    ):
        contender = DocumentSecondaryAdapterSQLite(
            str(tmp_path / "documents.sqlite"), timeout=0.05
        )
        try:
            with docs.transaction(write=True):
                with pytest.raises(DocumentStorageError) as failed:
                    contender.put("module", "records", "id", {}, None)
                assert isinstance(failed.value.__cause__, sqlite3.OperationalError)
            assert docs.count("module", "records", ()) == 0
            contender.put("module", "records", "id", {}, None)
            assert docs.count("module", "records", ()) == 1
        finally:
            contender.close()

    @pytest.mark.parametrize("duplicates", [False, True])
    def test_existing_index_is_repaired_atomically_even_when_spec_is_unchanged(
        self, docs, duplicates
    ):
        spec = CollectionSpec(
            name="records",
            fields=(FieldSpec(name='quoted"field', type="string", unique=True),),
        )
        docs.ensure_collection("module", spec)
        name, _ = docs.index_statements("module", spec)[0]
        with docs.transaction(write=True) as connection:
            connection.execute(f"DROP INDEX {name}")
            # Model an older accessor that always returned NULL for this key.
            connection.execute(
                f"CREATE UNIQUE INDEX {name} ON abi_documents (NULL) WHERE namespace = 'module' AND collection = 'records'"
            )  # nosec B608
        docs.put("module", "records", "one", {'quoted"field': "value"}, None)
        if duplicates:
            docs.put("module", "records", "two", {'quoted"field': "value"}, None)
            with pytest.raises(UniqueViolation):
                docs.ensure_collection("module", spec)
            with docs.transaction() as connection:
                sql = connection.execute(
                    "SELECT sql FROM sqlite_master WHERE name = ?", (name,)
                ).fetchone()[0]
                assert "(NULL)" in sql
            docs.delete("module", "records", "two", None)
        docs.ensure_collection("module", spec)
        with pytest.raises(UniqueViolation):
            docs.put("module", "records", "duplicate", {'quoted"field': "value"}, None)

    def test_whitespace_only_ddl_differences_do_not_trigger_index_churn(self, docs):
        spec = CollectionSpec(
            name="records", fields=(FieldSpec(name="x", type="string", indexed=True),)
        )
        docs.ensure_collection("module", spec)
        name, statement = docs.index_statements("module", spec)[0]
        # A version-dependent reprint that only differs in whitespace must not
        # be treated as an outdated index and force a rebuild.
        reformatted = statement.replace(" ON ", "  ON  ")
        assert reformatted != statement
        with docs.transaction(write=True) as connection:
            docs.ensure_index(connection, name, reformatted)
        with docs.transaction() as connection:
            stored = connection.execute(
                "SELECT sql FROM sqlite_master WHERE name = ?", (name,)
            ).fetchone()[0]
        assert stored == statement.replace(" IF NOT EXISTS", "")

    def test_file_readers_and_writers_use_independent_connections(self, docs):
        reading, release = Event(), Event()

        def hold_snapshot():
            with docs.transaction() as connection:
                assert (
                    connection.execute("SELECT COUNT(*) FROM abi_documents").fetchone()[
                        0
                    ]
                    == 0
                )
                reading.set()
                assert release.wait(5)
                assert (
                    connection.execute("SELECT COUNT(*) FROM abi_documents").fetchone()[
                        0
                    ]
                    == 0
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            reader = executor.submit(hold_snapshot)
            try:
                assert reading.wait(2)
                assert (
                    executor.submit(docs.count, "module", "records", ()).result(
                        timeout=2
                    )
                    == 0
                )
                assert (
                    executor.submit(docs.put, "module", "records", "id", {}, None)
                    .result(timeout=2)
                    .version
                    == 1
                )
            finally:
                release.set()
            reader.result(timeout=2)
        assert docs.count("module", "records", ()) == 1

    @pytest.mark.parametrize(
        "where",
        [
            [("x", "eq", "value")],
            [("x", "in", ["value", "other"])],
            [("x", "eq", None)],
        ],
    )
    def test_declared_indexes_accelerate_equality_and_in_queries(self, docs, where):
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="records",
                fields=(FieldSpec(name="x", type="string", indexed=True),),
            ),
        )
        for i in range(100):
            docs.put("module", "records", str(i), {"x": str(i) if i else None}, None)
        params = ["module", "records"]
        predicate = docs.predicates(where, params)
        with docs.transaction() as connection:
            connection.execute("ANALYZE")
            plan = connection.execute(
                "EXPLAIN QUERY PLAN SELECT id FROM abi_documents WHERE namespace = ? AND collection = ? AND ("  # nosec B608
                + predicate
                + ")",
                params,
            ).fetchall()  # nosec B608
        assert any("abi_doc_" in row[-1] and "<expr>=" in row[-1] for row in plan), plan

    @pytest.mark.parametrize("direction", ["asc", "desc"])
    def test_a_page_of_a_datetime_range_reads_only_its_own_rows(self, docs, direction):
        """A page starts its index scan at the cursor and stops when it is full, whatever
        the size of the range or of the collection (#2312)."""
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="events",
                fields=(
                    FieldSpec(name="at", type="datetime", indexed=True),
                    FieldSpec(name="kind", type="string", indexed=True),
                ),
            ),
        )
        base = datetime(2026, 12, 8, tzinfo=UTC)
        docs.put_batch(
            "module",
            [
                # Two documents per instant: a page can end between them.
                DocumentWrite(
                    "events",
                    f"e{n:03d}",
                    {"at": base + timedelta(minutes=n // 2), "kind": "request"},
                )
                for n in range(400)
            ],
        )
        where = [
            ("kind", "eq", "request"),
            ("at", "gte", base + timedelta(minutes=10)),
            ("at", "lte", base + timedelta(minutes=189)),
        ]
        expected = [f"e{n:03d}" for n in range(20, 380)]
        if direction == "desc":
            expected.reverse()

        parsed = 0

        def counting(raw, key):
            nonlocal parsed
            parsed += key == "kind"  # not in the index: once per row looked at
            return sqlite_field(raw, key)

        with docs.transaction() as connection:
            connection.create_function(
                "document_field", 2, counting, deterministic=True
            )

        found, cursor, costs = [], None, []
        while True:
            parsed = 0
            page = docs.find("module", "events", where, ("at", direction), 25, cursor)
            costs.append(parsed)
            found += [document.id for document in page.items]
            cursor = page.cursor
            if cursor is None:
                break
        assert found == expected
        assert 0 < max(costs) < 100, costs

    def test_a_tampered_cursor_does_not_leave_the_range(self, docs):
        docs.ensure_collection(
            "module",
            CollectionSpec(
                name="events",
                fields=(FieldSpec(name="at", type="datetime", indexed=True),),
            ),
        )
        base = datetime(2026, 12, 8, tzinfo=UTC)
        for n in range(6):
            docs.put(
                "module", "events", f"e{n}", {"at": base + timedelta(minutes=n)}, None
            )
        where = [("at", "gte", base + timedelta(minutes=2))]
        cursor = docs.find("module", "events", where, ("at", "asc"), 1, None).cursor
        token = json.loads(base64.urlsafe_b64decode(cursor))
        token["key"][2] = "2000-01-01T00:00:00.000000+00:00"
        forged = base64.urlsafe_b64encode(json.dumps(token).encode()).decode()
        page = docs.find("module", "events", where, ("at", "asc"), 10, forged)
        assert [document.id for document in page.items] == ["e2", "e3", "e4", "e5"]

    @pytest.fixture
    def peer(self, tmp_path, adapter):
        peer = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
        yield peer
        peer.close()

    @pytest.fixture
    def adapter(self, tmp_path):
        adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
        yield adapter
        adapter.close()


def test_udf_registration_failure_closes_connection(tmp_path):
    connection = Mock()
    connection.create_function.side_effect = RuntimeError("registration failed")
    with (
        patch("sqlite3.connect", return_value=connection),
        pytest.raises(RuntimeError, match="registration failed"),
    ):
        DocumentSecondaryAdapterSQLite(str(tmp_path / "failure.sqlite"))
    connection.close.assert_called_once()


def test_close_during_connect_prevents_the_new_connection_from_being_used(tmp_path):
    # No pool: the next transaction has to open a connection.
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "race.sqlite"), pool_size=0)
    started = Event()
    proceed = Event()
    real_connect = adapter._connect

    def delayed_connect():
        started.set()
        assert proceed.wait(timeout=5)
        return real_connect()

    adapter._connect = delayed_connect
    outcome: dict[str, BaseException | None] = {}

    def opener():
        try:
            with adapter._connection():
                outcome["error"] = None
        except DocumentStorageError as exc:
            outcome["error"] = exc

    thread = Thread(target=opener)
    thread.start()
    assert started.wait(timeout=5)
    adapter.close()
    proceed.set()
    thread.join(timeout=5)

    assert isinstance(outcome["error"], DocumentStorageError)


def test_memory_adapter_persists_until_closed():
    adapter = DocumentSecondaryAdapterSQLite(":memory:")
    adapter.ensure_collection("module", CollectionSpec(name="records"))
    adapter.put("module", "records", "id", {}, None)
    assert adapter.get("module", "records", "id").version == 1
    adapter.close()
    adapter.close()
    with pytest.raises(RuntimeError, match="closed"):
        adapter.collections("module")


class TestConnectionPool:
    @pytest.fixture
    def adapter(self, tmp_path):
        adapter = DocumentSecondaryAdapterSQLite(
            str(tmp_path / "pool.sqlite"), pool_size=2
        )
        yield adapter
        adapter.close()

    def test_sequential_transactions_reuse_one_connection(self, adapter):
        with adapter.transaction() as first:
            pass
        with adapter.transaction(write=True) as second:
            pass
        assert first is second
        with patch.object(adapter, "_connect", side_effect=AssertionError("opened")):
            adapter.ensure_collection("module", CollectionSpec(name="records"))
            adapter.put("module", "records", "id", {}, None)
            assert adapter.count("module", "records", ()) == 1

    def test_nested_transactions_get_their_own_connections(self, adapter):
        with adapter.transaction() as outer, adapter.transaction() as inner:
            assert outer is not inner
        assert len(adapter._idle) == 2

    def test_idle_connections_are_capped(self, adapter):
        with (
            adapter.transaction() as a,
            adapter.transaction() as b,
            adapter.transaction() as c,
        ):
            pass
        # Released innermost first: c and b fill the pool, a is closed.
        assert adapter._idle == [c, b]
        with pytest.raises(sqlite3.ProgrammingError):
            a.execute("SELECT 1")

    def test_a_connection_left_in_a_transaction_is_not_reused(self, adapter):
        with adapter._connection() as connection:
            connection.execute("BEGIN")
        assert connection not in adapter._idle
        with pytest.raises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")

    def test_failed_transaction_rolls_back_and_keeps_the_connection(self, adapter):
        with pytest.raises(RuntimeError), adapter.transaction(write=True) as connection:
            raise RuntimeError("boom")
        assert connection in adapter._idle
        assert not connection.in_transaction

    def test_close_closes_idle_and_returning_connections(self, adapter):
        with adapter.transaction():
            pass
        idle = list(adapter._idle)
        with adapter.transaction() as borrowed:
            adapter.close()
            borrowed.execute("SELECT 1")
        for connection in [*idle, borrowed]:
            with pytest.raises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
        assert adapter._idle == []

    def test_pooled_connections_see_schema_changes_from_other_adapters(
        self, adapter, tmp_path
    ):
        adapter.collections("module")
        other = DocumentSecondaryAdapterSQLite(str(tmp_path / "pool.sqlite"))
        try:
            other.ensure_collection(
                "module",
                CollectionSpec(
                    name="records",
                    fields=(FieldSpec(name="x", type="string", unique=True),),
                ),
            )
        finally:
            other.close()
        adapter.put("module", "records", "one", {"x": "value"}, None)
        with pytest.raises(UniqueViolation):
            adapter.put("module", "records", "two", {"x": "value"}, None)

    def test_concurrent_threads_share_the_pool(self, adapter):
        adapter.ensure_collection("module", CollectionSpec(name="records"))
        with ThreadPoolExecutor(max_workers=6) as executor:
            list(
                executor.map(
                    lambda i: adapter.put("module", "records", str(i), {"i": i}, None),
                    range(60),
                )
            )
        assert adapter.count("module", "records", ()) == 60
        assert len(adapter._idle) <= 2


def test_negative_pool_size_is_refused(tmp_path):
    with pytest.raises(ValueError, match="pool_size"):
        DocumentSecondaryAdapterSQLite(str(tmp_path / "x.sqlite"), pool_size=-1)


def test_an_aggregate_over_a_range_of_dates_calls_no_python_per_row(tmp_path):
    """Each call SQLite makes to Python waits for the interpreter: next to one busy
    thread, a read of 1 s took over a minute (#2312)."""
    module = "naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite"
    calls: list[str] = []

    def counted(name, function):
        def call(*args):
            calls.append(name)
            return function(*args)

        return call

    names = (
        "compare_numeric_text",
        "encoded_bytes_sort_key",
        "sqlite_field",
        "sqlite_json_key",
        "sqlite_numeric_text",
    )
    with ExitStack() as stack:
        for name in names:
            original = getattr(sys.modules[module], name)
            stack.enter_context(patch(f"{module}.{name}", counted(name, original)))
        store = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    try:
        fields = (FieldSpec(name="at", type="datetime", indexed=True),)
        store.ensure_collection("module", CollectionSpec(name="events", fields=fields))
        base, total = datetime(2026, 1, 1, tzinfo=UTC), 1_000
        store.put_batch(
            "module",
            [
                DocumentWrite(
                    "events",
                    f"e{n}",
                    {"at": base + timedelta(seconds=n), "kind": "a", "in": {"n": n}},
                )
                for n in range(total)
            ],
        )
        where = [
            ("kind", "eq", "a"),
            ("at", "gte", base),
            ("at", "lte", base + timedelta(seconds=total)),
        ]
        groupings = (Grouping(by=(Key(("kind",)),), quantile_of=("in", "n")),)
        for limit in (None, total - 1):
            calls.clear()
            figures = store.aggregate(
                "module", "events", where, groupings, ("at", "asc"), limit
            )
            assert figures.groupings[0][0].count == (limit or total)
            assert len(calls) < 50, Counter(calls)
    finally:
        store.close()


@pytest.mark.parametrize("field", ["n", "é"])  # projected, or read from the document
def test_an_aggregate_its_limit_cuts_closes_its_rows_in_the_transaction(
    tmp_path, field
):
    """Closed later, a PostgreSQL cursor would be closed on a pooled connection
    another caller may hold by then."""
    store = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    steps: list[str] = []
    transaction, json_rows = store.transaction, store.json_rows

    @contextmanager
    def watched_transaction(**options):
        with transaction(**options) as connection:
            yield connection
        steps.append("transaction ended")

    def watched_rows(*args):
        try:
            yield from json_rows(*args)
        finally:
            steps.append("rows closed")

    try:
        store.ensure_collection("module", CollectionSpec(name="records"))
        for n in range(4):
            store.put("module", "records", f"d{n}", {field: n}, None)
        with (
            patch.object(store, "transaction", watched_transaction),
            patch.object(store, "json_rows", watched_rows),
        ):
            figures = store.aggregate(
                "module", "records", (), (Grouping(quantile_of=(field,)),), None, 2
            )
        assert figures.truncated
        assert steps == ["rows closed", "transaction ended"]
    finally:
        store.close()
