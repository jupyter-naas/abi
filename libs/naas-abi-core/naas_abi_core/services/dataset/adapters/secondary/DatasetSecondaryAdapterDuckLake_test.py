import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from naas_abi_core.services.dataset.adapters.secondary import (
    DatasetSecondaryAdapterDuckLake as ducklake_module,
)
from naas_abi_core.services.dataset.adapters.secondary.DatasetSecondaryAdapterDuckLake import (
    CATALOG_ALIAS,
    DatasetSecondaryAdapterDuckLake,
    _S3Settings,
)
from naas_abi_core.services.dataset.DatasetPort import (
    ColumnSpec,
    DatasetNotFoundError,
    DatasetSchemaError,
    DatasetSpec,
    PartitionSpec,
)
from naas_abi_core.services.dataset.tests.dataset__secondary_adapter__generic_test import (
    DatasetSecondaryAdapterContract,
)


class TestDatasetSecondaryAdapterDuckLake(DatasetSecondaryAdapterContract):
    @pytest.fixture
    def adapter(self, tmp_path):
        return DatasetSecondaryAdapterDuckLake(
            catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
            data_path=str(tmp_path / "datasets"),
            max_retries=10,
            retry_base_delay_seconds=0.01,
        )

    def test_write_stream_retries_replay_staged_rows_not_the_iterator(
        self, adapter, monkeypatch
    ):
        import duckdb

        adapter.create(self._spec())
        current_snapshot = adapter._current_snapshot
        conflicts = []

        def conflict_once(con):
            if not conflicts:
                conflicts.append(1)
                raise duckdb.TransactionException("transaction conflict")
            return current_snapshot(con)

        monkeypatch.setattr(adapter, "_current_snapshot", conflict_once)

        adapter.write_stream("github_commits", self._commits(500), namespace="acme")

        assert conflicts == [1]  # the transaction ran twice
        assert self._totals(adapter) == (500, sum(range(500)))

    def test_reserved_column_names_are_quoted(self, adapter):
        spec = DatasetSpec(
            name="time_entries",
            namespace="clockify",
            columns=(
                ColumnSpec(name="id", type="string"),
                ColumnSpec(name="start", type="timestamp"),
                ColumnSpec(name="end", type="timestamp"),
                ColumnSpec(name="duration_hours", type="double"),
            ),
            partitions=(PartitionSpec(column="start", transform="month"),),
            primary_key=("id",),
        )
        adapter.create(spec)
        adapter.write(
            "time_entries",
            [
                {
                    "id": "te-1",
                    "start": "2026-04-15T09:00:00Z",
                    "end": "2026-04-15T12:00:00Z",
                    "duration_hours": 3.0,
                }
            ],
            namespace="clockify",
        )
        total = adapter.query(
            "SELECT SUM(duration_hours) AS hours FROM time_entries",
            namespace="clockify",
        )
        assert total.rows[0]["hours"] == 3.0
        row = adapter.query(
            'SELECT "end" AS ended_at FROM time_entries',
            namespace="clockify",
        )
        assert row.rows[0]["ended_at"] is not None

    def test_upsert_requires_primary_key(self, adapter):
        adapter.create(
            DatasetSpec(
                name="unkeyed",
                columns=(ColumnSpec(name="value", type="string"),),
            )
        )
        with pytest.raises(DatasetSchemaError, match="has no primary key"):
            adapter.write("unkeyed", [{"value": "x"}], mode="upsert")

    def test_delete_preserves_historical_rows(self, adapter):
        adapter.create(
            DatasetSpec(
                name="events",
                columns=(
                    ColumnSpec(name="id", type="integer"),
                    ColumnSpec(name="value", type="string"),
                ),
                primary_key=("id",),
            )
        )
        before_delete = adapter.write("events", [{"id": 1, "value": "keep in history"}])

        adapter.query("DELETE FROM events WHERE id = 1")

        assert adapter.query("SELECT * FROM events").rows == []
        assert adapter.query(
            "SELECT * FROM events", snapshot_id=before_delete.snapshot_id
        ).rows == [{"id": 1, "value": "keep in history"}]

    def test_concurrent_sqlite_writers_preserve_acknowledged_appends(self, adapter):
        adapter.create(
            DatasetSpec(
                name="events",
                columns=(
                    ColumnSpec(name="id", type="integer"),
                    ColumnSpec(name="value", type="string"),
                ),
                primary_key=("id",),
            )
        )

        def append(index: int) -> None:
            adapter.write("events", [{"id": index, "value": f"event-{index}"}])

        with ThreadPoolExecutor(max_workers=3) as executor:
            list(executor.map(append, range(3)))

        result = adapter.query("SELECT id FROM events ORDER BY id")
        assert [row["id"] for row in result.rows] == list(range(3))

    def test_retriable_attach_conflict_replays_against_fresh_connection(
        self, adapter, monkeypatch
    ):
        import duckdb

        adapter.create(
            DatasetSpec(
                name="events",
                columns=(ColumnSpec(name="id", type="integer"),),
            )
        )
        real_connect = adapter._connect
        attempts = 0

        def flaky_connect(*, snapshot_id=None):
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise duckdb.TransactionException("simulated catalog conflict")
            return real_connect(snapshot_id=snapshot_id)

        monkeypatch.setattr(adapter, "_connect", flaky_connect)
        adapter.write("events", [{"id": 1}])

        assert attempts == 3
        assert adapter.query("SELECT * FROM events").rows == [{"id": 1}]

    def test_write_returns_the_snapshot_committed_by_its_connection(
        self, adapter, monkeypatch
    ):
        adapter.create(
            DatasetSpec(
                name="events",
                columns=(ColumnSpec(name="id", type="integer"),),
            )
        )
        monkeypatch.setattr(adapter, "_current_snapshot", lambda con: 999_999)

        written = adapter.write("events", [{"id": 1}])

        assert written.snapshot_id != 999_999
        assert written.snapshot_id == adapter.list_snapshots()[-1].snapshot_id

    def test_noop_write_returns_the_current_snapshot(self, adapter):
        created = adapter.create(
            DatasetSpec(
                name="events",
                columns=(ColumnSpec(name="id", type="integer"),),
            )
        )

        written = adapter.write("events", [])

        assert written.snapshot_id == created.snapshot_id

    def test_describe_reads_one_table_from_the_metadata_catalog(
        self, adapter, monkeypatch
    ):
        """duckdb_tables() lists every table in the lake: seconds at a few hundred."""
        adapter.create(
            DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
        )
        statements: list[str] = []
        real_read = adapter._read

        class Recording:
            def __init__(self, con):
                self._con = con

            def execute(self, sql, *args):
                statements.append(sql)
                return self._con.execute(sql, *args)

        monkeypatch.setattr(
            adapter,
            "_read",
            lambda operation: real_read(lambda con: operation(Recording(con))),
        )

        assert adapter.describe("events").name == "events"
        assert not any("duckdb_tables" in sql for sql in statements)

    def test_describe_sees_a_recreated_table_not_the_dropped_one(self, adapter):
        adapter.create(
            DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
        )
        adapter.drop("events")
        with pytest.raises(DatasetNotFoundError):
            adapter.describe("events")

        adapter.create(
            DatasetSpec(
                name="events", columns=(ColumnSpec(name="label", type="string"),)
            )
        )

        assert [c.name for c in adapter.describe("events").columns] == ["label"]

    def test_reads_reuse_a_single_connection_across_calls(self, adapter, monkeypatch):
        import duckdb

        adapter.create(
            DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
        )
        adapter.write("events", [{"id": 1}])

        real_connect = duckdb.connect
        connect_calls = []

        def counting_connect(*args, **kwargs):
            connect_calls.append((args, kwargs))
            return real_connect(*args, **kwargs)

        monkeypatch.setattr(duckdb, "connect", counting_connect)

        adapter.describe("events")
        adapter.list()
        adapter.query("SELECT * FROM events")
        adapter.list_snapshots()
        adapter._snapshot_exists(1)

        assert len(connect_calls) == 1

    def test_reused_read_connection_sees_writes_from_other_connections(self, tmp_path):
        catalog = f"sqlite:{tmp_path / 'datasets.sqlite'}"
        data_path = str(tmp_path / "datasets")
        reader = DatasetSecondaryAdapterDuckLake(catalog=catalog, data_path=data_path)
        writer = DatasetSecondaryAdapterDuckLake(catalog=catalog, data_path=data_path)

        reader.create(
            DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
        )
        # Warm the reader's cached connection before the other adapter writes.
        assert reader.list() != []

        writer.write("events", [{"id": 1}])

        assert reader.query("SELECT id FROM events").rows == [{"id": 1}]

    def test_a_failed_read_does_not_break_the_shared_connection(self, adapter):
        adapter.create(
            DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
        )
        adapter.write("events", [{"id": 1}])

        with pytest.raises(Exception):
            adapter.query("SELECT * FROM not_a_real_table")

        assert adapter.query("SELECT id FROM events").rows == [{"id": 1}]

    def test_concurrent_reads_share_one_connection(self, adapter):
        adapter.create(
            DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
        )
        adapter.write("events", [{"id": i} for i in range(20)])

        def read(_: int) -> int:
            return adapter.query("SELECT count(*) AS n FROM events").rows[0]["n"]

        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(read, range(40)))

        assert results == [20] * 40

    def test_pinned_snapshot_query_still_uses_its_own_connection(
        self, adapter, monkeypatch
    ):
        """SNAPSHOT_VERSION is fixed at ATTACH time, so time travel can't share
        the adapter's one cached, latest-snapshot read connection."""
        import duckdb

        created = adapter.create(
            DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
        )
        adapter.write("events", [{"id": 1}])
        # Warm the shared read connection at the latest snapshot.
        adapter.list()

        real_connect = duckdb.connect
        connect_calls = []

        def counting_connect(*args, **kwargs):
            connect_calls.append((args, kwargs))
            return real_connect(*args, **kwargs)

        monkeypatch.setattr(duckdb, "connect", counting_connect)

        result = adapter.query("SELECT * FROM events", snapshot_id=created.snapshot_id)

        assert result.rows == []
        assert len(connect_calls) == 1

    def test_pinned_reads_reuse_connection_and_keep_snapshots_isolated(
        self, adapter, monkeypatch
    ):
        adapter.create(
            DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
        )
        first = adapter.write("events", [{"id": 1}]).snapshot_id
        second = adapter.write("events", [{"id": 2}]).snapshot_id
        connect = adapter._connect
        snapshots = []

        def counted(**kwargs):
            snapshots.append(kwargs.get("snapshot_id"))
            return connect(**kwargs)

        adapter.list()
        monkeypatch.setattr(adapter, "_connect", counted)

        def read(snapshot):
            return adapter.query(
                "SELECT id FROM events ORDER BY id", snapshot_id=snapshot
            ).rows

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(read, [first, second] * 8))
        assert results == [[{"id": 1}], [{"id": 1}, {"id": 2}]] * 8
        assert sorted(snapshots) == sorted([first, second])
        with pytest.raises(Exception):
            adapter.query("SELECT * FROM absent", snapshot_id=first)
        assert read(first) == [{"id": 1}]

    def test_snapshot_connection_cache_is_bounded(self, adapter):
        adapter.create(
            DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
        )
        versions = [adapter.write("events", [{"id": n}]).snapshot_id for n in range(6)]
        for version in versions:
            adapter.query("SELECT count(*) FROM events", snapshot_id=version)
        assert len(adapter._snapshot_connections) <= 4
        assert adapter.query("SELECT id FROM events", snapshot_id=versions[0]).rows == [
            {"id": 0}
        ]

    def test_retiring_snapshot_cache_does_not_interrupt_active_cursor(self, adapter):
        adapter.create(
            DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
        )
        snapshot = adapter.write("events", [{"id": 1}]).snapshot_id
        cursor = adapter._get_snapshot_connection(snapshot).cursor()
        try:
            adapter.flush("events")
            assert not adapter._snapshot_connections
            assert cursor.execute(
                "SELECT id FROM abi_datasets.default.events"
            ).fetchall() == [(1,)]
        finally:
            cursor.close()
        assert adapter.query("SELECT id FROM events", snapshot_id=snapshot).rows == [
            {"id": 1}
        ]

    def test_connect_owns_ducklake_catalog_migrations(self, adapter, monkeypatch):
        import duckdb

        class RecordingConnection:
            def __init__(self):
                self.statements = []

            def execute(self, statement):
                self.statements.append(statement)
                return self

            def close(self):
                return None

        connection = RecordingConnection()
        monkeypatch.setattr(duckdb, "connect", lambda: connection)

        assert adapter._connect() is connection
        attach = next(
            statement
            for statement in connection.statements
            if statement.startswith("ATTACH ")
        )
        assert "AUTOMATIC_MIGRATION" in attach


