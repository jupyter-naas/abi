import hashlib
import os
from unittest.mock import patch
from uuid import uuid4

import pytest
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterPostgreSQL import (
    DocumentSecondaryAdapterPostgreSQL,
)
from naas_abi_core.services.document.DocumentPort import (
    CollectionSpec,
    DocumentStorageError,
    DocumentTimeoutError,
    FieldSpec,
    UniqueViolation,
)
from naas_abi_core.services.document.tests.document__secondary_adapter__generic_test import (
    CARDS,
    DocumentSecondaryAdapterContract,
    SQLPartitionIdentity,
    board_reads,
)


@pytest.mark.integration
class TestDocumentSecondaryAdapterPostgreSQL(
    SQLPartitionIdentity, DocumentSecondaryAdapterContract
):
    def test_optional_index_upgrade_replaces_unbounded_text_key(self, docs):
        spec = CollectionSpec(
            name="records", fields=(FieldSpec(name="x", type="string", indexed=True),)
        )
        docs.ensure_collection("module", spec)
        name, statement = docs.index_statements("module", spec)[0]
        text = docs.sort_parts("x")[2]
        old_statement = statement.replace(f"left({text}, 256)", text)
        assert old_statement != statement
        with docs.transaction(write=True) as connection:
            docs.ensure_index(connection, name, old_statement)
        docs.put("module", "records", "before", {"x": "short"}, None)
        docs.ensure_collection("module", spec)
        import random
        import string

        value = "".join(random.Random(1258).choices(string.ascii_letters, k=5000))
        docs.put("module", "records", "after", {"x": value}, None)
        assert docs.get("module", "records", "after").data["x"] == value

    @pytest.mark.parametrize("partitioned", [False, True])
    def test_a_covered_column_read_and_count_use_the_compound_index(
        self, adapter, partitioned
    ):
        """The column read of a board, asc and desc, its next page and its
        count: an Index Scan on the compound index, with no Sort node over the
        column (an Incremental Sort on ties of the bounded sort text is
        allowed), though the project and stage each have an index too."""
        import json
        import re

        spec = CARDS.model_copy(
            update={"partition_key": "project" if partitioned else None}
        )
        adapter.ensure_collection("module", spec)
        now = "2026-01-01T00:00:00+00:00"
        with adapter.transaction(write=True) as connection:
            with connection.cursor().copy(
                f"COPY {adapter.documents_table} (namespace, collection, id, data, created_at, updated_at, version, partition) FROM STDIN"
            ) as copy:
                # 4,000 cards: 8 projects of 500, two stages of 250.
                for index in range(4000):
                    project = f"p{index // 500}"
                    copy.write_row(
                        (
                            "module",
                            "cards",
                            f"c{index:05}",
                            json.dumps(
                                {
                                    "project": project,
                                    "stage": f"s{index % 2}",
                                    "rank": f"r{index * 7919 % 4000:05}",
                                    "body": "x" * 200,
                                }
                            ),
                            now,
                            now,
                            1,
                            project if partitioned else "",
                        )
                    )
            connection.execute(f"ANALYZE {adapter.documents_table}")
        name = adapter.index_statements("module", spec)[-1][0]
        reads = board_reads(adapter, spec)
        with adapter.transaction() as connection:
            for query, params in reads:
                plan = "\n".join(
                    row[0]
                    for row in connection.execute(f"EXPLAIN {query}", params).fetchall()
                )
                assert re.search(rf"Index Scan (Backward )?using {name} ", plan), plan
                assert not re.search(r"(^|-> +)Sort ", plan, re.MULTILINE), plan
            definition = connection.execute(
                "SELECT pg_get_indexdef(to_regclass(%s))",
                (adapter.qualified_index_name(name),),
            ).fetchone()[0]
        keys = definition.split(" USING btree (", 1)[1]
        assert keys.startswith("partition, " if partitioned else "sha256(")

    def test_a_read_locks_nothing_and_takes_no_transaction_id(self, adapter):
        """A row lock would give each read a transaction id, and its commit a flush of
        the log to disk."""
        assigned = "SELECT pg_current_xact_id_if_assigned()"
        spec = CollectionSpec(name="read_only")
        adapter.ensure_collection("test", spec)
        try:
            with adapter.transaction() as connection:
                adapter.require_collection(connection, "test", "read_only")
                assert connection.execute(assigned).fetchone()[0] is None
                # Another call may change the collection meanwhile: this read has its
                # snapshot, and waits for nobody.
                adapter.ensure_collection(
                    "test",
                    CollectionSpec(
                        name="read_only", fields=(FieldSpec(name="n", type="int"),)
                    ),
                )
                again = adapter.require_collection(connection, "test", "read_only")
                assert again.fields == ()
            with adapter.transaction(write=True) as connection:
                adapter.require_collection(connection, "test", "read_only")
                assert connection.execute(assigned).fetchone()[0] is not None
        finally:
            adapter.drop_collection("test", "read_only")

    def test_pool_reuses_connections_after_rollback_and_releases_on_close(
        self, adapter
    ):
        from psycopg.pq import TransactionStatus
        from psycopg_pool import PoolClosed

        with adapter.transaction() as connection:
            pid = connection.info.backend_pid
        with (
            pytest.raises(RuntimeError, match="abort"),
            adapter.transaction(write=True) as connection,
        ):
            connection.execute("CREATE TEMP TABLE rolled_back (value INT)")
            raise RuntimeError("abort")
        with adapter.transaction() as connection:
            assert connection.info.backend_pid == pid
            assert (
                connection.execute(
                    "SELECT to_regclass('pg_temp.rolled_back')"
                ).fetchone()[0]
                is None
            )
        assert connection.info.transaction_status == TransactionStatus.IDLE
        adapter.close()
        adapter.close()
        assert connection.closed
        with pytest.raises(DocumentStorageError) as failed:
            adapter.collections("module")
        assert isinstance(failed.value.__cause__, PoolClosed)

    @pytest.mark.parametrize("duplicates", [False, True])
    def test_stale_index_is_repaired_atomically_and_unchanged_index_is_reused(
        self, docs, duplicates
    ):
        spec = CollectionSpec(
            name="records", fields=(FieldSpec(name="x", type="string", unique=True),)
        )
        docs.ensure_collection("module", spec)
        name, _ = docs.index_statements("module", spec)[0]
        qualified = docs.documents_table.rsplit(".", 1)[0] + "." + name
        with docs.transaction(write=True) as connection:
            connection.execute(f"DROP INDEX {qualified}")
            connection.execute(
                f"CREATE UNIQUE INDEX {name} ON {docs.documents_table} ((NULL::text)) WHERE namespace = 'module' AND collection = 'records'"
            )
        docs.put("module", "records", "one", {"x": "value"}, None)
        if duplicates:
            docs.put("module", "records", "two", {"x": "value"}, None)
            with pytest.raises(UniqueViolation):
                docs.ensure_collection("module", spec)
            with docs.transaction() as connection:
                definition = connection.execute(
                    "SELECT pg_get_indexdef(to_regclass(%s))", (qualified,)
                ).fetchone()[0]
                assert "NULL::text" in definition
            docs.delete("module", "records", "two", None)
        docs.ensure_collection("module", spec)
        with pytest.raises(UniqueViolation):
            docs.put("module", "records", "duplicate", {"x": "value"}, None)
        with docs.transaction() as connection:
            oid = connection.execute(
                "SELECT to_regclass(%s)::oid", (qualified,)
            ).fetchone()[0]
        docs.ensure_collection("module", spec)
        with docs.transaction() as connection:
            assert (
                connection.execute(
                    "SELECT to_regclass(%s)::oid", (qualified,)
                ).fetchone()[0]
                == oid
            )

    def test_boot_lock_wait_is_bounded_and_reported_as_storage_error(
        self, adapter, connection_options
    ):
        from psycopg.errors import QueryCanceled

        lock_id = int.from_bytes(
            hashlib.sha256(connection_options["schema"].encode()).digest()[:8],
            signed=True,
        )
        with adapter.transaction() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(%s)", (lock_id,))
            with pytest.raises(DocumentStorageError) as failed:
                DocumentSecondaryAdapterPostgreSQL(
                    **connection_options, statement_timeout=100
                )
            assert isinstance(failed.value.__cause__, QueryCanceled)
        assert adapter.collections("module") == []

    def test_a_statement_out_of_time_is_a_timeout_for_the_caller(
        self, adapter, connection_options
    ):
        impatient = DocumentSecondaryAdapterPostgreSQL(
            **connection_options, statement_timeout=100
        )
        try:
            with (
                pytest.raises(DocumentTimeoutError) as failed,
                impatient.transaction() as connection,
            ):
                connection.execute("SELECT pg_sleep(5)")
            assert isinstance(failed.value, TimeoutError)
            assert "took too long" in str(failed.value)
            assert impatient.collections("module") == []
        finally:
            impatient.close()

    def test_pool_acquisition_timeout_uses_portable_storage_error(
        self, adapter, connection_options
    ):
        from psycopg_pool import PoolTimeout

        limited = DocumentSecondaryAdapterPostgreSQL(
            **connection_options, pool_max_size=1
        )
        limited._pool.timeout = 0.05
        try:
            with limited.transaction():
                with pytest.raises(DocumentStorageError) as failed:
                    limited.collections("module")
                assert isinstance(failed.value.__cause__, PoolTimeout)
            assert limited.collections("module") == []
        finally:
            limited.close()

    def test_a_range_and_a_page_of_a_datetime_order_scan_its_index(
        self, docs, monkeypatch
    ):
        """The index holds the text's prefix: a range and a page's cursor bound it, so the
        index scans from where the page starts, not every entry of the field (#1916)."""
        from contextlib import contextmanager
        from datetime import UTC, datetime, timedelta

        spec = CollectionSpec(
            name="events",
            fields=(FieldSpec(name="at", type="datetime", indexed=True),),
        )
        docs.ensure_collection("module", spec)
        base = datetime(2026, 12, 8, tzinfo=UTC)
        for n in range(40):
            docs.put(
                "module",
                "events",
                f"e{n:02d}",
                {"at": base + timedelta(minutes=n)},
                None,
            )

        statements: list[tuple[str, list]] = []
        opened = docs.transaction

        @contextmanager
        def recording(*, write=False):
            with opened(write=write) as connection:

                class Recorder:
                    read_only = True

                    def execute(self, query, params=()):
                        statements.append((query, list(params)))
                        return connection.execute(query, params)

                yield Recorder()

        monkeypatch.setattr(docs, "transaction", recording)
        where = [("at", "gte", base + timedelta(minutes=10))]
        first = docs.find("module", "events", where, ("at", "desc"), 5, None)
        second = docs.find("module", "events", where, ("at", "desc"), 5, first.cursor)
        monkeypatch.undo()
        assert [d.id for d in first.items + second.items] == [
            f"e{n:02d}" for n in range(39, 29, -1)
        ]

        query, params = [s for s in statements if "ORDER BY" in s[0]][-1]
        with docs.transaction() as connection:
            connection.execute("SET LOCAL enable_seqscan = off")
            connection.execute("SET LOCAL enable_bitmapscan = off")
            plan = "\n".join(
                row[0] for row in connection.execute("EXPLAIN " + query, params)
            )
        # The bounds the index scan starts and stops at: the range's and the cursor's, on
        # the text's prefix (PostgreSQL prints the function quoted: "left").
        bounds = plan.split("Index Cond:", 1)[1].split("\n", 1)[0]
        assert '"left"(' in bounds, plan
        assert "ROW(" in bounds, plan

    @pytest.fixture
    def connection_options(self):
        dsn = os.environ.get("DOCUMENT_TEST_POSTGRES_DSN")
        if not dsn:
            pytest.skip("Set DOCUMENT_TEST_POSTGRES_DSN to run the PostgreSQL contract")
        return {"dsn": dsn, "schema": "document_test_" + uuid4().hex}

    @pytest.fixture
    def peer(self, connection_options, adapter):
        peer = DocumentSecondaryAdapterPostgreSQL(**connection_options)
        yield peer
        peer.close()

    @pytest.fixture
    def adapter(self, connection_options):
        import psycopg
        from psycopg import sql

        adapter = DocumentSecondaryAdapterPostgreSQL(**connection_options)
        try:
            yield adapter
        finally:
            adapter.close()
            with psycopg.connect(connection_options["dsn"]) as connection:
                connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(
                        sql.Identifier(connection_options["schema"])
                    )
                )


