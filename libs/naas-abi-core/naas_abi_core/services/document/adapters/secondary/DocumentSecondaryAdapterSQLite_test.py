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
    CARDS,
    DocumentSecondaryAdapterContract,
    SQLPartitionIdentity,
    board_reads,
)
from naas_abi_core.utils.aggregation import Grouping, Key


class TestDocumentSecondaryAdapterSQLite(
    SQLPartitionIdentity, DocumentSecondaryAdapterContract
):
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
        # ensure_collection also queues statistics work, which a background
        # thread does on a connection of its own, at the same time: not a
        # sequential transaction, so it is off here.
        with (
            patch.object(adapter, "analyze"),
            patch.object(adapter, "_connect", side_effect=AssertionError("opened")),
        ):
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


BOARD = CollectionSpec(
    name="tasks", fields=(FieldSpec(name="stage", type="string", indexed=True),)
)


def _load_board(adapter: DocumentSecondaryAdapterSQLite) -> None:
    """A board among other data: 20,000 tasks in 20 stages, and as many
    documents in another collection, written in one transaction."""
    now = "2026-01-01T00:00:00+00:00"
    with adapter.transaction(write=True) as connection:
        connection.executemany(
            "INSERT INTO abi_documents (namespace, collection, id, data, created_at, updated_at, version) VALUES (?, ?, ?, ?, ?, ?, 1)",
            [
                (
                    "module",
                    "tasks" if index < 20000 else "notes",
                    f"t{index}",
                    json.dumps({"stage": f"s{index % 20}", "body": "x" * 200}),
                    now,
                    now,
                )
                for index in range(40000)
            ],
        )


def _plans(adapter: DocumentSecondaryAdapterSQLite) -> list[str]:
    """The plans of a find page and of a count on ``stage = 's3'``."""
    params: list = ["module", "tasks"]
    condition = adapter.predicates([("stage", "eq", "s3")], params, BOARD)
    where = f"namespace = ? AND collection = ? AND ({condition})"
    with adapter.transaction() as connection:
        return [
            " ".join(
                row[3]
                for row in connection.execute(
                    f"EXPLAIN QUERY PLAN {query}", params
                ).fetchall()
            )
            for query in (
                f"SELECT id, data FROM abi_documents WHERE {where} ORDER BY id COLLATE BINARY LIMIT 101",
                f"SELECT COUNT(*) FROM abi_documents WHERE {where}",
            )
        ]


def _equality_index(adapter: DocumentSecondaryAdapterSQLite) -> str:
    return next(
        name
        for name, _ in adapter.index_statements("module", BOARD)
        if name.endswith("_eq")
    )


def test_an_eq_find_uses_the_field_equality_index_after_ensure_collection(tmp_path):
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    try:
        adapter.ensure_collection("module", CollectionSpec(name="tasks"))
        _load_board(adapter)
        # A restart: the module declares its index on existing data.
        restarted = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
        try:
            restarted.ensure_collection("module", BOARD)
            assert restarted.wait_for_analyze(30)
            assert all(
                f"USING INDEX {_equality_index(restarted)}" in plan
                for plan in _plans(restarted)
            ), _plans(restarted)
            assert (
                len(
                    restarted.find(
                        "module", "tasks", [("stage", "eq", "s3")], None, 1000, None
                    ).items
                )
                == 1000
            )
        finally:
            restarted.close()
    finally:
        adapter.close()


def test_a_collection_that_grows_fast_gets_new_statistics_at_once(tmp_path):
    """Statistics of a near-empty table make the planner read the whole collection:
    a few large batches, far from 1,000 writes and 10 minutes, refresh them."""
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    try:
        adapter.ensure_collection("module", BOARD)
        assert adapter.wait_for_analyze(30)
        for batch in range(3):
            adapter.put_batch(
                "module",
                [
                    DocumentWrite("tasks", f"t{batch}-{n}", {"stage": f"s{n % 20}"})
                    for n in range(500)
                ],
            )
        assert adapter.wait_for_analyze(30)
        with adapter.transaction() as connection:
            stat = connection.execute(
                "SELECT stat FROM sqlite_stat1 WHERE idx = ?",
                (_equality_index(adapter),),
            ).fetchone()
        assert stat is not None and int(stat[0].split()[0]) >= 1000
    finally:
        adapter.close()