def test_dataset_spec_validates_primary_key_and_partition_columns():
    with pytest.raises(ValueError, match="Primary key columns"):
        DatasetSpec(
            name="events",
            columns=(ColumnSpec(name="id", type="string"),),
            primary_key=("missing",),
        )
    with pytest.raises(ValueError, match="Partition columns"):
        DatasetSpec(
            name="events",
            columns=(ColumnSpec(name="id", type="string"),),
            partitions=(PartitionSpec(column="missing"),),
        )


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("ABI_TEST_DUCKLAKE_POSTGRES") != "1",
    reason="set ABI_TEST_DUCKLAKE_POSTGRES=1 to run the PostgreSQL catalog test",
)
def test_postgres_catalog_concurrent_writers_preserve_acknowledged_appends(tmp_path):
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer(
        "postgres:16-alpine",
        username="ducklake",
        password="ducklake",
        dbname="ducklake",
    ) as postgres:
        catalog = f"postgres:{postgres.get_connection_url(driver=None)}"
        data_path = str(tmp_path / "datasets")
        setup_adapter = DatasetSecondaryAdapterDuckLake(
            catalog=catalog,
            data_path=data_path,
        )
        setup_adapter.create(
            DatasetSpec(
                name="events",
                columns=(
                    ColumnSpec(name="id", type="integer"),
                    ColumnSpec(name="value", type="string"),
                ),
                primary_key=("id",),
            )
        )

        def append(index: int) -> None:
            adapter = DatasetSecondaryAdapterDuckLake(
                catalog=catalog,
                data_path=data_path,
                max_retries=20,
                retry_base_delay_seconds=0.01,
                retry_max_delay_seconds=0.2,
            )
            adapter.write("events", [{"id": index, "value": f"event-{index}"}])

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(append, range(8)))

        result = setup_adapter.query("SELECT id FROM events ORDER BY id")
        assert [row["id"] for row in result.rows] == list(range(8))