def test_pool_is_closed_when_initialization_fails():
    with patch(
        "naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterPostgreSQL.ConnectionPool"
    ) as pool:
        pool.return_value.open.side_effect = RuntimeError("unavailable")
        with pytest.raises(RuntimeError, match="unavailable"):
            DocumentSecondaryAdapterPostgreSQL("dbname=unused")
        pool.return_value.close.assert_called_once()


@pytest.mark.integration
def test_a_store_made_before_partitions_boots_with_its_indexes_and_documents():
    """The boot DDL of the adapter before partitions, then a collection, its
    indexes and a document: a new adapter adds the partition column in place
    and rebuilds no index."""
    import psycopg
    from naas_abi_core.services.document.adapters.secondary.document_codec import (
        dumps,
        encode,
    )
    from naas_abi_core.services.document.adapters.secondary.document_sql import (
        DocumentSQL,
    )
    from psycopg import sql

    dsn = os.environ.get("DOCUMENT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set DOCUMENT_TEST_POSTGRES_DSN to run the PostgreSQL contract")
    schema = "document_test_" + uuid4().hex
    people = CollectionSpec(
        name="people",
        fields=(
            FieldSpec(name="email", type="string", unique=True),
            FieldSpec(name="age", type="int", indexed=True),
        ),
        unique_together=(("first", "last"),),
    )

    class Compiler(DocumentSQL):
        def transaction(self, *, write=False):
            raise AssertionError("no database access")

    compiler = Compiler(
        postgres=True,
        documents=f'"{schema}".abi_documents',
        collections=f'"{schema}".abi_document_collections',
    )
    with psycopg.connect(dsn) as connection:
        connection.execute(f'CREATE SCHEMA "{schema}"')
        connection.execute(
            f'CREATE TABLE "{schema}".abi_document_collections (namespace TEXT COLLATE "C" NOT NULL, name TEXT COLLATE "C" NOT NULL, spec TEXT NOT NULL, PRIMARY KEY (namespace, name))'
        )
        connection.execute(
            f'CREATE TABLE "{schema}".abi_documents (namespace TEXT COLLATE "C" NOT NULL, collection TEXT COLLATE "C" NOT NULL, id TEXT COLLATE "C" NOT NULL, data JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL, updated_at TIMESTAMPTZ NOT NULL, version BIGINT NOT NULL, PRIMARY KEY (namespace, collection, id))'
        )
        connection.execute(
            f'INSERT INTO "{schema}".abi_document_collections VALUES (%s, %s, %s)',  # nosec B608 - a random test schema
            ("module", "people", people.model_dump_json(exclude={"partition_key"})),
        )
        for name, statement in compiler.index_statements("module", people):
            connection.execute(statement.replace("%%", "%"))
            fingerprint = (
                "abi-document-index:" + hashlib.sha256(statement.encode()).hexdigest()
            )
            connection.execute(
                f"COMMENT ON INDEX \"{schema}\".{name} IS '{fingerprint}'"
            )
        connection.execute(
            f"INSERT INTO \"{schema}\".abi_documents VALUES ('module', 'people', 'p1', %s, '2026-01-01T00:00:00Z', '2026-01-02T00:00:00Z', 3)",  # nosec B608 - a random test schema
            (dumps(encode({"email": "a@example.com", "age": 7})),),
        )

    def state():
        with psycopg.connect(dsn) as reader:
            return (
                reader.execute(
                    "SELECT c.relname, c.oid, pg_get_indexdef(c.oid), obj_description(c.oid, 'pg_class') FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relname LIKE 'abi\\_doc\\_%%' ORDER BY c.relname",
                    (schema,),
                ).fetchall(),
                reader.execute(
                    f'SELECT * FROM "{schema}".abi_document_collections'  # nosec B608 - a random test schema
                ).fetchall(),
                reader.execute(
                    f'SELECT namespace, collection, id, data, created_at, updated_at, version FROM "{schema}".abi_documents'  # nosec B608 - a random test schema
                ).fetchall(),
            )

    before = state()
    adapter = DocumentSecondaryAdapterPostgreSQL(dsn, schema=schema)
    try:
        adapter.ensure_collection("module", people)
        after = state()
        assert after[0] == before[0]  # indexes: same SQL, not rebuilt
        assert after[1] == before[1]  # catalog
        assert after[2] == before[2]  # documents
        assert len(before[0]) == 3
        document = adapter.get("module", "people", "p1")
        assert (document.data, document.version) == (
            {"email": "a@example.com", "age": 7},
            3,
        )
        with pytest.raises(UniqueViolation):
            adapter.put("module", "people", "p2", {"email": "a@example.com"}, None)
        with adapter.transaction() as reader:
            assert reader.execute(
                f'SELECT partition FROM "{schema}".abi_documents'  # nosec B608 - a random test schema
            ).fetchall() == [("",)]
    finally:
        adapter.close()
        with psycopg.connect(dsn) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
            )