def test_writes_refresh_the_statistics_in_the_background(tmp_path, monkeypatch):
    from naas_abi_core.services.document.adapters.secondary import (
        DocumentSecondaryAdapterSQLite as module,
    )

    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    try:
        # Declared on an empty collection: its statistics say "no rows".
        adapter.ensure_collection("module", BOARD)
        monkeypatch.setattr(module, "ANALYZE_MIN_SECONDS", 0.0)
        monkeypatch.setattr(module, "ANALYZE_EVERY_WRITES", 1)
        assert adapter.wait_for_analyze(30)
        _load_board(adapter)
        assert adapter.wait_for_analyze(30)
        with adapter.transaction() as connection:
            stat = connection.execute(
                "SELECT stat FROM sqlite_stat1 WHERE idx = ?",
                (_equality_index(adapter),),
            ).fetchone()
        assert stat is not None and stat[0] == "20000 1000"
        assert all(
            f"USING INDEX {_equality_index(adapter)}" in plan
            for plan in _plans(adapter)
        ), _plans(adapter)
    finally:
        adapter.close()


# The boot DDL of the adapter before partitions, outbox and statistics.
LEGACY_DDL = (
    "CREATE TABLE abi_document_collections (namespace TEXT NOT NULL, name TEXT NOT NULL, spec TEXT NOT NULL, PRIMARY KEY (namespace, name))",
    "CREATE TABLE abi_documents (namespace TEXT NOT NULL, collection TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY (namespace, collection, id))",
)
PEOPLE = CollectionSpec(
    name="people",
    fields=(
        FieldSpec(name="email", type="string", unique=True),
        FieldSpec(name="age", type="int", indexed=True),
    ),
    unique_together=(("first", "last"),),
)


def test_a_store_made_before_partitions_boots_with_its_indexes_and_documents(
    tmp_path,
):
    from naas_abi_core.services.document.adapters.secondary.document_codec import (
        dumps,
        encode,
    )

    path = str(tmp_path / "documents.sqlite")
    legacy = DocumentSecondaryAdapterSQLite.__new__(DocumentSecondaryAdapterSQLite)
    legacy._path, legacy._timeout = path, 5.0
    connection = legacy._connect()
    for statement in LEGACY_DDL:
        connection.execute(statement)
    connection.execute(
        "INSERT INTO abi_document_collections VALUES ('module', 'people', ?)",
        (PEOPLE.model_dump_json(exclude={"partition_key"}),),
    )
    # The index SQL of a collection without a partition key is unchanged.
    compiler = DocumentSecondaryAdapterSQLite.__new__(DocumentSecondaryAdapterSQLite)
    compiler.pg, compiler.p = False, "?"
    compiler.documents_table = "abi_documents"
    for _, statement in compiler.index_statements("module", PEOPLE):
        connection.execute(statement)
    connection.execute(
        "INSERT INTO abi_documents VALUES ('module', 'people', 'p1', ?, '2026-01-01T00:00:00+00:00', '2026-01-02T00:00:00+00:00', 3)",
        (dumps(encode({"email": "a@example.com", "age": 7})),),
    )
    connection.commit()

    def state():
        with sqlite3.connect(path) as reader:
            return (
                reader.execute(
                    "SELECT name, sql, rootpage FROM sqlite_master WHERE name GLOB 'abi_doc_*' ORDER BY name"
                ).fetchall(),
                reader.execute("SELECT * FROM abi_document_collections").fetchall(),
                reader.execute(
                    "SELECT namespace, collection, id, data, created_at, updated_at, version FROM abi_documents"
                ).fetchall(),
            )

    before = state()
    connection.close()
    adapter = DocumentSecondaryAdapterSQLite(path)
    try:
        adapter.ensure_collection("module", PEOPLE)
        after = state()
        assert after[0] == before[0]  # indexes: same SQL, not rebuilt
        assert after[1] == before[1]  # catalog
        assert after[2] == before[2]  # documents
        assert len(before[0]) == 4
        document = adapter.get("module", "people", "p1")
        assert (document.data, document.version) == (
            {"email": "a@example.com", "age": 7},
            3,
        )
        with pytest.raises(UniqueViolation):
            adapter.put("module", "people", "p2", {"email": "a@example.com"}, None)
        with adapter.transaction() as reader:
            assert reader.execute("SELECT partition FROM abi_documents").fetchall() == [
                ("",)
            ]
    finally:
        adapter.close()