def _two_tables(adapter: DatasetSecondaryAdapterDuckLake) -> None:
    for name in ("slow", "busy"):
        adapter.create(
            DatasetSpec(
                name=name,
                columns=(ColumnSpec(name="id", type="integer"),),
                primary_key=("id",),
            )
        )


def _racing_write(
    catalog: str, data_path: str, *, commit_retries: int
) -> tuple[int, Exception | None]:
    """A write to ``slow`` while another writer commits to ``busy``: how many
    times the slow write's transaction ran, and what it raised."""
    slow = DatasetSecondaryAdapterDuckLake(
        catalog=catalog,
        data_path=data_path,
        max_retries=0,
        commit_retries=commit_retries,
    )
    busy = DatasetSecondaryAdapterDuckLake(catalog=catalog, data_path=data_path)
    runs = 0

    def operation(con):
        nonlocal runs
        runs += 1
        con.execute(
            "INSERT INTO abi_datasets.default.slow VALUES (?)",  # nosec B608
            [runs],
        )
        if runs == 1:  # another writer commits while this one is still open
            busy.write("busy", [{"id": 1}])

    try:
        slow._write_transaction(operation)
    except Exception as exc:  # noqa: BLE001 - returned for the assertion
        return runs, exc
    return runs, None


def test_commits_on_other_tables_no_longer_fail_a_running_write(tmp_path):
    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
        data_path=str(tmp_path / "datasets"),
        commit_retries=3,
    )
    con = adapter._connect()
    try:
        setting = con.execute(
            "SELECT current_setting('ducklake_max_retry_count')"
        ).fetchone()
    finally:
        con.close()
    assert int(setting[0]) == 3
    with pytest.raises(ValueError, match="commit_retries"):
        DatasetSecondaryAdapterDuckLake(
            catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
            data_path=str(tmp_path / "datasets"),
            commit_retries=-1,
        )


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("ABI_TEST_DUCKLAKE_POSTGRES") != "1",
    reason="set ABI_TEST_DUCKLAKE_POSTGRES=1 to run the PostgreSQL catalog test",
)
def test_postgres_catalog_write_survives_a_commit_to_another_table(tmp_path):
    """wise_list_transactions failed with INTERNAL on 2026-10-13: its 46 s write
    lost every commit race to a writer committing elsewhere once a second."""
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer(
        "postgres:16-alpine",
        username="ducklake",
        password="ducklake",
        dbname="ducklake",
    ) as postgres:
        catalog = f"postgres:{postgres.get_connection_url(driver=None)}"
        data_path = str(tmp_path / "datasets")
        _two_tables(DatasetSecondaryAdapterDuckLake(catalog, data_path))

        # Without DuckLake's own commit retry, the unrelated commit fails it.
        runs, error = _racing_write(catalog, data_path, commit_retries=0)
        assert runs == 1
        assert error is not None and "retry count of 0" in str(error)

        # With it, only the commit is redone: the transaction ran once.
        runs, error = _racing_write(catalog, data_path, commit_retries=10)
        assert (runs, error) == (1, None)
        result = DatasetSecondaryAdapterDuckLake(catalog, data_path).query(
            "SELECT count(*) AS n FROM slow"
        )
        assert result.rows == [{"n": 1}]


class TestObjectStoreDataPath:
    """``data_path`` may use S3-compatible storage when explicitly configured."""

    @pytest.mark.parametrize(
        "data_path",
        (
            "gs://bucket/datasets/",
            "gcs://bucket/datasets/",
            "r2://bucket/datasets/",
            "azure://container/datasets/",
            "abfss://container/datasets/",
        ),
    )
    def test_unsupported_object_store_schemes_are_rejected(self, tmp_path, data_path):
        with pytest.raises(ValueError, match="Unsupported dataset data_path scheme"):
            DatasetSecondaryAdapterDuckLake(
                catalog=f"sqlite:{tmp_path / 'catalog.sqlite'}",
                data_path=data_path,
            )

    @pytest.mark.parametrize("scheme", ("s3", "s3a"))
    def test_s3_compatible_data_path_schemes_are_accepted(self, tmp_path, scheme):
        DatasetSecondaryAdapterDuckLake(
            catalog=f"sqlite:{tmp_path / 'catalog.sqlite'}",
            data_path=f"{scheme}://bucket/datasets/",
        )

    def test_endpoint_implies_path_style_and_derives_ssl_from_the_scheme(self):
        assert _S3Settings(
            endpoint="http://minio:9000", access_key_id="k", secret_access_key="s"
        ).sql() == (
            "TYPE s3, KEY_ID 'k', SECRET 's', ENDPOINT 'minio:9000', "
            "URL_STYLE 'path', USE_SSL false, REGION 'us-east-1'"
        )
        assert (
            "USE_SSL true"
            in _S3Settings(endpoint="https://s3.example.com", access_key_id="k").sql()
        )

    def test_scheme_less_endpoint_requires_an_explicit_ssl_choice(self):
        with pytest.raises(ValueError, match="scheme or set s3_use_ssl"):
            _S3Settings(endpoint="minio:9000")

        sql = _S3Settings(endpoint="minio:9000", use_ssl=False).sql()
        assert "ENDPOINT 'minio:9000'" in sql
        assert "USE_SSL false" in sql

    def test_explicit_settings_win_over_what_the_scheme_implies(self):
        sql = _S3Settings(
            endpoint="http://minio:9000",
            url_style="vhost",
            use_ssl=True,
            region="eu-west-3",
        ).sql()
        assert "URL_STYLE 'vhost'" in sql
        assert "USE_SSL true" in sql
        assert "REGION 'eu-west-3'" in sql

    def test_no_endpoint_leaves_duckdb_defaults_alone(self):
        assert _S3Settings(access_key_id="k", secret_access_key="s").sql() == (
            "TYPE s3, KEY_ID 'k', SECRET 's', REGION 'us-east-1'"
        )

    def test_credentials_are_escaped_not_interpolated(self):
        assert "SECRET 'pa''ss'" in _S3Settings(secret_access_key="pa'ss").sql()

    def test_settings_are_inert_until_something_is_configured(self):
        assert _S3Settings().configured is False
        assert _S3Settings(access_key_id="k").configured is True

    def test_s3_settings_on_a_local_data_path_are_rejected(self, tmp_path):
        """Silently ignoring them would leave the store unreachable at write time."""
        with pytest.raises(ValueError, match="not an object store URI"):
            DatasetSecondaryAdapterDuckLake(
                catalog=f"sqlite:{tmp_path / 'catalog.sqlite'}",
                data_path=str(tmp_path / "data"),
                s3_endpoint="http://minio:9000",
            )

    def test_a_local_data_path_still_needs_no_object_store_setup(self, tmp_path):
        adapter = DatasetSecondaryAdapterDuckLake(
            catalog=f"sqlite:{tmp_path / 'catalog.sqlite'}",
            data_path=str(tmp_path / "data"),
        )
        adapter.create(
            DatasetSpec(name="plain", columns=(ColumnSpec(name="id", type="integer"),))
        )
        adapter.write("plain", [{"id": 1}])
        assert adapter.query("SELECT id FROM plain").rows == [{"id": 1}]


