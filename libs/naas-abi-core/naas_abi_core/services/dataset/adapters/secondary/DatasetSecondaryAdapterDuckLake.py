"""DuckLake adapter for versioned, SQL-queryable datasets."""

from __future__ import annotations

import builtins
import json
import logging
import random
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path
from typing import IO, Any, TypeVar

from naas_abi_core.services.dataset.DatasetPort import (
    DatasetAlreadyExistsError,
    DatasetInfo,
    DatasetNotFoundError,
    DatasetSchemaError,
    DatasetSnapshotConflictError,
    DatasetSnapshotInfo,
    DatasetSnapshotNotFoundError,
    DatasetSpec,
    DatasetStats,
    IDatasetPort,
    QueryResult,
    RowStream,
    WriteMode,
)
from naas_abi_core.services.dataset.DatasetValues import (
    is_finite,
    row_value,
    timestamp_value,
)

CATALOG_ALIAS = "abi_datasets"
S3_SECRET_NAME = "abi_datasets_store"
SPEC_COMMENT_PREFIX = "abi.dataset-spec:"
S3_DATA_PATH_SCHEMES = (
    "s3://",
    "s3a://",
)

DUCKDB_TYPES = {
    "string": "VARCHAR",
    "integer": "INTEGER",
    "bigint": "BIGINT",
    "double": "DOUBLE",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "timestamp": "TIMESTAMP",
    "json": "JSON",
}

# Kinds of ``ducklake_snapshot_changes`` entries that rewrite a table's files
# without changing its rows: not a change in ``history`` or ``stats``.
MAINTENANCE_CHANGES = (
    "inline_flush",
    "rewrite_delete",
    "merge_adjacent",
    "compacted_table",
)

_T = TypeVar("_T")
# The dataset list is cached per (namespace or all, snapshot): at most this
# many entries, all of the newest snapshot listed (``_store_listing``).
LIST_CACHE_ENTRIES = 256
# Parsed specs, by their comment text: a table whose comment did not change
# keeps its spec from one snapshot to the next.
SPEC_CACHE_ENTRIES = 4096
# Statement kinds ``query`` runs without changing the catalog; any other kind
# (DDL, DML, CALL, ...) makes the next ``list`` read the snapshot again.
_READ_ONLY_STATEMENTS = ("SELECT", "EXPLAIN")
# Files no snapshot needs any more are deleted once scheduled for this long, so
# a read that started on a snapshot just expired can finish.
CLEANUP_GRACE = timedelta(hours=1)
FETCH_ROWS = 1000  # rows per fetch when streaming a query result
STAGE_ROWS = 10_000  # rows validated and staged at a time by write_stream
logger = logging.getLogger(__name__)


def _is_s3_data_path(path: str) -> bool:
    return path.lower().startswith(S3_DATA_PATH_SCHEMES)


def _sql_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


@dataclass(frozen=True)
class _S3Settings:
    """Credentials and endpoint for the object store behind ``data_path``.

    MinIO and other S3-compatible stores need the endpoint, path-style URLs and
    plain HTTP; none of those are DuckDB defaults, so each is explicit here.
    """

    endpoint: str = ""
    access_key_id: str = ""
    secret_access_key: str = ""
    region: str = ""
    url_style: str = ""
    use_ssl: bool | None = None

    def __post_init__(self) -> None:
        endpoint = self.endpoint.strip().lower()
        has_http_scheme = endpoint.startswith(("http://", "https://"))
        if "://" in endpoint and not has_http_scheme:
            raise ValueError("s3_endpoint scheme must be http:// or https://")
        if endpoint and not has_http_scheme and self.use_ssl is None:
            raise ValueError(
                "s3_endpoint must include an http:// or https:// scheme or set "
                "s3_use_ssl explicitly"
            )

    @property
    def configured(self) -> bool:
        return bool(self.endpoint or self.access_key_id or self.secret_access_key)

    def sql(self) -> str:
        parts = ["TYPE s3"]
        if self.access_key_id:
            parts.append(f"KEY_ID {_sql_literal(self.access_key_id)}")
        if self.secret_access_key:
            parts.append(f"SECRET {_sql_literal(self.secret_access_key)}")
        if self.endpoint:
            endpoint = self.endpoint.strip()
            use_ssl = self.use_ssl
            for scheme, ssl in (("https://", True), ("http://", False)):
                if endpoint.lower().startswith(scheme):
                    endpoint = endpoint[len(scheme) :]
                    use_ssl = ssl if use_ssl is None else use_ssl
                    break
            parts.append(f"ENDPOINT {_sql_literal(endpoint.rstrip('/'))}")
            # A custom endpoint is almost never virtual-hosted; MinIO is not.
            parts.append(f"URL_STYLE {_sql_literal(self.url_style or 'path')}")
            parts.append(f"USE_SSL {'true' if (use_ssl is not False) else 'false'}")
        elif self.url_style:
            parts.append(f"URL_STYLE {_sql_literal(self.url_style)}")
        parts.append(f"REGION {_sql_literal(self.region or 'us-east-1')}")
        return ", ".join(parts)