def test_statistics_never_hold_boot_or_writers_for_the_whole_table(
    tmp_path, monkeypatch
):
    """ensure_collection only queues the work. A background thread runs one
    ANALYZE per index, with a pause between two: a writer of another
    connection, with a busy timeout far below the whole analysis, writes
    while it runs."""
    import time

    from naas_abi_core.services.document.adapters.secondary import (
        DocumentSecondaryAdapterSQLite as module,
    )

    path = str(tmp_path / "documents.sqlite")
    loader = DocumentSecondaryAdapterSQLite(path)
    loader.ensure_collection("module", BOARD)
    loader.ensure_collection("module", CollectionSpec(name="notes"))
    _load_board(loader)
    assert loader.wait_for_analyze(30)
    loader.close()
    monkeypatch.setattr(module, "ANALYZE_STEP_PAUSE", 0.5)
    adapter = DocumentSecondaryAdapterSQLite(path)
    writer = DocumentSecondaryAdapterSQLite(path, timeout=0.2)
    try:
        started = time.monotonic()
        adapter.ensure_collection("module", BOARD)  # a boot: refreshes every index
        assert time.monotonic() - started < 0.5
        assert not adapter.wait_for_analyze(0)  # still at work
        for index in range(3):
            writer.put("module", "notes", f"n{index}", {"n": index}, None)
            time.sleep(0.3)
        assert adapter.wait_for_analyze(30)
        with adapter.transaction() as connection:
            analyzed = {
                row[0]
                for row in connection.execute("SELECT idx FROM sqlite_stat1").fetchall()
            }
            indexes = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'abi_documents'"
                ).fetchall()
            }
        assert indexes <= analyzed
    finally:
        writer.close()
        adapter.close()


def test_a_later_ensure_collection_analyzes_new_indexes_and_the_table_wide_ones(
    tmp_path,
):
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    try:
        adapter.ensure_collection("module", CollectionSpec(name="tasks"))
        _load_board(adapter)
        assert adapter.wait_for_analyze(30)
        queued: list = []
        analyze = adapter.analyze
        adapter.analyze = lambda indexes=None, *, refresh=True: (  # type: ignore[method-assign]
            queued.append((indexes, refresh)),
            analyze(indexes, refresh=refresh),
        )
        adapter.ensure_collection("module", BOARD)
        assert queued == [
            ([name for name, _ in adapter.index_statements("module", BOARD)], False),
            (["sqlite_autoindex_abi_documents_1", "abi_documents_partition"], True),
        ]
        assert adapter.wait_for_analyze(30)
        assert all(
            f"USING INDEX {_equality_index(adapter)}" in plan
            for plan in _plans(adapter)
        ), _plans(adapter)
    finally:
        adapter.close()


def _load_cards(adapter: DocumentSecondaryAdapterSQLite, partitioned: bool) -> None:
    """20,000 cards: 20 projects of 1,000, two stages, so a column holds 500."""
    import json

    now = "2026-01-01T00:00:00+00:00"
    with adapter.transaction(write=True) as connection:
        connection.executemany(
            "INSERT INTO abi_documents (namespace, collection, id, data, created_at, updated_at, version, partition) VALUES ('module', 'cards', ?, ?, ?, ?, 1, ?)",
            [
                (
                    f"c{index:05}",
                    json.dumps(
                        {
                            "project": f"p{index // 1000}",
                            "stage": f"s{index % 2}",
                            "rank": f"r{index * 7919 % 20000:05}",
                            "body": "x" * 200,
                        }
                    ),
                    now,
                    now,
                    f"p{index // 1000}" if partitioned else "",
                )
                for index in range(20000)
            ],
        )