def test_query_stream_fetches_rows_in_batches_not_through_query(tmp_path, monkeypatch):
    from naas_abi_core.services.dataset.adapters.secondary import (
        DatasetSecondaryAdapterDuckLake as module,
    )

    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
        data_path=str(tmp_path / "datasets"),
    )
    adapter.create(
        DatasetSpec(
            name="events",
            columns=(
                ColumnSpec(name="id", type="integer"),
                ColumnSpec(name="payload", type="json"),
            ),
        )
    )
    adapter.write("events", [{"id": n, "payload": {"n": n}} for n in range(2500)])
    monkeypatch.setattr(module, "FETCH_ROWS", 1000)
    monkeypatch.setattr(
        adapter,
        "query",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("materialized")),
    )

    with adapter.query_stream("SELECT id, payload FROM events ORDER BY id") as result:
        assert result.columns == ["id", "payload"]
        rows = iter(result.rows)
        assert next(rows) == {"id": 0, "payload": {"n": 0}}
        assert sum(1 for _ in rows) == 2499


def test_query_stream_rows_equal_query_rows_for_every_kind_of_value(tmp_path):
    """The stream reads its rows back from a spool; that must not change a
    value, a key's order, or which of two same-named columns wins."""
    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
        data_path=str(tmp_path / "datasets"),
    )
    adapter.create(
        DatasetSpec(name="seed", columns=(ColumnSpec(name="id", type="integer"),))
    )
    sql = (
        "SELECT 1180591620717411303425::HUGEINT AS huge, 0.1::DOUBLE AS ratio, "
        "CAST('NaN' AS DOUBLE) AS nan, 12.5::DECIMAL(10, 2) AS price, "
        "'0b9f2a5e-1c3d-4e5f-8a9b-0c1d2e3f4a5b'::UUID AS uid, "
        "INTERVAL 1 DAY AS span, '\\x00\\xff'::BLOB AS raw, TIME '12:30:00' AS at, "
        "TIMESTAMPTZ '2026-10-06 12:00:00+00' AS tz, [1, NULL, 3] AS list, "
        "{'a': 1, 'b': [true, NULL]} AS struct, MAP {'k': 'v'} AS map, "
        """'{"z": 1, "a": [1.5, null], "big": 1180591620717411303425}'::JSON AS doc, """
        """'café' || chr(10) || '"' AS text, NULL AS nothing, 1 AS dup, 2 AS dup"""
    )

    (row,) = adapter.query(sql).rows
    with adapter.query_stream(sql) as result:
        (streamed,) = list(result.rows)

    assert list(streamed.items()) == list(row.items())
    assert streamed["huge"] == 2**70 + 1 and streamed["dup"] == 2
    assert list(streamed["doc"]) == ["z", "a", "big"]


def test_query_stream_spools_one_batch_at_a_time(tmp_path, monkeypatch):
    """Rows are spooled FETCH_ROWS at a time and read back lazily: Python
    memory holds about one batch (0.8 MiB here), never the whole result
    (20 MiB when the spool fetched it all at once)."""
    import tracemalloc

    from naas_abi_core.services.dataset.adapters.secondary import (
        DatasetSecondaryAdapterDuckLake as module,
    )

    monkeypatch.setattr(module, "FETCH_ROWS", 100)
    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
        data_path=str(tmp_path / "datasets"),
    )
    adapter.create(
        DatasetSpec(name="seed", columns=(ColumnSpec(name="id", type="integer"),))
    )
    adapter.describe("seed")  # attach the read connection before measuring
    sql = "SELECT range AS n, repeat('x', 4000) AS pad FROM range(5000)"  # 20 MB

    tracemalloc.start()
    try:
        with adapter.query_stream(sql) as result:
            count = sum(1 for _ in result.rows)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert count == 5000
    assert peak < 5 * 1024 * 1024


def test_query_stream_removes_its_spool_on_early_exit_and_on_error(
    tmp_path, monkeypatch
):
    import tempfile

    spool_dir = tmp_path / "spool"
    spool_dir.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spool_dir))
    spools = []
    temporary_file = tempfile.TemporaryFile

    def tracked(*args, **kwargs):
        spools.append(temporary_file(*args, **kwargs))
        return spools[-1]

    monkeypatch.setattr(tempfile, "TemporaryFile", tracked)
    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
        data_path=str(tmp_path / "datasets"),
    )
    adapter.create(
        DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
    )
    adapter.write("events", [{"id": n} for n in range(10)])

    with adapter.query_stream("SELECT id FROM events") as result:
        next(iter(result.rows))  # leaves with rows unread
    with (
        pytest.raises(RuntimeError, match="reader failed"),
        adapter.query_stream("SELECT id FROM events"),
    ):
        raise RuntimeError("reader failed")
    with (
        pytest.raises(Exception, match="does not exist"),
        adapter.query_stream("SELECT id FROM missing"),
    ):
        pass  # fails while spooling

    assert len(spools) >= 2 and all(spool.closed for spool in spools)
    assert list(spool_dir.iterdir()) == []


def test_sqlite_catalog_survives_concurrent_reads_and_writes(tmp_path):
    """Reads overlapping writes on a SQLite catalog used to leave DuckDB holding
    a lock for good: every later read failed with "database is locked", even
    from a new adapter in the same process (module jobs hit it in the engine)."""
    import random
    import threading
    import time

    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'catalog.sqlite'}",
        data_path=str(tmp_path / "data"),
        retry_base_delay_seconds=0.01,
    )
    columns = (
        ColumnSpec(name="id", type="string"),
        ColumnSpec(name="v", type="string"),
    )
    for ns in "abc":
        adapter.create(
            DatasetSpec(name="t", namespace=ns, columns=columns, primary_key=("id",))
        )
    errors: list[str] = []
    stop = time.monotonic() + 4

    def write(ns: str) -> None:
        n = 0
        while time.monotonic() < stop:
            try:
                adapter.write(
                    "t", [{"id": f"{n % 20}", "v": "x"}], namespace=ns, mode="upsert"
                )
            except Exception as exc:  # noqa: BLE001 - collected for the assertion
                errors.append(f"write: {exc}")
            n += 1
            time.sleep(random.uniform(0, 0.05))

    def read(ns: str) -> None:
        while time.monotonic() < stop:
            try:
                adapter.describe("t", namespace=ns)
                adapter.query("SELECT count(*) AS n FROM t", namespace=ns)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"read: {exc}")

    def monitor(ns: str) -> None:
        # The catalog monitor job reads inlined row counts while writes go on.
        while time.monotonic() < stop:
            try:
                adapter.inlined_row_count("t", namespace=ns)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"inlined_row_count: {exc}")

    threads = [threading.Thread(target=write, args=(ns,)) for ns in "abc"]
    threads += [
        threading.Thread(target=read, args=(ns,)) for ns in "abc" for _ in range(2)
    ]
    threads += [threading.Thread(target=monitor, args=(ns,)) for ns in "ab"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert adapter.describe("t", namespace="a").name == "t"  # not locked afterwards


def test_inlined_row_count_waits_for_a_write_on_a_sqlite_catalog(tmp_path):
    """Every catalog access holds the catalog lock: a read outside it that
    overlapped a write left DuckDB holding a SQLite lock for good."""
    import threading

    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'catalog.sqlite'}",
        data_path=str(tmp_path / "data"),
    )
    adapter.create(
        DatasetSpec(
            name="t",
            columns=(ColumnSpec(name="id", type="string"),),
            primary_key=("id",),
        )
    )
    adapter.write("t", [{"id": "1"}], mode="upsert")
    counts: list[int] = []

    with adapter._catalog_lock.exclusive():
        reader = threading.Thread(
            target=lambda: counts.append(adapter.inlined_row_count("t"))
        )
        reader.start()
        reader.join(timeout=0.3)
        assert reader.is_alive(), "inlined_row_count read the catalog during a write"

    reader.join(timeout=10)
    assert not reader.is_alive() and len(counts) == 1  # runs once the write is done