@pytest.mark.integration
def test_a_store_made_before_compound_indexes_boots_and_adds_only_its_new_index():
    """A store with field, unique and unique-group indexes (their SQL is
    pinned in document_sql_test) boots with the same catalog, documents and
    indexes (same definition, oid and fingerprint). Declaring a compound
    index then adds that index alone."""
    import json

    import psycopg
    from naas_abi_core.services.document.DocumentPort import IndexSpec
    from psycopg import sql

    dsn = os.environ.get("DOCUMENT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set DOCUMENT_TEST_POSTGRES_DSN to run the PostgreSQL contract")
    schema = "document_test_" + uuid4().hex
    people = CollectionSpec(
        name="people",
        fields=(
            FieldSpec(name="email", type="string", unique=True),
            FieldSpec(name="age", type="int", indexed=True),
        ),
        unique_together=(("first", "last"),),
    )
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
        with psycopg.connect(dsn) as reader:
            return (
                reader.execute(
                    "SELECT c.relname, c.oid, pg_get_indexdef(c.oid), obj_description(c.oid, 'pg_class') FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relname LIKE 'abi\\_doc\\_%%' ORDER BY c.relname",
                    (schema,),
                ).fetchall(),
                reader.execute(
                    f'SELECT * FROM "{schema}".abi_document_collections ORDER BY name'  # nosec B608 - a random test schema
                ).fetchall(),
                reader.execute(
                    f'SELECT namespace, collection, id, data, created_at, updated_at, version, partition FROM "{schema}".abi_documents ORDER BY id'  # nosec B608 - a random test schema
                ).fetchall(),
            )

    try:
        first = DocumentSecondaryAdapterPostgreSQL(dsn, schema=schema)
        for spec in (people, tasks):
            first.ensure_collection("module", spec)
        first.put("module", "people", "p1", {"email": "a@example.com", "age": 7}, None)
        first.put(
            "module", "tasks", "t1", {"project": "a", "stage": "s", "rank": "r"}, 0
        )
        first.close()
        before = state()
        assert [json.loads(row[2]).get("indexes") for row in before[1]] == [None, None]
        adapter = DocumentSecondaryAdapterPostgreSQL(dsn, schema=schema)
        try:
            for spec in (people, tasks):
                adapter.ensure_collection("module", spec)
            assert state() == before
            column = IndexSpec(equal=("project", "stage"), sort="rank")
            adapter.ensure_collection(
                "module", CollectionSpec(name="tasks", indexes=(column,))
            )
            after = state()
            added = set(after[0]) - set(before[0])
            assert set(before[0]) <= set(after[0])  # same definition and oid
            assert [row[0] for row in added] == [
                adapter.index_name("module", "tasks", column.fields, "sorted")
            ]
            assert after[1][0] == before[1][0]  # people
            assert json.loads(after[1][1][2])["indexes"] == [
                {"equal": ["project", "stage"], "sort": "rank"}
            ]
            assert after[2] == before[2]
            rows = adapter.find(
                "module",
                "tasks",
                [("project", "eq", "a"), ("stage", "eq", "s")],
                ("rank", "asc"),
                10,
                None,
            ).items
            assert [row.id for row in rows] == ["t1"]
        finally:
            adapter.close()
    finally:
        with psycopg.connect(dsn) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(schema)
                )
            )