@pytest.mark.parametrize("partitioned", [False, True])
def test_a_covered_column_read_and_count_use_the_compound_index(tmp_path, partitioned):
    """The column read of a board, asc and desc, its next page and its count:
    the compound index serves the equality and the order (no temporary
    B-tree), though the project and stage each have an index too."""
    spec = CARDS.model_copy(
        update={"partition_key": "project" if partitioned else None}
    )
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    try:
        adapter.ensure_collection("module", spec)
        _load_cards(adapter, partitioned)
        adapter.analyze()
        assert adapter.wait_for_analyze(60)
        name = adapter.index_statements("module", spec)[-1][0]
        reads = board_reads(adapter, spec)
        with adapter.transaction() as connection:
            for query, params in reads:
                plan = " | ".join(
                    row[3]
                    for row in connection.execute(
                        f"EXPLAIN QUERY PLAN {query}", params
                    ).fetchall()
                )
                assert f"USING INDEX {name} (" in plan, plan
                assert "TEMP B-TREE" not in plan, plan
                if partitioned:
                    assert "(partition=? AND <expr>=?)" in plan, plan
        assert adapter.count("module", "cards", [("project", "eq", "p3")]) == 1000
    finally:
        adapter.close()


def test_a_store_made_before_compound_indexes_boots_and_adds_only_its_new_index(
    tmp_path,
):
    """A store with field, unique and unique-group indexes (their SQL is
    pinned in document_sql_test) boots with the same catalog, documents and
    indexes (same SQL and rootpage). Declaring a compound index then adds
    that index alone."""
    from naas_abi_core.services.document.DocumentPort import IndexSpec

    path = str(tmp_path / "documents.sqlite")
    tasks = CollectionSpec(
        name="tasks",
        partition_key="project",
        fields=(
            FieldSpec(name="project", type="string"),
            FieldSpec(name="stage", type="string", indexed=True),
            FieldSpec(name="rank", type="string"),
        ),
        unique_together=(("stage", "rank"),),
    )

    def state():
        with sqlite3.connect(path) as reader:
            return (
                reader.execute(
                    "SELECT name, sql, rootpage FROM sqlite_master WHERE name GLOB 'abi_doc_*' ORDER BY name"
                ).fetchall(),
                reader.execute(
                    "SELECT * FROM abi_document_collections ORDER BY name"
                ).fetchall(),
                reader.execute(
                    "SELECT namespace, collection, id, data, created_at, updated_at, version, partition FROM abi_documents ORDER BY id"
                ).fetchall(),
            )

    first = DocumentSecondaryAdapterSQLite(path)
    for spec in (PEOPLE, tasks):
        first.ensure_collection("module", spec)
    first.put("module", "people", "p1", {"email": "a@example.com", "age": 7}, None)
    first.put("module", "tasks", "t1", {"project": "a", "stage": "s", "rank": "r"}, 0)
    first.close()
    before = state()
    assert [json.loads(row[2]).get("indexes") for row in before[1]] == [None, None]

    adapter = DocumentSecondaryAdapterSQLite(path)
    try:
        for spec in (PEOPLE, tasks):
            adapter.ensure_collection("module", spec)
        assert state() == before
        column = IndexSpec(equal=("project", "stage"), sort="rank")
        adapter.ensure_collection(
            "module", CollectionSpec(name="tasks", indexes=(column,))
        )
        after = state()
        added = set(after[0]) - set(before[0])
        assert set(before[0]) <= set(after[0])  # same SQL and rootpage
        assert [row[0] for row in added] == [
            adapter.index_name("module", "tasks", column.fields, "sorted")
        ]
        assert after[1][0] == before[1][0]  # people
        assert json.loads(after[1][1][2])["indexes"] == [
            {"equal": ["project", "stage"], "sort": "rank"}
        ]
        assert after[2] == before[2]
    finally:
        adapter.close()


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