def test_inlined_row_count_reads_the_spec_from_the_metadata_catalog(
    tmp_path, monkeypatch
):
    """The hourly catalog monitor counts inlined rows of every dataset:
    ``duckdb_tables()`` (``_load_spec``) costs seconds per call once the lake
    holds a few hundred tables, the metadata catalog (``_read_spec``)
    milliseconds."""
    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'catalog.sqlite'}",
        data_path=str(tmp_path / "data"),
    )
    adapter.create(
        DatasetSpec(
            name="t",
            columns=(ColumnSpec(name="id", type="string"),),
            primary_key=("id",),
        )
    )
    adapter.write("t", [{"id": str(n)} for n in range(3)])
    assert adapter.inlined_row_count("t") == 3

    def scan_every_table(*args, **kwargs):
        raise AssertionError(
            "inlined_row_count listed every table with duckdb_tables()"
        )

    monkeypatch.setattr(adapter, "_load_spec", scan_every_table)

    assert adapter.inlined_row_count("t") == 3
    with pytest.raises(DatasetNotFoundError):
        adapter.inlined_row_count("missing")


class _NoTableScan:
    """A read cursor that refuses ``duckdb_tables()``."""

    def __init__(self, con):
        self._con = con

    def execute(self, sql, *args, **kwargs):
        if "duckdb_tables()" in sql:
            raise AssertionError("listed every table in the lake with duckdb_tables()")
        return self._con.execute(sql, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._con, name)


def test_list_reads_the_specs_from_the_metadata_catalog(tmp_path, monkeypatch):
    """Every ``list()`` filtered ``duckdb_tables()``: seconds a call once the
    lake holds a few hundred tables, and the NATS dataset listener called it
    continuously."""
    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'catalog.sqlite'}",
        data_path=str(tmp_path / "data"),
    )
    for namespace, name in (
        ("analytics", "b"),
        ("analytics", "a"),
        ("other", "c"),
        ("analytics", "gone"),
        ("dropped", "d"),
    ):
        adapter.create(
            DatasetSpec(
                name=name,
                namespace=namespace,
                columns=(ColumnSpec(name="id", type="string"),),
            )
        )
    adapter.drop("gone", namespace="analytics")
    adapter.drop("d", namespace="dropped")
    adapter.query("CREATE TABLE plain (id VARCHAR)", namespace="analytics")
    expected = {
        None: adapter.list(),
        "analytics": adapter.list(namespace="analytics"),
        "missing": adapter.list(namespace="missing"),
    }
    assert [(i.namespace, i.name) for i in expected[None]] == [
        ("analytics", "a"),
        ("analytics", "b"),
        ("other", "c"),
    ]

    # A new adapter on the same catalog: its list cache is empty.
    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'catalog.sqlite'}",
        data_path=str(tmp_path / "data"),
    )
    read = adapter._read
    monkeypatch.setattr(
        adapter,
        "_read",
        lambda operation: read(lambda con: operation(_NoTableScan(con))),
    )

    assert adapter.list() == expected[None]
    assert adapter.list(namespace="analytics") == expected["analytics"]
    assert adapter.list(namespace="missing") == expected["missing"] == []


# --- compaction and snapshot expiry ---------------------------------------------------


def _files(adapter: DatasetSecondaryAdapterDuckLake, data_path) -> dict[str, int]:
    """Live data and delete files, files waiting for deletion, snapshots, and
    Parquet files on disk."""
    metadata = f'"__ducklake_metadata_{CATALOG_ALIAS}"'
    queries = {
        "data": f"SELECT count(*) FROM {metadata}.ducklake_data_file WHERE end_snapshot IS NULL",
        "deletes": f"SELECT count(*) FROM {metadata}.ducklake_delete_file WHERE end_snapshot IS NULL",
        "scheduled": f"SELECT count(*) FROM {metadata}.ducklake_files_scheduled_for_deletion",
        "snapshots": f"SELECT count(*) FROM {metadata}.ducklake_snapshot",
    }
    con = adapter._connect()
    try:
        counts = {key: con.execute(sql).fetchone()[0] for key, sql in queries.items()}
    finally:
        con.close()
    counts["on_disk"] = sum(1 for _ in data_path.rglob("*.parquet"))
    return counts


def _upserted_table(tmp_path, **options) -> DatasetSecondaryAdapterDuckLake:
    """A table written like the signal pulls: one full load, then daily upserts
    touching a few rows, each leaving a data file and a delete file."""
    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
        data_path=str(tmp_path / "datasets"),
        data_inlining_row_limit=0,
        **options,
    )
    adapter.create(
        DatasetSpec(
            name="messages",
            columns=(
                ColumnSpec(name="id", type="integer"),
                ColumnSpec(name="subject", type="string"),
            ),
            primary_key=("id",),
        )
    )
    adapter.write(
        "messages",
        [{"id": n, "subject": f"first-{n}"} for n in range(1000)],
        mode="replace",
    )
    for day in range(6):
        adapter.write(
            "messages",
            [
                {"id": n, "subject": f"day{day}-{n}"}
                for n in range(day * 10, day * 10 + 5)
            ]
            + [{"id": 5000 + day, "subject": "new"}],
            mode="upsert",
        )
    return adapter


def _contents(adapter: DatasetSecondaryAdapterDuckLake) -> list[dict]:
    return adapter.query("SELECT id, subject FROM messages ORDER BY id").rows


def test_compaction_rewrites_files_with_deletes(tmp_path):
    adapter = _upserted_table(tmp_path)
    before = _files(adapter, tmp_path / "datasets")
    rows = _contents(adapter)
    assert before["deletes"] == 1 and before["data"] > 1

    result = adapter.compact("messages")

    after = _files(adapter, tmp_path / "datasets")
    assert (after["data"], after["deletes"]) == (1, 0)
    assert _contents(adapter) == rows
    assert result.columns[0] == "step"
    steps = {row["step"]: row for row in result.rows}
    assert steps["rewrite"]["files_processed"] == 1
    assert steps["merge"]["files_processed"] == before["data"]
    assert steps["merge"]["files_created"] == 1
    # The replaced files wait for clean_up; nothing is deleted yet.
    assert after["scheduled"] > before["scheduled"]
    assert after["on_disk"] >= before["on_disk"]


def test_compaction_leaves_files_below_the_delete_threshold(tmp_path):
    adapter = _upserted_table(tmp_path, compaction_delete_threshold=0.5)

    adapter.compact("messages")

    # 30 deleted rows of 1000 are below half: the big file keeps its deletes.
    assert _files(adapter, tmp_path / "datasets")["deletes"] == 1