class _CatalogLock:
    """Readers-writer lock for a SQLite DuckLake catalog.

    Reads may overlap each other, a write runs alone: when a read overlapped a
    write, DuckDB's SQLite layer could keep a lock for good, and every later
    read in the process failed with "database is locked". Reentrant: a thread
    may nest reads, nest writes, and read inside its own write; asking to
    write while reading raises instead of deadlocking. query_stream holds the
    lock only while it spools, never while its caller reads.
    PostgreSQL catalogs handle concurrency themselves (``_NoCatalogLock``).
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._readers = 0
        self._writer: int | None = None
        self._writer_depth = 0
        self._waiting_writers = 0
        self._local = threading.local()

    @contextmanager
    def shared(self) -> Iterator[None]:
        depth = getattr(self._local, "depth", 0)
        if depth or self._writer == threading.get_ident():
            self._local.depth = depth + 1
            try:
                yield
            finally:
                self._local.depth = depth
            return
        with self._condition:
            while self._writer is not None or self._waiting_writers:
                self._condition.wait()
            self._readers += 1
        self._local.depth = 1
        try:
            yield
        finally:
            self._local.depth = 0
            with self._condition:
                self._readers -= 1
                if not self._readers:
                    self._condition.notify_all()

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        me = threading.get_ident()
        with self._condition:
            if self._writer == me:
                self._writer_depth += 1
            else:
                if getattr(self._local, "depth", 0):
                    raise RuntimeError(
                        "Cannot write to a SQLite DuckLake catalog while this "
                        "thread is reading it"
                    )
                self._waiting_writers += 1
                try:
                    while self._writer is not None or self._readers:
                        self._condition.wait()
                finally:
                    self._waiting_writers -= 1
                self._writer, self._writer_depth = me, 1
        try:
            yield
        finally:
            with self._condition:
                self._writer_depth -= 1
                if not self._writer_depth:
                    self._writer = None
                    self._condition.notify_all()


class _NoCatalogLock:
    @contextmanager
    def shared(self) -> Iterator[None]:
        yield

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        yield


class DatasetSecondaryAdapterDuckLake(IDatasetPort):
    """Store datasets in one DuckLake catalog and data warehouse.

    Writes use a fresh DuckDB connection per attempt. A commit that loses the
    race for the next snapshot to a commit that changed other data is retried
    by DuckLake itself, up to ``commit_retries`` times: only the commit is
    redone. Conflicts it cannot resolve (both changed the same table) replay
    the complete transaction against fresh state, up to ``max_retries`` times,
    using bounded exponential backoff with jitter.

    Reads (describe/list/query/list_snapshots) have no transaction to retry, so
    they instead share one lazily-created, kept-open connection: LOAD-ing the
    ducklake/httpfs extensions and ATTACH-ing the catalog is most of a read's
    cost, and a long-held ATTACH sees commits from other connections without
    re-attaching. Each call still gets its own cursor off that connection, so
    concurrent reads are independent and one call's error can't poison another's.
    Pinned queries reuse a bounded cache of snapshot-specific connections,
    since SNAPSHOT_VERSION is fixed at ATTACH time. Each query validates that
    its snapshot still exists and uses an independent cursor.

    ``list`` is cached per process (``_listing_snapshot``, ``_listed``): the
    datasets at a snapshot never change, so the answer is kept per
    ``(namespace or all, snapshot_id)``, and each spec is parsed once per
    comment text. The current snapshot is read again at most every
    ``list_cache_seconds`` (default 1 s; 0 reads it on every call), and at
    once after a write through this adapter. A list therefore shows every
    commit made through this adapter before the call, and another writer's
    commit (another process, another adapter) at most ``list_cache_seconds``
    plus one snapshot read after it. The IAM filter is the service's, on
    every call.
    """

    def __init__(
        self,
        catalog: str,
        data_path: str,
        *,
        max_retries: int = 10,
        commit_retries: int = 10,
        compaction_delete_threshold: float = 0.0,
        snapshot_retention_days: float | None = None,
        data_inlining_row_limit: int = 1000,
        retry_base_delay_seconds: float = 0.05,
        retry_max_delay_seconds: float = 1.0,
        s3_endpoint: str = "",
        s3_access_key_id: str = "",
        s3_secret_access_key: str = "",
        s3_region: str = "",
        s3_url_style: str = "",
        s3_use_ssl: bool | None = None,
        list_cache_seconds: float = 1.0,
    ) -> None:
        if list_cache_seconds < 0:
            raise ValueError("list_cache_seconds must be non-negative")
        if data_inlining_row_limit < 0:
            raise ValueError("data_inlining_row_limit must be non-negative")
        self._data_inlining_row_limit = data_inlining_row_limit
        if max_retries < 0:
            raise ValueError("max_retries must be greater than or equal to zero")
        if commit_retries < 0:
            raise ValueError("commit_retries must be greater than or equal to zero")
        if not 0 <= compaction_delete_threshold <= 1:
            raise ValueError("compaction_delete_threshold must be between 0 and 1")
        if snapshot_retention_days is not None and snapshot_retention_days < 0:
            raise ValueError("snapshot_retention_days must be non-negative")
        if retry_base_delay_seconds < 0:
            raise ValueError("retry_base_delay_seconds must be non-negative")
        if retry_max_delay_seconds < retry_base_delay_seconds:
            raise ValueError(
                "retry_max_delay_seconds must be greater than or equal to "
                "retry_base_delay_seconds"
            )

        self._catalog = catalog
        self._data_path = data_path.rstrip("/") + "/"
        if "://" in self._data_path and not _is_s3_data_path(self._data_path):
            scheme = self._data_path.split("://", 1)[0]
            raise ValueError(
                f"Unsupported dataset data_path scheme {scheme!r}; "
                "supported object-store schemes are s3:// and s3a://"
            )
        self._s3 = _S3Settings(
            endpoint=s3_endpoint,
            access_key_id=s3_access_key_id,
            secret_access_key=s3_secret_access_key,
            region=s3_region,
            url_style=s3_url_style,
            use_ssl=s3_use_ssl,
        )
        if self._s3.configured and not _is_s3_data_path(self._data_path):
            raise ValueError(
                "S3 settings were given for a data_path that is not an object store URI: "
                f"{self._data_path!r}"
            )
        self._max_retries = max_retries
        self._commit_retries = commit_retries
        self._compaction_delete_threshold = compaction_delete_threshold
        self.snapshot_retention = (
            None
            if snapshot_retention_days is None
            else timedelta(days=snapshot_retention_days)
        )
        self._retry_base_delay_seconds = retry_base_delay_seconds
        self._retry_max_delay_seconds = retry_max_delay_seconds
        self._catalog_lock = (
            _CatalogLock() if self._catalog.startswith("sqlite:") else _NoCatalogLock()
        )
        self._read_connection: Any | None = None
        self._read_connection_lock = threading.Lock()
        self._snapshot_connections: OrderedDict[int, tuple[float, Any]] = OrderedDict()
        self._snapshot_connection_lock = threading.Lock()
        # The dataset list cache (``list``). One lock guards all of it and is
        # never held during a catalog read; a read in flight is shared by the
        # callers that need it (``_single_flight``).
        self._list_cache_seconds = list_cache_seconds
        self._clock: Callable[[], float] = time.monotonic
        self._listing_lock = threading.Lock()
        self._listing_epoch = 0  # moved by every write (``_listing_changed``)
        self._listing_snapshot_id: int | None = None
        self._listing_snapshot_read_at = 0.0
        self._snapshot_flights: dict[Hashable, Future[Any]] = {}
        self._listing_flights: dict[Hashable, Future[Any]] = {}
        self._listings: OrderedDict[tuple[str | None, int], tuple[DatasetInfo, ...]]
        self._listings = OrderedDict()
        self._listings_snapshot: int | None = None
        self._specs: OrderedDict[str, DatasetSpec] = OrderedDict()
        self._prepare_local_paths()

    def create(self, spec: DatasetSpec) -> DatasetInfo:
        def operation(con: Any) -> DatasetSpec:
            if self._table_exists(con, spec.namespace, spec.name):
                raise DatasetAlreadyExistsError(spec.name, spec.namespace)

            con.execute(
                f"CREATE SCHEMA IF NOT EXISTS {self._qualified_schema(spec.namespace)}"
            )
            fields = ", ".join(
                f"{self._ident(column.name)} {DUCKDB_TYPES[column.type]}"
                for column in spec.columns
            )
            con.execute(
                f"CREATE TABLE {self._qualified_table(spec.namespace, spec.name)} "
                f"({fields})"
            )
            if spec.partitions:
                expressions = ", ".join(
                    self._partition_expression(partition.column, partition.transform)
                    for partition in spec.partitions
                )
                con.execute(
                    f"ALTER TABLE {self._qualified_table(spec.namespace, spec.name)} "
                    f"SET PARTITIONED BY ({expressions})"
                )
            comment = SPEC_COMMENT_PREFIX + json.dumps(
                spec.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
            )
            con.execute(
                f"COMMENT ON TABLE {self._qualified_table(spec.namespace, spec.name)} "
                f"IS {self._sql_string(comment)}"
            )
            return spec

        try:
            created, snapshot_id = self._write_transaction(operation)
        except DatasetAlreadyExistsError:
            raise
        except Exception as exc:
            if "already exists" in str(exc).lower():
                raise DatasetAlreadyExistsError(spec.name, spec.namespace) from exc
            raise
        return self._to_info(created, snapshot_id)

    def describe(self, name: str, *, namespace: str = "default") -> DatasetInfo:
        def read(con: Any) -> DatasetInfo:
            snapshot_id = self._current_snapshot(con)
            spec = self._read_spec(con, namespace, name)
            return self._to_info(spec, snapshot_id)

        return self._read(read)

    def list(self, *, namespace: str | None = None) -> list[DatasetInfo]:
        """The datasets at the current snapshot, from the cache when it holds
        that snapshot's list (class docstring: the staleness bound). A new
        list each call, of frozen ``DatasetInfo``: a caller cannot change
        what the next one gets."""
        snapshot_id = self._listing_snapshot()
        return builtins.list(self._listed(namespace, snapshot_id))

    def _listing_snapshot(self) -> int:
        """The snapshot ``list`` answers for: the one read less than
        ``list_cache_seconds`` ago, else a new read. A read that a write
        overlapped is used by its callers but not kept (``_listing_epoch``)."""

        def cached() -> int | None:
            if (
                self._listing_snapshot_id is not None
                and self._clock() - self._listing_snapshot_read_at
                < self._list_cache_seconds
            ):
                return self._listing_snapshot_id
            return None

        def store(snapshot_id: int, epoch: int, started: float) -> None:
            if epoch == self._listing_epoch:
                self._listing_snapshot_id = snapshot_id
                self._listing_snapshot_read_at = started

        return self._single_flight(
            self._snapshot_flights,
            "current",
            cached,
            lambda: self._read(self._current_snapshot),
            store,
        )

    def _listed(
        self, namespace: str | None, snapshot_id: int
    ) -> tuple[DatasetInfo, ...]:
        key = (namespace, snapshot_id)

        def cached() -> tuple[DatasetInfo, ...] | None:
            listing = self._listings.get(key)
            if listing is not None:
                self._listings.move_to_end(key)
            return listing

        def store(listing: tuple[DatasetInfo, ...], epoch: int, started: float) -> None:
            self._store_listing(key, listing)

        return self._single_flight(
            self._listing_flights,
            key,
            cached,
            lambda: self._read(lambda con: self._list_at(con, namespace, snapshot_id)),
            store,
        )

    def _store_listing(
        self, key: tuple[str | None, int], listing: tuple[DatasetInfo, ...]
    ) -> None:
        """Keep ``listing`` unless a newer snapshot is listed already; a newer
        snapshot retires the older lists. Under ``_listing_lock``."""
        snapshot_id = key[1]
        newest = self._listings_snapshot
        if newest is not None and snapshot_id < newest:
            return
        if newest is None or snapshot_id > newest:
            self._listings.clear()
            self._listings_snapshot = snapshot_id
        self._listings[key] = listing
        self._listings.move_to_end(key)
        while len(self._listings) > LIST_CACHE_ENTRIES:
            self._listings.popitem(last=False)

    def _single_flight(
        self,
        flights: dict[Hashable, Future[Any]],
        key: Hashable,
        cached: Callable[[], _T | None],
        load: Callable[[], _T],
        store: Callable[[_T, int, float], None],
    ) -> _T:
        """``cached()`` when it holds a value, else ``load()`` once for every
        caller that asks for ``key`` while it runs, then ``store`` it with the
        write epoch and the clock from before the load. The lock is held to
        look and to store, never during ``load``."""
        with self._listing_lock:
            value = cached()
            if value is not None:
                return value
            flight = flights.get(key)
            leader = flight is None
            if flight is None:
                flight = flights[key] = Future()
            epoch, started = self._listing_epoch, self._clock()
        if not leader:
            return flight.result()
        try:
            value = load()
        except BaseException as exc:
            with self._listing_lock:
                if flights.get(key) is flight:
                    del flights[key]
            flight.set_exception(exc)
            raise
        with self._listing_lock:
            if flights.get(key) is flight:
                del flights[key]
            store(value, epoch, started)
        flight.set_result(value)
        return value

    def _listing_changed(self) -> None:
        """A write through this adapter: the next ``list`` reads the snapshot
        again, and a snapshot read already running is not kept."""
        with self._listing_lock:
            self._listing_epoch += 1
            self._listing_snapshot_id = None
            self._snapshot_flights.clear()

    def _list_at(
        self, con: Any, namespace: str | None, snapshot_id: int
    ) -> tuple[DatasetInfo, ...]:
        """The datasets at ``snapshot_id``, from the metadata catalog.

        Not ``duckdb_tables()``, which lists every table in the lake, seconds
        a call past a few hundred. Each row is bounded by the snapshot, as
        DuckLake reads one (valid from ``begin_snapshot``, until
        ``end_snapshot``): a commit landing after the snapshot was read does
        not show, so the list is exactly that snapshot's and may be cached
        under it. A read on its own cursor (``_read``), outside any write
        transaction.
        """
        metadata = self._ident(f"__ducklake_metadata_{CATALOG_ALIAS}")

        def live(alias: str) -> str:
            return (
                f"{alias}.begin_snapshot <= $snapshot AND "
                f"({alias}.end_snapshot IS NULL OR {alias}.end_snapshot > $snapshot)"
            )

        sql = (
            "SELECT s.schema_name, t.table_name, g.value "
            f"FROM {metadata}.ducklake_table t "  # nosec B608
            f"JOIN {metadata}.ducklake_schema s ON t.schema_id = s.schema_id "
            f"AND {live('s')} "
            f"JOIN {metadata}.ducklake_tag g ON g.object_id = t.table_id "
            f"AND g.key = 'comment' AND {live('g')} "
            f"WHERE {live('t')} AND g.value LIKE $prefix"
        )
        parameters: dict[str, Any] = {
            "snapshot": snapshot_id,
            "prefix": SPEC_COMMENT_PREFIX + "%",
        }
        if namespace is not None:
            sql += " AND s.schema_name = $namespace"
            parameters["namespace"] = namespace
        sql += " ORDER BY s.schema_name, t.table_name"
        comments = [
            comment for _, _, comment in con.execute(sql, parameters).fetchall()
        ]
        return tuple(
            self._to_info(spec, snapshot_id) for spec in self._parsed_specs(comments)
        )

    def _parsed_specs(self, comments: builtins.list[str]) -> builtins.list[DatasetSpec]:
        """The spec of each comment, parsed once per distinct text (bounded
        by ``SPEC_CACHE_ENTRIES``). Parsing runs outside the lock."""
        with self._listing_lock:
            known = {
                comment: self._specs[comment]
                for comment in comments
                if comment in self._specs
            }
            for comment in known:
                self._specs.move_to_end(comment)
        parsed = {
            comment: self._spec_from_comment(comment)
            for comment in dict.fromkeys(comments)
            if comment not in known
        }
        if parsed:
            with self._listing_lock:
                for comment, spec in parsed.items():
                    self._specs[comment] = spec
                    self._specs.move_to_end(comment)
                while len(self._specs) > SPEC_CACHE_ENTRIES:
                    self._specs.popitem(last=False)
        return [
            known[comment] if comment in known else parsed[comment]
            for comment in comments
        ]

    def write(
        self,
        name: str,
        rows: builtins.list[dict[str, Any]],
        *,
        namespace: str = "default",
        mode: WriteMode = "append",
        snapshot_id: int | None = None,
        timeout_seconds: float | None = None,  # in process: runs to completion
    ) -> DatasetInfo:
        def operation(con: Any) -> DatasetSpec:
            current_snapshot = self._current_snapshot(con)
            if snapshot_id is not None and snapshot_id != current_snapshot:
                raise DatasetSnapshotConflictError(snapshot_id, current_snapshot)

            spec = self._load_spec(con, namespace, name)
            normalized_rows = self._normalize_rows(spec, rows)
            if mode == "upsert":
                self._validate_upsert_keys(spec, normalized_rows)
            if not normalized_rows:
                if mode == "replace":
                    target = self._qualified_table(namespace, name)
                    con.execute(f"DELETE FROM {target}")  # nosec B608
                elif mode not in ("append", "upsert"):
                    raise ValueError(f"Unknown dataset write mode: {mode}")
                return spec

            self._create_incoming_table(con, spec)
            self._insert_incoming_rows(con, spec, normalized_rows)
            target = self._qualified_table(namespace, name)
            columns = ", ".join(self._ident(column.name) for column in spec.columns)

            if mode == "replace":
                con.execute(f"DELETE FROM {target}")  # nosec B608
                con.execute(
                    f"INSERT INTO {target} ({columns}) "  # nosec B608
                    f"SELECT {columns} FROM incoming"
                )
            elif mode == "append":
                con.execute(
                    f"INSERT INTO {target} ({columns}) "  # nosec B608
                    f"SELECT {columns} FROM incoming"
                )
            elif mode == "upsert":
                self._merge_rows(con, spec)
            else:  # pragma: no cover - WriteMode validation protects typed callers
                raise ValueError(f"Unknown dataset write mode: {mode}")
            return spec

        spec, committed_snapshot = self._write_transaction(operation)
        return self._to_info(spec, committed_snapshot)

    def write_stream(
        self,
        name: str,
        rows: Iterable[dict[str, Any]],
        *,
        namespace: str = "default",
        mode: WriteMode = "append",
        snapshot_id: int | None = None,
        timeout_seconds: float | None = None,  # in process: runs to completion
    ) -> DatasetInfo:
        """Validate and stage the rows ``STAGE_ROWS`` at a time into a local
        Parquet file, then commit them in one transaction, whose retries
        replay the file: the iterator is read once."""
        if mode not in ("append", "replace", "upsert"):
            raise ValueError(f"Unknown dataset write mode: {mode}")
        staged_spec = self._read(lambda con: self._load_spec(con, namespace, name))
        if mode == "upsert" and not staged_spec.primary_key:
            raise DatasetSchemaError(
                f"Dataset {namespace}.{name} has no primary key for upsert"
            )
        with tempfile.TemporaryDirectory(prefix="abi-dataset-write-") as directory:
            staged = self._stage_rows(staged_spec, rows, Path(directory), mode)

            def operation(con: Any) -> DatasetSpec:
                current_snapshot = self._current_snapshot(con)
                if snapshot_id is not None and snapshot_id != current_snapshot:
                    raise DatasetSnapshotConflictError(snapshot_id, current_snapshot)
                spec = self._load_spec(con, namespace, name)
                if spec.columns != staged_spec.columns:
                    raise DatasetSchemaError(
                        f"Dataset {namespace}.{name} changed during the write"
                    )
                target = self._qualified_table(namespace, name)
                if mode == "replace":
                    con.execute(f"DELETE FROM {target}")  # nosec B608
                if staged is None:
                    return spec
                columns = ", ".join(self._ident(column.name) for column in spec.columns)
                source = (
                    f"(SELECT {columns} FROM read_parquet("  # nosec B608
                    f"{self._sql_string(staged)}))"
                )
                if mode == "upsert":
                    self._merge_rows(con, spec, source)
                else:
                    con.execute(
                        f"INSERT INTO {target} ({columns}) "  # nosec B608
                        f"SELECT {columns} FROM {source}"
                    )
                return spec

            spec, committed_snapshot = self._write_transaction(operation)
        return self._to_info(spec, committed_snapshot)

    def _stage_rows(
        self,
        spec: DatasetSpec,
        rows: Iterable[dict[str, Any]],
        directory: Path,
        mode: WriteMode,
    ) -> str | None:
        """The Parquet file holding ``rows`` in order, ``None`` when empty.

        Rows are validated ``STAGE_ROWS`` at a time and written as JSON lines,
        then DuckDB's JSON reader types them into Parquet: far faster than
        inserting rows one by one, and memory holds one batch."""
        import duckdb

        lines = directory / "rows.jsonl"
        count = 0
        with lines.open("w", encoding="utf-8") as stage:
            iterator = iter(rows)
            while batch := builtins.list(islice(iterator, STAGE_ROWS)):
                normalized = self._normalize_rows(spec, batch, count)
                if mode == "upsert":
                    self._check_null_keys(spec, normalized, count)
                stage.writelines(
                    json.dumps(
                        row,
                        default=row_value,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    + "\n"
                    for row in normalized
                )
                count += len(batch)
        if count == 0:
            return None
        # JSON columns hold their canonical text (_normalize_json); the target
        # column casts it back.
        types = ", ".join(
            f"{self._sql_string(column.name)}: "
            f"{self._sql_string('VARCHAR' if column.type == 'json' else DUCKDB_TYPES[column.type])}"
            for column in spec.columns
        )
        columns = ", ".join(self._ident(column.name) for column in spec.columns)
        path = str(directory / "rows.parquet")
        con = duckdb.connect()
        try:
            con.execute(
                f"COPY (SELECT {columns} FROM read_json("  # nosec B608
                f"{self._sql_string(str(lines))}, format = 'newline_delimited', "
                f"columns = {{{types}}})) TO {self._sql_string(path)} (FORMAT parquet)"
            )
            if mode == "upsert":
                self._check_duplicate_keys(con, spec, path)
        finally:
            con.close()
        return path

    @staticmethod
    def _check_null_keys(
        spec: DatasetSpec, rows: builtins.list[dict[str, Any]], first_index: int
    ) -> None:
        for index, row in enumerate(rows, first_index):
            if any(row[column] is None for column in spec.primary_key):
                raise DatasetSchemaError(
                    f"Row {index} has a null primary key value for "
                    f"{', '.join(spec.primary_key)}"
                )

    def _check_duplicate_keys(self, con: Any, spec: DatasetSpec, path: str) -> None:
        keys = ", ".join(self._ident(column) for column in spec.primary_key)
        duplicate = con.execute(
            f"SELECT {keys} FROM read_parquet({self._sql_string(path)}) "  # nosec B608
            f"GROUP BY {keys} HAVING count(*) > 1 LIMIT 1"
        ).fetchone()
        if duplicate is not None:
            raise DatasetSchemaError(
                f"Incoming upsert contains duplicate primary key {tuple(duplicate)!r}"
            )

    def query(
        self,
        sql: str,
        *,
        namespace: str = "default",
        snapshot_id: int | None = None,
        timeout_seconds: float | None = None,  # in process: runs to completion
    ) -> QueryResult:
        if snapshot_id is None:
            try:
                return self._read(lambda con: self._run_query(con, sql, namespace))
            finally:
                self._after_sql(sql)

        with self._catalog_lock.shared():
            if not self._snapshot_exists(snapshot_id):
                raise DatasetSnapshotNotFoundError(snapshot_id)
            connection = self._get_snapshot_connection(snapshot_id)
            cursor = connection.cursor()
            try:
                return self._run_query(cursor, sql, namespace)
            except Exception:
                # Retire on failure, including stale inline tables after an
                # external flush. Never replay arbitrary query SQL automatically.
                with self._snapshot_connection_lock:
                    entry = self._snapshot_connections.get(snapshot_id)
                    if entry is not None and entry[1] is connection:
                        del self._snapshot_connections[snapshot_id]
                raise
            finally:
                cursor.close()

    def _get_snapshot_connection(self, snapshot_id: int) -> Any:
        with self._snapshot_connection_lock:
            now = time.monotonic()
            for version, (created, _) in list(self._snapshot_connections.items()):
                if now - created >= 60:
                    del self._snapshot_connections[version]
            entry = self._snapshot_connections.get(snapshot_id)
            if entry is None:
                try:
                    connection = self._connect(snapshot_id=snapshot_id)
                except Exception as exc:
                    raise DatasetSnapshotNotFoundError(snapshot_id) from exc
                try:
                    self._lock_down(connection)
                except Exception:
                    connection.close()
                    raise
                entry = (time.monotonic(), connection)
                self._snapshot_connections[snapshot_id] = entry
            self._snapshot_connections.move_to_end(snapshot_id)
            while len(self._snapshot_connections) > 4:
                # Drop cache ownership, not active readers' references.
                self._snapshot_connections.popitem(last=False)
            return entry[1]

    def _run_query(self, con: Any, sql: str, namespace: str) -> QueryResult:
        con.execute(f"USE {self._qualified_schema(namespace)}")
        result = con.execute(sql)
        columns, json_columns = self._describe(result)
        rows = [self._row(raw, columns, json_columns) for raw in result.fetchall()]
        return QueryResult(columns=columns, rows=rows)

    @staticmethod
    def _describe(result: Any) -> tuple[builtins.list[str], set[int]]:
        description = result.description or []
        columns = [str(column[0]) for column in description]
        json_columns = {
            index
            for index, column in enumerate(description)
            if str(column[1]).upper() == "JSON"
        }
        return columns, json_columns

    def _row(
        self, raw: Any, columns: builtins.list[str], json_columns: set[int]
    ) -> dict[str, Any]:
        return {
            column: self._cell(value, index in json_columns)
            for index, (column, value) in enumerate(zip(columns, raw))
        }

    @contextmanager
    def query_stream(
        self,
        sql: str,
        *,
        namespace: str = "default",
        snapshot_id: int | None = None,
    ) -> Iterator[RowStream]:
        """Run the query, spool its rows to an anonymous temporary file, then
        read them back as the caller iterates. Only the spool holds the
        cursor and, on a SQLite catalog, the shared lock, so a slow or
        abandoned reader never holds up writes, nor the reads queued behind
        them. Like ``query``, this never replays the SQL. The file goes when
        the block exits."""
        with tempfile.TemporaryFile(prefix="abi-dataset-query-") as spool:
            try:
                with self._catalog_lock.shared():
                    columns = self._spool_query(spool, sql, namespace, snapshot_id)
            finally:
                if snapshot_id is None:
                    self._after_sql(sql)
            spool.seek(0)
            yield RowStream(columns=columns, rows=self._spooled(spool, columns))

    def _spool_query(
        self, spool: IO[bytes], sql: str, namespace: str, snapshot_id: int | None
    ) -> builtins.list[str]:
        """Write the rows to ``spool`` ``FETCH_ROWS`` at a time, one line per
        batch: a JSON array holding each row's values as ``query`` returns
        them. Return the columns."""
        if snapshot_id is None:
            connection = self._get_read_connection()
        else:
            if not self._snapshot_exists(snapshot_id):
                raise DatasetSnapshotNotFoundError(snapshot_id)
            connection = self._get_snapshot_connection(snapshot_id)
        cursor = connection.cursor()
        try:
            cursor.execute(f"USE {self._qualified_schema(namespace)}")
            result = cursor.execute(sql)
            columns, json_columns = self._describe(result)
            while batch := result.fetchmany(FETCH_ROWS):
                values = [
                    [
                        self._cell(value, index in json_columns)
                        for index, value in enumerate(raw)
                    ]
                    for raw in batch
                ]
                spool.write(json.dumps(values, separators=(",", ":")).encode() + b"\n")
            return columns
        except Exception as exc:
            self._retire_if_stale(exc, connection)
            raise
        finally:
            cursor.close()

    @staticmethod
    def _spooled(
        spool: IO[bytes], columns: builtins.list[str]
    ) -> Iterator[dict[str, Any]]:
        # dict(zip(...)) pairs columns as _row does, duplicate names included.
        for line in spool:
            for values in json.loads(line):
                yield dict(zip(columns, values))

    def list_snapshots(self) -> builtins.list[DatasetSnapshotInfo]:
        def read(con: Any) -> builtins.list[DatasetSnapshotInfo]:
            rows = con.execute(
                "SELECT snapshot_id, snapshot_time "
                "FROM abi_datasets.snapshots() "
                "ORDER BY snapshot_id"
            ).fetchall()
            return [
                DatasetSnapshotInfo(snapshot_id=int(snapshot_id), created_at=created_at)
                for snapshot_id, created_at in rows
            ]

        return self._read(read)

    def namespace_version(self, namespace: str) -> int | None:
        metadata = self._ident(f"__ducklake_metadata_{CATALOG_ALIAS}")

        def read(con: Any) -> int | None:
            # Every table the schema ever held: a dropped one changed it too.
            tables = con.execute(
                f"SELECT t.table_id, t.begin_snapshot, t.end_snapshot "  # nosec B608
                f"FROM {metadata}.ducklake_table t "
                f"JOIN {metadata}.ducklake_schema s ON t.schema_id = s.schema_id "
                "WHERE s.schema_name = ? AND s.end_snapshot IS NULL",
                [namespace],
            ).fetchall()
            if not tables:
                return None
            latest = max(max(begin, end or 0) for _, begin, end in tables)
            # changes_made is "kind:<table_id>,kind:<table_id>,..." per snapshot.
            row = con.execute(
                f"SELECT max(snapshot_id) FROM {metadata}.ducklake_snapshot_changes "  # nosec B608
                "WHERE list_has_any(list_transform(string_split(changes_made, ','), "
                "change -> split_part(change, ':', 2)), ?)",
                [[str(table_id) for table_id, _, _ in tables]],
            ).fetchall()
            changed = row[0][0] if row and row[0][0] is not None else 0
            return max(latest, int(changed))

        return self._read(read)

    def _table_changes(self) -> str:
        """``(snapshot_id, table_id)`` for every snapshot that created a table
        or changed its rows or schema.

        ``changes_made`` is ``kind:<object>,kind:<object>,...`` per snapshot
        (the technique of ``namespace_version``): most kinds name the table by
        id, ``created_table`` by its quoted name, so a table's creation is its
        ``begin_snapshot``. Takes one parameter, the maintenance kinds.
        """
        metadata = self._ident(f"__ducklake_metadata_{CATALOG_ALIAS}")
        return (
            "SELECT snapshot_id, try_cast(split_part(change, ':', 2) AS BIGINT) "  # nosec B608
            "AS table_id FROM (SELECT snapshot_id, "
            "unnest(string_split(changes_made, ',')) AS change "
            f"FROM {metadata}.ducklake_snapshot_changes) "
            "WHERE NOT list_contains(?, split_part(change, ':', 1)) "
            f"UNION SELECT begin_snapshot, table_id FROM {metadata}.ducklake_table"
        )

    def _live_table_id(self, con: Any, namespace: str, name: str) -> int:
        """The id of the dataset's current table; DatasetNotFoundError when
        there is none (``_read_spec``'s check)."""
        self._read_spec(con, namespace, name)
        metadata = self._ident(f"__ducklake_metadata_{CATALOG_ALIAS}")
        row = con.execute(
            f"SELECT t.table_id FROM {metadata}.ducklake_table t "  # nosec B608
            f"JOIN {metadata}.ducklake_schema s ON t.schema_id = s.schema_id "
            "WHERE s.schema_name = ? AND t.table_name = ? "
            "AND t.end_snapshot IS NULL AND s.end_snapshot IS NULL",
            [namespace, name],
        ).fetchone()
        if row is None:
            raise DatasetNotFoundError(name, namespace)
        return int(row[0])

    def history(
        self, name: str, *, namespace: str = "default"
    ) -> builtins.list[DatasetSnapshotInfo]:
        def read(con: Any) -> builtins.list[DatasetSnapshotInfo]:
            table_id = self._live_table_id(con, namespace, name)
            # Times from snapshots(), as list_snapshots: the metadata column is
            # text on a SQLite catalog. An expired snapshot is not there.
            rows = con.execute(
                "SELECT s.snapshot_id, s.snapshot_time "  # nosec B608
                f"FROM {self._ident(CATALOG_ALIAS)}.snapshots() s "
                "WHERE s.snapshot_id IN (SELECT snapshot_id "
                f"FROM ({self._table_changes()}) WHERE table_id = ?) "
                "ORDER BY s.snapshot_id",
                [builtins.list(MAINTENANCE_CHANGES), table_id],
            ).fetchall()
            return [
                DatasetSnapshotInfo(snapshot_id=int(snapshot_id), created_at=created_at)
                for snapshot_id, created_at in rows
            ]

        return self._read(read)

    def stats(self, *, namespace: str | None = None) -> builtins.list[DatasetStats]:
        def read(con: Any) -> builtins.list[DatasetStats]:
            metadata = self._ident(f"__ducklake_metadata_{CATALOG_ALIAS}")
            # The datasets ``list`` returns, with their live files (data, and
            # deletes on them) and their last change still in the catalog.
            sql = (
                "WITH changed AS (SELECT c.table_id, "  # nosec B608
                "arg_max(s.snapshot_time, s.snapshot_id) AS updated_at "
                f"FROM ({self._table_changes()}) c "
                f"JOIN {self._ident(CATALOG_ALIAS)}.snapshots() s "
                "ON s.snapshot_id = c.snapshot_id GROUP BY c.table_id), "
                "data AS (SELECT table_id, sum(file_size_bytes) AS bytes "
                f"FROM {metadata}.ducklake_data_file WHERE end_snapshot IS NULL "
                "GROUP BY table_id), "
                # A delete file stays open when its data file ends (a replace
                # ends both): only the deletes on a live data file count.
                "deletes AS (SELECT x.table_id, sum(x.file_size_bytes) AS bytes "
                f"FROM {metadata}.ducklake_delete_file x "
                f"JOIN {metadata}.ducklake_data_file f "
                "ON f.data_file_id = x.data_file_id AND f.end_snapshot IS NULL "
                "WHERE x.end_snapshot IS NULL GROUP BY x.table_id) "
                "SELECT s.schema_name, t.table_name, changed.updated_at, "
                "coalesce(data.bytes, 0) + coalesce(deletes.bytes, 0) "
                f"FROM {metadata}.ducklake_table t "
                f"JOIN {metadata}.ducklake_schema s ON t.schema_id = s.schema_id "
                f"JOIN {metadata}.ducklake_tag g ON g.object_id = t.table_id "
                "AND g.key = 'comment' AND g.end_snapshot IS NULL "
                "LEFT JOIN changed ON changed.table_id = t.table_id "
                "LEFT JOIN data ON data.table_id = t.table_id "
                "LEFT JOIN deletes ON deletes.table_id = t.table_id "
                "WHERE t.end_snapshot IS NULL AND s.end_snapshot IS NULL "
                "AND g.value LIKE ?"
            )
            parameters: builtins.list[Any] = [
                builtins.list(MAINTENANCE_CHANGES),
                SPEC_COMMENT_PREFIX + "%",
            ]
            if namespace is not None:
                sql += " AND s.schema_name = ?"
                parameters.append(namespace)
            sql += " ORDER BY s.schema_name, t.table_name"
            return [
                DatasetStats(
                    name=table,
                    namespace=schema,
                    updated_at=updated_at,
                    size_bytes=int(size_bytes),
                )
                for schema, table, updated_at, size_bytes in con.execute(
                    sql, parameters
                ).fetchall()
            ]

        return self._read(read)

    def drop(self, name: str, *, namespace: str = "default") -> None:
        def operation(con: Any) -> None:
            if not self._table_exists(con, namespace, name):
                raise DatasetNotFoundError(name, namespace)
            con.execute(f"DROP TABLE {self._qualified_table(namespace, name)}")

        self._write_transaction(operation)

    def inlined_row_count(self, name: str, *, namespace: str = "default") -> int:
        with self._catalog_lock.shared():
            return self._inlined_row_count(name, namespace)

    def _inlined_row_count(self, name: str, namespace: str) -> int:
        con = self._connect()
        try:
            con.execute("BEGIN")
            # A read: the metadata catalog, not ``duckdb_tables()`` (seconds a call
            # across a few hundred tables, once per dataset for the hourly monitor).
            self._read_spec(con, namespace, name)
            metadata = self._ident(f"__ducklake_metadata_{CATALOG_ALIAS}")
            tables = con.execute(
                f"SELECT i.table_name FROM {metadata}.ducklake_inlined_data_tables i "  # nosec B608
                f"JOIN {metadata}.ducklake_table t ON i.table_id = t.table_id "
                f"JOIN {metadata}.ducklake_schema s ON t.schema_id = s.schema_id "
                "WHERE t.table_name = ? AND s.schema_name = ? "
                "AND t.end_snapshot IS NULL AND s.end_snapshot IS NULL",
                [name, namespace],
            ).fetchall()
            count = sum(
                int(
                    con.execute(
                        f"SELECT count(*) FROM {metadata}.{self._ident(table)}"  # nosec B608
                    ).fetchone()[0]
                )
                for (table,) in tables
            )
            con.execute("COMMIT")
            return count
        finally:
            con.close()

    def flush(
        self,
        name: str,
        *,
        namespace: str = "default",
        timeout_seconds: float | None = None,  # in process: runs to completion
    ) -> QueryResult:
        result = self._maintain(
            name,
            namespace=namespace,
            sql=(
                f"CALL ducklake_flush_inlined_data({self._sql_string(CATALOG_ALIAS)}, "
                f"table_name => {self._sql_string(name)}, "
                f"schema_name => {self._sql_string(namespace)})"
            ),
        )
        # Flush can drop inline tables from older schema versions. New reads
        # must attach again; existing cursors retain their connection reference.
        with self._read_connection_lock:
            self._read_connection = None
        with self._snapshot_connection_lock:
            self._snapshot_connections.clear()
        return result

    def compact(
        self,
        name: str,
        *,
        namespace: str = "default",
        timeout_seconds: float | None = None,  # in process: runs to completion
    ) -> QueryResult:
        """Rewrite the files holding deleted rows (at least
        ``compaction_delete_threshold`` of them; 0: any), then merge small
        files. Each replace or upsert leaves a data file and a delete file,
        and merging alone skips files with deletes. One row per step and
        table, the step in ``step``. Snapshots keep reading the same rows:
        the replaced files are scheduled for deletion (``clean_up``)."""
        catalog, table = self._sql_string(CATALOG_ALIAS), self._sql_string(name)
        schema = self._sql_string(namespace)
        steps = {
            "rewrite": (
                f"CALL ducklake_rewrite_data_files({catalog}, {table}, "
                f"schema => {schema}, "
                f"delete_threshold => {float(self._compaction_delete_threshold)})"
            ),
            "merge": (
                f"CALL ducklake_merge_adjacent_files({catalog}, {table}, "
                f"schema => {schema})"
            ),
        }
        columns: builtins.list[str] = ["step"]
        rows: builtins.list[dict[str, Any]] = []
        for step, sql in steps.items():
            result = self._maintain(name, namespace=namespace, sql=sql)
            columns += [column for column in result.columns if column not in columns]
            rows += [{"step": step, **row} for row in result.rows]
        return QueryResult(columns=columns, rows=rows)

    def clean_up(self, *, dry_run: bool = False) -> dict[str, Any]:
        """Expire the snapshots older than ``snapshot_retention`` when one is
        set (time travel ends there), then delete the files no snapshot uses
        any more (replaced by compaction, or used only by expired snapshots)
        that were scheduled at least ``CLEANUP_GRACE`` ago; the ones this call
        schedules go on the next. ``dry_run`` changes nothing and reports what
        would go: expiry's files are not scheduled yet, so not counted."""
        now = datetime.now(UTC)
        expired = 0
        if self.snapshot_retention is not None:
            expired = len(
                self._catalog_call(
                    "ducklake_expire_snapshots",
                    dry_run,
                    now - self.snapshot_retention,
                ).rows
            )
        # A SQLite catalog stores the schedule time as text, and DuckLake may
        # not honour the grace there: local catalogs only.
        deleted = self._catalog_call(
            "ducklake_cleanup_old_files", dry_run, now - CLEANUP_GRACE
        )
        return {
            "dry_run": dry_run,
            "retention_days": (
                None
                if self.snapshot_retention is None
                else self.snapshot_retention / timedelta(days=1)
            ),
            "snapshots_expired": expired,
            "files_deleted": len(deleted.rows),
        }

    def _catalog_call(
        self, function: str, dry_run: bool, older_than: datetime
    ) -> QueryResult:
        return self._maintain(
            None,
            sql=(
                f"CALL {function}({self._sql_string(CATALOG_ALIAS)}, "
                f"dry_run => {'true' if dry_run else 'false'}, "
                f"older_than => TIMESTAMPTZ {self._sql_string(older_than.isoformat())})"
            ),
        )

    def _maintain(
        self, name: str | None, *, namespace: str = "default", sql: str
    ) -> QueryResult:
        """Run a maintenance CALL in a write transaction, on table ``name``
        (checked to be a dataset) or, without one, the catalog."""

        def operation(con: Any) -> QueryResult:
            if name is not None:
                self._load_spec(con, namespace, name)
            result = con.execute(sql)
            columns = [str(column[0]) for column in result.description or []]
            return QueryResult(
                columns=columns,
                rows=[
                    {column: row_value(value) for column, value in zip(columns, row)}
                    for row in result.fetchall()
                ],
            )

        result, _ = self._write_transaction(operation)
        return result

    def _connect(self, *, snapshot_id: int | None = None) -> Any:
        import duckdb

        con = duckdb.connect()
        try:
            try:
                con.execute("LOAD ducklake")
            except duckdb.Error:
                con.execute("INSTALL ducklake")
                con.execute("LOAD ducklake")
            # With 0, a commit landing anywhere in the catalog while this
            # transaction runs fails it, and the whole transaction is replayed.
            con.execute(f"SET ducklake_max_retry_count = {int(self._commit_retries)}")
            self._configure_object_store(con)
            options = [
                "AUTOMATIC_MIGRATION",
                f"DATA_INLINING_ROW_LIMIT {int(self._data_inlining_row_limit)}",
                f"DATA_PATH {self._sql_string(self._data_path)}",
            ]
            if snapshot_id is not None:
                options.append(f"SNAPSHOT_VERSION {int(snapshot_id)}")
            attach_target = "ducklake:" + self._catalog
            con.execute(
                f"ATTACH {self._sql_string(attach_target)} "
                f"AS {self._ident(CATALOG_ALIAS)} ({', '.join(options)})"
            )
            return con
        except Exception:
            con.close()
            raise

    def _get_read_connection(self) -> Any:
        """Return the shared, kept-open connection used for unpinned reads.

        Created lazily on first use and reused for the adapter's lifetime:
        LOAD-ing extensions and ATTACH-ing the catalog is most of a read's
        cost, and DuckLake read visibility does not require re-attaching to
        observe commits made through other connections.
        """
        connection = self._read_connection
        if connection is not None:
            return connection
        with self._read_connection_lock:
            connection = self._read_connection
            if connection is None:
                connection = self._connect()
                try:
                    self._lock_down(connection)
                except Exception:
                    connection.close()
                    raise
                self._read_connection = connection
            return connection

    def _lock_down(self, con: Any) -> None:
        """Keep a read connection, which runs SQL a caller wrote, to the
        catalog's data: no file or URL outside ``data_path`` (no
        ``read_csv('/etc/...')``, ``ATTACH``, ``COPY ... TO``), no extension to
        install or load, and no setting to change back.

        The SQL allow-list (``sql_references.py``) refuses such SQL first; this
        is DuckDB's own barrier behind it. Called once the catalog is attached
        and the extensions are loaded: the catalog's own files stay readable,
        and DuckDB still spills to its temporary directory. Write connections
        run the adapter's own statements and stage files elsewhere: they are
        not locked.
        """
        allowed = [self._data_path]
        if not _is_s3_data_path(self._data_path):
            absolute = str(Path(self._data_path).resolve()).rstrip("/") + "/"
            if absolute not in allowed:
                allowed.append(absolute)
        # The secret manager reads its directory on first use: open it now.
        con.execute("SELECT count(*) FROM duckdb_secrets()").fetchall()
        con.execute(
            "SET allowed_directories = ["
            + ", ".join(self._sql_string(path) for path in allowed)
            + "]"
        )
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")

    def _read(self, operation: Callable[[Any], _T]) -> _T:
        """Run a read-only ``operation`` against the shared read connection.

        Each call gets its own cursor off the shared connection: cursors run
        independently, so concurrent reads don't block each other and one
        cursor's error (bad SQL, a missing table) does not affect the shared
        connection or any other cursor.
        """
        import duckdb

        with self._catalog_lock.shared():
            for attempt in range(2):
                connection = self._get_read_connection()
                cursor = connection.cursor()
                try:
                    return operation(cursor)
                except duckdb.Error as exc:
                    # Do not replay arbitrary SQL: query() allows writes.
                    if (
                        self._retire_if_stale(exc, connection)
                        and attempt == 0
                        and "database has been invalidated" in str(exc)
                    ):
                        continue
                    raise
                finally:
                    cursor.close()
        raise RuntimeError("unreachable")  # pragma: no cover

    def _retire_if_stale(self, exc: Exception, connection: Any) -> bool:
        """Another process may flush and drop a cached inline table. Retire this
        connection for subsequent calls without interrupting cursors already
        using it. Returns whether it was retired."""
        import duckdb

        if not (
            isinstance(exc, duckdb.CatalogException)
            and "Failed to read inlined data from DuckLake" in str(exc)
            and "does not exist" in str(exc)
        ) and "database has been invalidated" not in str(exc):
            return False
        with self._read_connection_lock:
            if self._read_connection is connection:
                self._read_connection = None
        with self._snapshot_connection_lock:
            self._snapshot_connections.clear()
        return True

    def _write_transaction(self, operation: Callable[[Any], _T]) -> tuple[_T, int]:
        """Every write of this adapter (create, write, write_stream, drop,
        flush, compact, clean_up) runs here: the next ``list`` reads the
        snapshot again, whether the commit succeeded or not."""
        try:
            with self._catalog_lock.exclusive():
                return self._retry_write_transaction(operation)
        finally:
            self._listing_changed()

    def _after_sql(self, sql: str) -> None:
        """``query`` runs any SQL it is given (the engine's maintenance:
        ``QueryUnchecked``): after one that may have changed the catalog, the
        next ``list`` reads the snapshot again. A ``SELECT`` that writes (a
        DuckLake maintenance table function) is seen within the bound, as
        another writer's commit."""
        import duckdb

        try:
            kinds = [
                statement.type.name for statement in duckdb.extract_statements(sql)
            ]
        except duckdb.Error:
            kinds = []  # unparsable: assume the worst
        if not kinds or any(kind not in _READ_ONLY_STATEMENTS for kind in kinds):
            self._listing_changed()

    def _retry_write_transaction(
        self, operation: Callable[[Any], _T]
    ) -> tuple[_T, int]:
        import duckdb

        for attempt in range(self._max_retries + 1):
            con = None
            try:
                con = self._connect()
                con.execute("BEGIN")
                value = operation(con)
                con.execute("COMMIT")
                committed_snapshot = self._last_committed_snapshot(con)
                if committed_snapshot is None:
                    # Read-only/no-op transactions do not create a DuckLake snapshot.
                    committed_snapshot = self._current_snapshot(con)
                return value, committed_snapshot
            except Exception as exc:
                if con is not None:
                    try:
                        con.execute("ROLLBACK")
                    except duckdb.Error:
                        logger.debug(
                            "Rollback after a failed DuckLake transaction also failed",
                            exc_info=True,
                        )
                if attempt >= self._max_retries or not self._is_retriable(exc):
                    raise
                delay = min(
                    self._retry_base_delay_seconds * (2**attempt),
                    self._retry_max_delay_seconds,
                )
                time.sleep(delay * random.uniform(0.75, 1.25))  # nosec B311
            finally:
                if con is not None:
                    con.close()
        raise AssertionError("unreachable")

    def _load_spec(self, con: Any, namespace: str, name: str) -> DatasetSpec:
        row = con.execute(
            "SELECT comment FROM duckdb_tables() "
            "WHERE database_name = ? AND schema_name = ? AND table_name = ?",
            [CATALOG_ALIAS, namespace, name],
        ).fetchone()
        return self._spec_from_row(row, namespace, name)

    def _read_spec(self, con: Any, namespace: str, name: str) -> DatasetSpec:
        """``_load_spec`` for a read: one table, from the DuckLake metadata catalog.

        ``duckdb_tables()`` lists every table in the lake before filtering,
        seconds per call once there are a few hundred. Reading the catalog's
        own tables is milliseconds, but only outside a write transaction: on
        SQLite, that read holds a lock the transaction's commit then hits.
        """
        metadata = self._ident(f"__ducklake_metadata_{CATALOG_ALIAS}")
        rows = con.execute(
            f"SELECT g.value FROM {metadata}.ducklake_table t "  # nosec B608
            f"JOIN {metadata}.ducklake_schema s ON t.schema_id = s.schema_id "
            f"LEFT JOIN {metadata}.ducklake_tag g ON g.object_id = t.table_id "
            "AND g.key = 'comment' AND g.end_snapshot IS NULL "
            "WHERE s.schema_name = ? AND t.table_name = ? "
            "AND t.end_snapshot IS NULL AND s.end_snapshot IS NULL",
            [namespace, name],
        ).fetchall()
        return self._spec_from_row(rows[0] if rows else None, namespace, name)

    def _spec_from_row(self, row: Any, namespace: str, name: str) -> DatasetSpec:
        if row is None or not str(row[0] or "").startswith(SPEC_COMMENT_PREFIX):
            raise DatasetNotFoundError(name, namespace)
        return self._parsed_specs([row[0]])[0]

    @staticmethod
    def _spec_from_comment(comment: str) -> DatasetSpec:
        return DatasetSpec.model_validate_json(comment[len(SPEC_COMMENT_PREFIX) :])

    def _table_exists(self, con: Any, namespace: str, name: str) -> bool:
        return (
            con.execute(
                "SELECT 1 FROM duckdb_tables() "
                "WHERE database_name = ? AND schema_name = ? AND table_name = ?",
                [CATALOG_ALIAS, namespace, name],
            ).fetchone()
            is not None
        )

    def _current_snapshot(self, con: Any) -> int:
        row = con.execute(
            f"FROM {self._ident(CATALOG_ALIAS)}.current_snapshot()"
        ).fetchone()
        if row is None:
            raise RuntimeError("DuckLake catalog did not report a current snapshot")
        return int(row[0])

    def _last_committed_snapshot(self, con: Any) -> int | None:
        row = con.execute(
            f"FROM {self._ident(CATALOG_ALIAS)}.last_committed_snapshot()"
        ).fetchone()
        if row is None or row[0] is None:
            return None
        return int(row[0])

    def _snapshot_exists(self, snapshot_id: int) -> bool:
        def read(con: Any) -> bool:
            return (
                con.execute(
                    'SELECT 1 FROM "__ducklake_metadata_abi_datasets".ducklake_snapshot '
                    "WHERE snapshot_id = ?",
                    [snapshot_id],
                ).fetchone()
                is not None
            )

        return self._read(read)

    def _to_info(self, spec: DatasetSpec, snapshot_id: int) -> DatasetInfo:
        return DatasetInfo(
            name=spec.name,
            namespace=spec.namespace,
            columns=spec.columns,
            partitions=spec.partitions,
            primary_key=spec.primary_key,
            snapshot_id=snapshot_id,
            location=f"{self._data_path}{spec.namespace}/{spec.name}",
        )

    def _normalize_rows(
        self,
        spec: DatasetSpec,
        rows: builtins.list[dict[str, Any]],
        first_index: int = 0,
    ) -> builtins.list[dict[str, Any]]:
        expected = {column.name for column in spec.columns}
        normalized: builtins.list[dict[str, Any]] = []
        for index, row in enumerate(rows, first_index):
            missing = expected - set(row)
            extra = set(row) - expected
            if missing:
                raise DatasetSchemaError(
                    f"Row {index} is missing columns: {', '.join(sorted(missing))}"
                )
            if extra:
                raise DatasetSchemaError(
                    f"Row {index} has unknown columns: {', '.join(sorted(extra))}"
                )
            values = dict(row)
            for column in spec.columns:
                if column.type == "timestamp":
                    values[column.name] = timestamp_value(values[column.name])
                if not is_finite(values[column.name]):
                    raise DatasetSchemaError(
                        f"Row {index} column {column.name!r} is not a finite number"
                    )
                if column.type == "json" and values[column.name] is not None:
                    values[column.name] = self._normalize_json(
                        values[column.name], column.name, index
                    )
            normalized.append(values)
        return normalized

    @staticmethod
    def _normalize_json(value: Any, column: str, row_index: int) -> str:
        try:
            decoded = json.loads(value) if isinstance(value, str) else value
            return json.dumps(
                decoded,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise DatasetSchemaError(
                f"Row {row_index} column {column!r} is not valid JSON"
            ) from exc

    @staticmethod
    def _validate_upsert_keys(
        spec: DatasetSpec, rows: builtins.list[dict[str, Any]]
    ) -> None:
        if not spec.primary_key:
            raise DatasetSchemaError(
                f"Dataset {spec.namespace}.{spec.name} has no primary key for upsert"
            )
        seen: set[tuple[Any, ...]] = set()
        for index, row in enumerate(rows):
            key = tuple(row[column] for column in spec.primary_key)
            if any(value is None for value in key):
                raise DatasetSchemaError(
                    f"Row {index} has a null primary key value for "
                    f"{', '.join(spec.primary_key)}"
                )
            if key in seen:
                raise DatasetSchemaError(
                    f"Incoming upsert contains duplicate primary key {key!r}"
                )
            seen.add(key)

    def _create_incoming_table(self, con: Any, spec: DatasetSpec) -> None:
        fields = ", ".join(
            f"{self._ident(column.name)} {DUCKDB_TYPES[column.type]}"
            for column in spec.columns
        )
        con.execute(f"CREATE TEMP TABLE incoming ({fields})")

    def _insert_incoming_rows(
        self,
        con: Any,
        spec: DatasetSpec,
        rows: builtins.list[dict[str, Any]],
    ) -> None:
        placeholders = ", ".join("?" for _ in spec.columns)
        sql = f"INSERT INTO incoming VALUES ({placeholders})"  # nosec B608
        con.executemany(
            sql,
            [[row[column.name] for column in spec.columns] for row in rows],
        )

    def _merge_rows(
        self, con: Any, spec: DatasetSpec, source: str = "incoming"
    ) -> None:
        target = self._qualified_table(spec.namespace, spec.name)
        conditions = " AND ".join(
            f"target.{self._ident(column)} = source.{self._ident(column)}"
            for column in spec.primary_key
        )
        assignments = ", ".join(
            f"{self._ident(column.name)} = source.{self._ident(column.name)}"
            for column in spec.columns
        )
        columns = ", ".join(self._ident(column.name) for column in spec.columns)
        values = ", ".join(
            f"source.{self._ident(column.name)}" for column in spec.columns
        )
        con.execute(
            f"MERGE INTO {target} AS target "  # nosec B608
            f"USING {source} AS source ON ({conditions}) "
            f"WHEN MATCHED THEN UPDATE SET {assignments} "
            f"WHEN NOT MATCHED THEN INSERT ({columns}) VALUES ({values})"
        )

    @staticmethod
    def _partition_expression(column: str, transform: str) -> str:
        identifier = DatasetSecondaryAdapterDuckLake._ident(column)
        if transform == "identity":
            return identifier
        return f"{transform}({identifier})"

    def _qualified_schema(self, namespace: str) -> str:
        return f"{self._ident(CATALOG_ALIAS)}.{self._ident(namespace)}"

    def _qualified_table(self, namespace: str, name: str) -> str:
        return f"{self._qualified_schema(namespace)}.{self._ident(name)}"

    def _configure_object_store(self, con: Any) -> None:
        """Teach the connection to reach the object store holding ``data_path``.

        DuckLake writes Parquet straight to ``data_path``. Without this the write
        either fails with HTTP 403 or, for a batch small enough to be inlined in
        the catalog, appears to succeed while never reaching the store at all.
        """
        import duckdb

        if not self._s3.configured:
            return
        try:
            con.execute("LOAD httpfs")
        except duckdb.Error:
            con.execute("INSTALL httpfs")
            con.execute("LOAD httpfs")
        con.execute(
            f"CREATE OR REPLACE SECRET {self._ident(S3_SECRET_NAME)} ({self._s3.sql()})"
        )

    def _prepare_local_paths(self) -> None:
        if self._catalog.startswith("sqlite:"):
            catalog_path = Path(self._catalog.removeprefix("sqlite:"))
            catalog_path.parent.mkdir(parents=True, exist_ok=True)
        if not _is_s3_data_path(self._data_path):
            Path(self._data_path).mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _is_retriable(exc: Exception) -> bool:
        import duckdb

        if isinstance(exc, duckdb.TransactionException):
            return True
        message = str(exc).lower()
        return any(
            marker in message
            for marker in (
                "database is locked",
                "transaction conflict",
                "serialization conflict",
                "failed to commit",
            )
        )

    @staticmethod
    def _ident(name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    @staticmethod
    def _sql_string(value: Any) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    @staticmethod
    def _cell(value: Any, is_json: bool) -> Any:
        if is_json and isinstance(value, str):
            return json.loads(value)
        return row_value(value)