def test_clean_up_deletes_replaced_files_and_keeps_every_snapshot(
    tmp_path, monkeypatch
):
    adapter = _upserted_table(tmp_path)
    query = "SELECT count(*) AS n, max(subject) AS last FROM messages"
    history = {
        snapshot.snapshot_id: adapter.query(
            query, snapshot_id=snapshot.snapshot_id
        ).rows
        for snapshot in adapter.list_snapshots()[2:]
    }
    adapter.compact("messages")
    compacted = _files(adapter, tmp_path / "datasets")

    # A SQLite catalog keeps the schedule time as text and compares it as
    # text: a grace reaching back to the day before (00:00-01:00 UTC) leaves
    # every file of today, so the test runs without one.
    monkeypatch.setattr(ducklake_module, "CLEANUP_GRACE", timedelta(0))
    dry = adapter.clean_up(dry_run=True)
    assert dry == {
        "dry_run": True,
        "retention_days": None,
        "snapshots_expired": 0,
        "files_deleted": compacted["scheduled"],
    }
    assert _files(adapter, tmp_path / "datasets") == compacted

    report = adapter.clean_up()

    cleaned = _files(adapter, tmp_path / "datasets")
    assert report["files_deleted"] == compacted["scheduled"] > 0
    assert cleaned["scheduled"] == 0
    assert cleaned["on_disk"] == compacted["on_disk"] - compacted["scheduled"]
    assert cleaned["snapshots"] == compacted["snapshots"]
    adapter._snapshot_connections.clear()
    for snapshot_id, rows in history.items():
        assert adapter.query(query, snapshot_id=snapshot_id).rows == rows


def test_clean_up_expires_snapshots_past_the_retention(tmp_path, monkeypatch):
    adapter = _upserted_table(tmp_path, snapshot_retention_days=0)
    adapter.compact("messages")
    rows = _contents(adapter)
    snapshots = _files(adapter, tmp_path / "datasets")["snapshots"]

    dry = adapter.clean_up(dry_run=True)
    assert dry["snapshots_expired"] == snapshots - 1
    assert _files(adapter, tmp_path / "datasets")["snapshots"] == snapshots

    monkeypatch.setattr(ducklake_module, "CLEANUP_GRACE", timedelta(0))
    report = adapter.clean_up()

    cleaned = _files(adapter, tmp_path / "datasets")
    assert report["retention_days"] == 0
    assert report["snapshots_expired"] == snapshots - 1
    assert cleaned["snapshots"] == 1
    assert cleaned["on_disk"] == 1 and cleaned["scheduled"] == 0
    assert _contents(adapter) == rows


def test_maintenance_options_are_checked(tmp_path):
    for options in (
        {"snapshot_retention_days": -1},
        {"compaction_delete_threshold": 2},
    ):
        with pytest.raises(ValueError):
            DatasetSecondaryAdapterDuckLake(
                catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
                data_path=str(tmp_path / "datasets"),
                **options,
            )


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("ABI_TEST_DUCKLAKE_POSTGRES") != "1",
    reason="set ABI_TEST_DUCKLAKE_POSTGRES=1 to run the PostgreSQL catalog test",
)
def test_postgres_catalog_clean_up_waits_out_the_grace(tmp_path, monkeypatch):
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer(
        "postgres:16-alpine",
        username="ducklake",
        password="ducklake",
        dbname="ducklake",
    ) as postgres:
        catalog = f"postgres:{postgres.get_connection_url(driver=None)}"
        data_path = tmp_path / "datasets"
        adapter = DatasetSecondaryAdapterDuckLake(
            catalog=catalog, data_path=str(data_path), data_inlining_row_limit=0
        )
        adapter.create(
            DatasetSpec(name="events", columns=(ColumnSpec(name="id", type="integer"),))
        )
        for _ in range(3):
            adapter.write("events", [{"id": n} for n in range(100)], mode="replace")
        for n in range(3):
            adapter.write("events", [{"id": 100 + n}])
        adapter.compact("events")
        scheduled = _files(adapter, data_path)["scheduled"]
        assert scheduled > 0

        # Files scheduled within the grace stay, for reads still using them.
        assert adapter.clean_up()["files_deleted"] == 0

        monkeypatch.setattr(ducklake_module, "CLEANUP_GRACE", timedelta(0))
        assert adapter.clean_up()["files_deleted"] == scheduled
        assert _files(adapter, data_path)["scheduled"] == 0
        assert adapter.query("SELECT count(*) AS n FROM events").rows == [{"n": 103}]


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM read_csv('{outside}')",
        "SELECT * FROM '{outside}'",
        "SELECT * FROM glob('{root}/*')",
        "ATTACH '{root}/other.duckdb' AS other",
        "COPY (SELECT 1) TO '{root}/written.csv'",
        "INSTALL httpfs",
        "SET enable_external_access = true",
        "SET allowed_directories = ['/']",
    ],
)
def test_reads_reach_no_file_outside_the_data_path(tmp_path, statement):
    """A read connection runs SQL a caller wrote: DuckDB itself keeps it to the
    catalog's data (finding B11 of #904), whatever the SQL allow-list misses."""
    import duckdb

    outside = tmp_path / "outside.csv"
    outside.write_text("secret\nvalue\n")
    adapter = _upserted_table(tmp_path)
    snapshot = adapter.list_snapshots()[-1].snapshot_id
    sql = statement.format(outside=outside, root=tmp_path)

    with pytest.raises(duckdb.Error):
        adapter.query(sql)
    with pytest.raises(duckdb.Error):
        adapter.query(sql, snapshot_id=snapshot)
    with pytest.raises(duckdb.Error), adapter.query_stream(sql) as stream:
        list(stream.rows)
    assert not (tmp_path / "written.csv").exists()
    # The catalog's own data is read as before, on the same connections.
    assert len(_contents(adapter)) == 1006
    assert (
        len(adapter.query("SELECT id FROM messages", snapshot_id=snapshot).rows) == 1006
    )


def _sized_adapter(tmp_path, inlining: int) -> DatasetSecondaryAdapterDuckLake:
    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
        data_path=str(tmp_path / "datasets"),
        data_inlining_row_limit=inlining,
    )
    adapter.create(
        DatasetSpec(
            name="events",
            namespace="acme",
            columns=(
                ColumnSpec(name="id", type="bigint"),
                ColumnSpec(name="label", type="string"),
            ),
            primary_key=("id",),
        )
    )
    return adapter


def _size(adapter: DatasetSecondaryAdapterDuckLake) -> int:
    (stats,) = adapter.stats(namespace="acme")
    return stats.size_bytes


def test_size_counts_live_data_and_delete_files(tmp_path):
    adapter = _sized_adapter(tmp_path, inlining=0)
    assert _size(adapter) == 0

    adapter.write(
        "events", [{"id": i, "label": "a" * 20} for i in range(200)], namespace="acme"
    )
    one_file = _size(adapter)
    adapter.write(
        "events", [{"id": i, "label": "b"} for i in range(200, 400)], namespace="acme"
    )
    two_files = _size(adapter)
    # An upsert deletes rows of a file: a delete file joins the data files.
    adapter.write("events", [{"id": 1, "label": "c"}], namespace="acme", mode="upsert")
    with_deletes = _size(adapter)
    metadata = f'"__ducklake_metadata_{CATALOG_ALIAS}"'
    live = adapter._read(
        lambda con: con.execute(
            f"SELECT (SELECT sum(file_size_bytes) FROM {metadata}.ducklake_data_file "  # nosec B608
            "WHERE end_snapshot IS NULL) + (SELECT sum(file_size_bytes) "
            f"FROM {metadata}.ducklake_delete_file WHERE end_snapshot IS NULL)"
        ).fetchone()[0]
    )

    assert 0 < one_file < two_files < with_deletes == live

    # Replacing ends every data file. DuckLake leaves the delete file on one of
    # them open: it is no longer live storage either.
    adapter.write("events", [], namespace="acme", mode="replace")
    open_deletes = adapter._read(
        lambda con: con.execute(
            f"SELECT count(*) FROM {metadata}.ducklake_delete_file "  # nosec B608
            "WHERE end_snapshot IS NULL"
        ).fetchone()[0]
    )
    assert open_deletes == 1
    assert _size(adapter) == 0


def test_size_leaves_out_rows_inlined_in_the_catalog(tmp_path):
    adapter = _sized_adapter(tmp_path, inlining=1000)
    adapter.write("events", [{"id": 1, "label": "a"}], namespace="acme")

    assert adapter.inlined_row_count("events", namespace="acme") == 1
    assert _size(adapter) == 0
    adapter.flush("events", namespace="acme")
    assert _size(adapter) > 0


def test_a_recreated_table_starts_a_new_history(tmp_path):
    adapter = _sized_adapter(tmp_path, inlining=0)
    adapter.write("events", [{"id": 1, "label": "a"}], namespace="acme")
    adapter.drop("events", namespace="acme")
    adapter.create(
        DatasetSpec(
            name="events",
            namespace="acme",
            columns=(ColumnSpec(name="id", type="bigint"),),
        )
    )

    history = adapter.history("events", namespace="acme")

    assert [item.snapshot_id for item in history] == [
        adapter.list_snapshots()[-1].snapshot_id
    ]
    (stats,) = adapter.stats(namespace="acme")
    assert stats.updated_at == history[-1].created_at
    assert stats.size_bytes == 0


# --- the dataset list, cached per snapshot (#1832) ---------------------------------


class _Clock:
    """The adapter's monotonic clock, moved by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _listing_adapter(
    tmp_path, *, seconds: float = 1.0, clock: _Clock | None = None
) -> DatasetSecondaryAdapterDuckLake:
    adapter = DatasetSecondaryAdapterDuckLake(
        catalog=f"sqlite:{tmp_path / 'catalog.sqlite'}",
        data_path=str(tmp_path / "data"),
        retry_base_delay_seconds=0.01,
        list_cache_seconds=seconds,
    )
    adapter._clock = clock or _Clock()
    return adapter


def _ids_spec(name: str, namespace: str = "default", column: str = "id"):
    return DatasetSpec(
        name=name,
        namespace=namespace,
        columns=(ColumnSpec(name=column, type="string"),),
    )


def _names(infos) -> list[tuple[str, str]]:
    return [(info.namespace, info.name) for info in infos]


def _count_reads(adapter, monkeypatch) -> list[int]:
    """Every catalog read the adapter makes, one entry each."""
    reads: list[int] = []
    real_read = adapter._read

    def counting(operation):
        reads.append(1)
        return real_read(operation)

    monkeypatch.setattr(adapter, "_read", counting)
    return reads


def test_two_lists_within_the_bound_read_the_catalog_once(tmp_path, monkeypatch):
    adapter = _listing_adapter(tmp_path)
    adapter.create(_ids_spec("a"))
    reads = _count_reads(adapter, monkeypatch)

    first = adapter.list()
    after_first = len(reads)
    second = adapter.list()

    assert after_first >= 1
    assert len(reads) == after_first  # the second list read nothing
    assert second == first
    assert _names(second) == [("default", "a")]


def test_an_unchanged_snapshot_is_not_listed_again_after_the_bound(
    tmp_path, monkeypatch
):
    """Past the bound the snapshot is read again; the listing only when it moved."""
    clock = _Clock()
    adapter = _listing_adapter(tmp_path, clock=clock)
    adapter.create(_ids_spec("a"))
    adapter.list()
    listed: list[int] = []
    real_list_at = adapter._list_at
    monkeypatch.setattr(
        adapter,
        "_list_at",
        lambda *args: listed.append(1) or real_list_at(*args),
    )
    reads = _count_reads(adapter, monkeypatch)

    clock.now += 1.5
    assert _names(adapter.list()) == [("default", "a")]

    assert len(reads) == 1  # the snapshot only
    assert listed == []


def test_without_a_bound_every_list_reads_the_snapshot(tmp_path, monkeypatch):
    adapter = _listing_adapter(tmp_path, seconds=0)
    adapter.create(_ids_spec("a"))
    adapter.list()
    reads = _count_reads(adapter, monkeypatch)

    adapter.list()
    adapter.list()

    assert len(reads) == 2


def test_a_write_through_the_adapter_is_listed_at_once(tmp_path):
    """The clock never moves: every change below shows through invalidation."""
    adapter = _listing_adapter(tmp_path)
    assert adapter.list() == []

    created = adapter.create(_ids_spec("a"))
    assert _names(adapter.list()) == [("default", "a")]
    assert adapter.list()[0].snapshot_id == created.snapshot_id

    written = adapter.write("a", [{"id": "1"}])
    assert [i.snapshot_id for i in adapter.list()] == [written.snapshot_id]

    streamed = adapter.write_stream("a", iter([{"id": "2"}]))
    assert [i.snapshot_id for i in adapter.list()] == [streamed.snapshot_id]

    adapter.create(_ids_spec("b", namespace="other"))
    assert _names(adapter.list()) == [("default", "a"), ("other", "b")]

    adapter.compact("a")
    adapter.flush("a")
    assert adapter.list()[0].snapshot_id == adapter.list_snapshots()[-1].snapshot_id

    adapter.drop("a")
    assert _names(adapter.list()) == [("other", "b")]


def test_sql_that_changes_a_dataset_is_listed_at_once(tmp_path):
    """``query`` runs any SQL the engine's maintenance sends (QueryUnchecked)."""
    adapter = _listing_adapter(tmp_path)
    adapter.create(_ids_spec("a"))
    adapter.create(_ids_spec("b"))
    assert _names(adapter.list()) == [("default", "a"), ("default", "b")]

    adapter.query("DROP TABLE b")
    assert _names(adapter.list()) == [("default", "a")]

    comment = ducklake_module.SPEC_COMMENT_PREFIX + _ids_spec("c").model_dump_json()
    with adapter.query_stream(
        f"ALTER TABLE a RENAME TO c; COMMENT ON TABLE c IS '{comment}'"
    ) as stream:
        list(stream.rows)
    assert _names(adapter.list()) == [("default", "c")]


def test_a_select_leaves_the_snapshot_cached(tmp_path, monkeypatch):
    adapter = _listing_adapter(tmp_path)
    adapter.create(_ids_spec("a"))
    adapter.list()
    adapter.query("SELECT count(*) FROM a")
    with adapter.query_stream("SELECT * FROM a") as stream:
        list(stream.rows)
    reads = _count_reads(adapter, monkeypatch)

    adapter.list()

    assert reads == []


def test_a_snapshot_from_another_writer_is_listed_after_the_bound(tmp_path):
    clock = _Clock()
    reader = _listing_adapter(tmp_path, clock=clock)
    writer = _listing_adapter(tmp_path)
    writer.create(_ids_spec("kept"))
    writer.create(_ids_spec("dropped"))
    assert _names(reader.list()) == [("default", "dropped"), ("default", "kept")]

    writer.drop("dropped")
    writer.create(_ids_spec("new", namespace="other"))
    clock.now += 0.5
    assert _names(reader.list()) == [("default", "dropped"), ("default", "kept")]

    clock.now += 0.5
    listed = reader.list()
    assert _names(listed) == [("default", "kept"), ("other", "new")]
    assert {i.snapshot_id for i in listed} == {writer.list_snapshots()[-1].snapshot_id}


def test_a_dataset_dropped_in_a_new_snapshot_disappears(tmp_path):
    adapter = _listing_adapter(tmp_path)
    adapter.create(_ids_spec("a", namespace="ns"))
    adapter.create(_ids_spec("b", namespace="ns"))
    assert _names(adapter.list(namespace="ns")) == [("ns", "a"), ("ns", "b")]
    assert len(adapter.list()) == 2

    adapter.drop("a", namespace="ns")

    assert _names(adapter.list(namespace="ns")) == [("ns", "b")]
    assert _names(adapter.list()) == [("ns", "b")]


def test_a_recreated_dataset_is_listed_with_its_new_spec(tmp_path):
    adapter = _listing_adapter(tmp_path)
    adapter.create(_ids_spec("a"))
    assert [c.name for c in adapter.list()[0].columns] == ["id"]

    adapter.drop("a")
    adapter.create(_ids_spec("a", column="label"))

    assert [c.name for c in adapter.list()[0].columns] == ["label"]


def test_the_namespace_filter_is_kept(tmp_path):
    adapter = _listing_adapter(tmp_path)
    for namespace, name in (("x", "b"), ("x", "a"), ("y", "c")):
        adapter.create(_ids_spec(name, namespace=namespace))

    for _ in range(2):  # cold, then cached
        assert _names(adapter.list()) == [("x", "a"), ("x", "b"), ("y", "c")]
        assert _names(adapter.list(namespace="x")) == [("x", "a"), ("x", "b")]
        assert _names(adapter.list(namespace="y")) == [("y", "c")]
        assert adapter.list(namespace="missing") == []


def test_the_cache_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(ducklake_module, "LIST_CACHE_ENTRIES", 2)
    monkeypatch.setattr(ducklake_module, "SPEC_CACHE_ENTRIES", 3)
    adapter = _listing_adapter(tmp_path)
    for index in range(5):
        adapter.create(_ids_spec("t", namespace=f"n{index}"))

    for _ in range(2):
        for index in range(5):
            assert _names(adapter.list(namespace=f"n{index}")) == [(f"n{index}", "t")]
        assert len(adapter.list()) == 5

    assert len(adapter._listings) <= 2
    assert len(adapter._specs) <= 3


def test_a_new_snapshot_retires_the_older_listings(tmp_path):
    adapter = _listing_adapter(tmp_path)
    adapter.create(_ids_spec("a", namespace="x"))
    adapter.list()
    adapter.list(namespace="x")

    adapter.create(_ids_spec("b", namespace="y"))
    adapter.list(namespace="y")

    current = adapter.list_snapshots()[-1].snapshot_id
    assert {snapshot for _, snapshot in adapter._listings} == {current}


def test_each_spec_is_parsed_once_per_comment(tmp_path, monkeypatch):
    adapter = _listing_adapter(tmp_path)
    for name in ("a", "b", "c"):
        adapter.create(_ids_spec(name))
    parsed: list[str] = []
    real_parse = adapter._spec_from_comment
    monkeypatch.setattr(
        adapter,
        "_spec_from_comment",
        lambda comment: parsed.append(comment) or real_parse(comment),
    )

    adapter.list()
    assert len(parsed) == 3
    adapter.write("a", [{"id": "1"}])  # a new snapshot, the same comments
    adapter.list()
    adapter.list(namespace="default")
    adapter.describe("b")

    assert len(parsed) == 3


def test_callers_cannot_change_the_cached_list(tmp_path):
    adapter = _listing_adapter(tmp_path)
    adapter.create(_ids_spec("a"))
    listed = adapter.list()

    listed.clear()
    listed.append("junk")
    again = adapter.list()
    with pytest.raises(Exception):
        again[0].name = "changed"  # frozen

    assert _names(adapter.list()) == [("default", "a")]


def test_concurrent_lists_read_the_catalog_once(tmp_path, monkeypatch):
    """NATS handlers list from many threads: one read per key, shared."""
    import threading
    import time

    adapter = _listing_adapter(tmp_path)
    adapter.create(_ids_spec("a"))
    listed: list[int] = []
    snapshots: list[int] = []
    real_list_at, real_snapshot = adapter._list_at, adapter._current_snapshot

    def slow_list_at(*args):
        listed.append(1)
        time.sleep(0.2)
        return real_list_at(*args)

    def slow_snapshot(con):
        snapshots.append(1)
        time.sleep(0.2)
        return real_snapshot(con)

    monkeypatch.setattr(adapter, "_list_at", slow_list_at)
    monkeypatch.setattr(adapter, "_current_snapshot", slow_snapshot)
    start = threading.Barrier(16)

    def list_after_start(_: int):
        start.wait()
        return _names(adapter.list())

    with ThreadPoolExecutor(max_workers=16) as executor:
        results = list(executor.map(list_after_start, range(16)))

    assert results == [[("default", "a")]] * 16
    assert listed == [1]
    assert snapshots == [1]


def test_a_failed_read_reaches_every_waiting_caller_and_is_not_cached(
    tmp_path, monkeypatch
):
    adapter = _listing_adapter(tmp_path)
    adapter.create(_ids_spec("a"))
    real_list_at = adapter._list_at
    monkeypatch.setattr(
        adapter, "_list_at", lambda *args: (_ for _ in ()).throw(RuntimeError("down"))
    )
    with pytest.raises(RuntimeError, match="down"):
        adapter.list()

    monkeypatch.setattr(adapter, "_list_at", real_list_at)
    assert _names(adapter.list()) == [("default", "a")]


def test_a_write_during_the_snapshot_read_is_not_hidden(tmp_path, monkeypatch):
    """A snapshot read that began before a write must not be kept as fresh."""
    adapter = _listing_adapter(tmp_path)
    adapter.create(_ids_spec("a"))
    real_snapshot = adapter._current_snapshot
    old = adapter._read(real_snapshot)
    # Committed by another adapter: ``adapter`` is told by the read below.
    _listing_adapter(tmp_path).create(_ids_spec("b"))

    def write_meanwhile(con):
        adapter._listing_changed()  # as a write through ``adapter`` would
        return old  # the snapshot from before that write

    monkeypatch.setattr(adapter, "_current_snapshot", write_meanwhile)
    assert _names(adapter.list()) == [("default", "a")]  # read before the write

    monkeypatch.setattr(adapter, "_current_snapshot", real_snapshot)
    assert _names(adapter.list()) == [("default", "a"), ("default", "b")]


def test_the_list_cache_bound_is_checked(tmp_path):
    with pytest.raises(ValueError, match="list_cache_seconds"):
        _listing_adapter(tmp_path, seconds=-1)
