"""Port for named, partitioned, versioned, SQL-queryable datasets."""

from __future__ import annotations

# ``list`` is a port method name, so it shadows the builtin for annotations
# evaluated in the class bodies below; use ``builtins.list`` there.
import builtins
from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ColumnType = Literal[
    "string",
    "integer",
    "bigint",
    "double",
    "boolean",
    "date",
    "timestamp",
    "json",
]
PartitionTransform = Literal["identity", "year", "month", "day"]
WriteMode = Literal["append", "replace", "upsert"]

IDENTIFIER_PATTERN = r"^[A-Za-z][A-Za-z0-9_]*$"


class DatasetRequestRefused(ValueError):
    """A request refused for what it says: its message is safe to show the
    caller. Any other ``ValueError`` comes from a backend and is not."""


class DatasetNotFoundError(Exception):
    def __init__(self, name: str, namespace: str) -> None:
        self.name = name
        self.namespace = namespace
        super().__init__(f"Dataset {namespace}.{name} not found")


class DatasetAlreadyExistsError(Exception):
    def __init__(self, name: str, namespace: str) -> None:
        self.name = name
        self.namespace = namespace
        super().__init__(f"Dataset {namespace}.{name} already exists")


class DatasetSchemaError(Exception):
    pass


class DatasetSnapshotNotFoundError(Exception):
    def __init__(self, snapshot_id: int) -> None:
        self.snapshot_id = snapshot_id
        super().__init__(f"Dataset snapshot {snapshot_id!r} not found")


class DatasetSnapshotConflictError(Exception):
    def __init__(self, expected_snapshot_id: int, current_snapshot_id: int) -> None:
        self.expected_snapshot_id = expected_snapshot_id
        self.current_snapshot_id = current_snapshot_id
        super().__init__(
            "Dataset snapshot conflict: "
            f"expected {expected_snapshot_id!r}, current {current_snapshot_id!r}"
        )


class ColumnSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    type: ColumnType

    @field_validator("name")
    @classmethod
    def _valid_identifier(cls, value: str) -> str:
        return _require_identifier(value, "column name")


class PartitionSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    column: str
    transform: PartitionTransform = "identity"

    @field_validator("column")
    @classmethod
    def _valid_identifier(cls, value: str) -> str:
        return _require_identifier(value, "partition column")


class DatasetSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    namespace: str = "default"
    columns: tuple[ColumnSpec, ...]
    partitions: tuple[PartitionSpec, ...] = ()
    primary_key: tuple[str, ...] = Field(
        default=(),
        description=(
            "Advisory columns used to match upserts. Uniqueness is not enforced, "
            "so append may create duplicate keys."
        ),
    )

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        return _require_identifier(value, "dataset name")

    @field_validator("namespace")
    @classmethod
    def _valid_namespace(cls, value: str) -> str:
        return _require_identifier(value, "namespace")

    @field_validator("primary_key")
    @classmethod
    def _valid_primary_key(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(_require_identifier(item, "primary key column") for item in value)

    @model_validator(mode="after")
    def _validate_schema_references(self) -> DatasetSpec:
        column_names = [column.name for column in self.columns]
        duplicates = sorted(
            name for name in set(column_names) if column_names.count(name) > 1
        )
        if duplicates:
            raise ValueError(f"Duplicate dataset columns: {', '.join(duplicates)}")

        known = set(column_names)
        missing_partitions = sorted(
            {partition.column for partition in self.partitions} - known
        )
        if missing_partitions:
            raise ValueError(
                "Partition columns are not in the dataset schema: "
                + ", ".join(missing_partitions)
            )

        duplicate_keys = sorted(
            name for name in set(self.primary_key) if self.primary_key.count(name) > 1
        )
        if duplicate_keys:
            raise ValueError(
                f"Duplicate primary key columns: {', '.join(duplicate_keys)}"
            )
        missing_keys = sorted(set(self.primary_key) - known)
        if missing_keys:
            raise ValueError(
                "Primary key columns are not in the dataset schema: "
                + ", ".join(missing_keys)
            )
        return self


class DatasetInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    namespace: str
    columns: tuple[ColumnSpec, ...]
    partitions: tuple[PartitionSpec, ...]
    primary_key: tuple[str, ...]
    snapshot_id: int
    location: str


class DatasetSnapshotInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    snapshot_id: int
    created_at: datetime


class DatasetStats(BaseModel):
    """A dataset's freshness and storage, for a catalog listing.

    ``updated_at`` is when the last snapshot that changed the table's rows or
    schema was committed (maintenance that rewrites files without changing
    rows does not count); None when that snapshot has expired. ``size_bytes``
    is what the table's live files take in storage (see
    ``IDatasetPort.stats``).
    """

    model_config = ConfigDict(frozen=True)

    name: str
    namespace: str
    updated_at: datetime | None
    size_bytes: int


class QueryResult(BaseModel):
    """``rows`` hold the same portable values on every adapter (DatasetValues.py)."""

    columns: list[str]
    rows: list[dict[str, Any]] = Field(default_factory=list)


@dataclass
class RowStream:
    """A query result read incrementally.

    ``rows`` is a single-use iterator, valid inside the ``query_stream`` block,
    holding the values of DatasetValues.py.
    """

    columns: list[str]
    rows: Iterator[dict[str, Any]] = field(default_factory=lambda: iter(()))


class IDatasetPort(ABC):
    @abstractmethod
    def create(self, spec: DatasetSpec) -> DatasetInfo:
        """Register a table. Raises DatasetAlreadyExistsError if it exists."""

    @abstractmethod
    def describe(self, name: str, *, namespace: str = "default") -> DatasetInfo:
        """Return catalog metadata. Raises DatasetNotFoundError."""

    @abstractmethod
    def list(self, *, namespace: str | None = None) -> list[DatasetInfo]:
        """List datasets, optionally in one namespace."""

    @abstractmethod
    def write(
        self,
        name: str,
        rows: builtins.list[dict[str, Any]],
        *,
        namespace: str = "default",
        mode: WriteMode = "append",
        snapshot_id: int | None = None,
        timeout_seconds: float | None = None,
    ) -> DatasetInfo:
        """Append, replace, or upsert rows against the current catalog snapshot.

        ``snapshot_id`` is a catalog-wide optimistic-concurrency token. A write to
        any dataset in the same catalog can invalidate it, in which case this raises
        ``DatasetSnapshotConflictError``. Prefer idempotent upserts and adapter
        retries when unrelated datasets are written concurrently.

        ``timeout_seconds``: as for ``query``. A write takes as long as the
        table's files take to read and rewrite, often longer than a client's
        default deadline of seconds.
        """

    def write_stream(
        self,
        name: str,
        rows: Iterable[dict[str, Any]],
        *,
        namespace: str = "default",
        mode: WriteMode = "append",
        snapshot_id: int | None = None,
        timeout_seconds: float | None = None,
    ) -> DatasetInfo:
        """``write`` for rows read from an iterator once, committed in one
        snapshot: all of them or none.
        ``timeout_seconds`` bounds the whole upload and commit.

        This default collects the rows and calls ``write``; adapters that can
        stage rows in bounded memory override it.
        """
        return self.write(
            name,
            builtins.list(rows),
            namespace=namespace,
            mode=mode,
            snapshot_id=snapshot_id,
            **({} if timeout_seconds is None else {"timeout_seconds": timeout_seconds}),
        )

    @abstractmethod
    def query(
        self,
        sql: str,
        *,
        namespace: str = "default",
        snapshot_id: int | None = None,
        timeout_seconds: float | None = None,
    ) -> QueryResult:
        """Run SQL against datasets in ``namespace``. Tables are registered by dataset name.

        ``timeout_seconds`` (here, ``write``, ``flush`` and ``compact``): how long the
        caller waits when the adapter calls another process; an in-process
        adapter runs to completion. ``None`` keeps the adapter's default.
        """

    @contextmanager
    def query_stream(
        self,
        sql: str,
        *,
        namespace: str = "default",
        snapshot_id: int | None = None,
    ) -> Iterator[RowStream]:
        """Run SQL and read its rows incrementally, inside the block.

        This default reads ``query``; adapters that can fetch in batches
        override it to keep memory bounded.
        """
        result = self.query(sql, namespace=namespace, snapshot_id=snapshot_id)
        yield RowStream(columns=result.columns, rows=iter(result.rows))

    @abstractmethod
    def flush(
        self,
        name: str,
        *,
        namespace: str = "default",
        timeout_seconds: float | None = None,
    ) -> QueryResult:
        """Materialize inlined data as Parquet while preserving snapshot history."""

    @abstractmethod
    def inlined_row_count(self, name: str, *, namespace: str = "default") -> int:
        """Count unflushed insertion records, including historical/deleted rows.

        This is a pressure indicator, not total catalog bytes or live row count.
        """

    @abstractmethod
    def compact(
        self,
        name: str,
        *,
        namespace: str = "default",
        timeout_seconds: float | None = None,
    ) -> QueryResult:
        """Rewrite files holding deleted rows and merge small files within
        partitions, preserving snapshots.

        Returns adapter maintenance statistics. Does not flush inlined rows,
        expire snapshots, or delete old files. Raises DatasetNotFoundError.
        """

    @abstractmethod
    def list_snapshots(self) -> builtins.list[DatasetSnapshotInfo]:
        """List the coherent, catalog-level snapshots available for time travel."""

    @abstractmethod
    def namespace_version(self, namespace: str) -> int | None:
        """The last snapshot that changed any dataset in *namespace*.

        None when the namespace never held a dataset. Unlike
        ``DatasetInfo.snapshot_id``, the catalog's current snapshot, which moves
        on every write anywhere, this moves only when *namespace* changes, so a
        reader can key a cache on it.
        """

    @abstractmethod
    def history(
        self, name: str, *, namespace: str = "default"
    ) -> builtins.list[DatasetSnapshotInfo]:
        """The snapshots that created this table or changed its rows or
        schema, oldest first.

        Each one is a ``snapshot_id`` ``query`` can time travel to. Maintenance
        that rewrites files without changing rows (flush, compaction) is not a
        change. Expired snapshots are gone from it. A table dropped and created
        again under the same name starts a new history. Raises
        DatasetNotFoundError.
        """

    @abstractmethod
    def stats(self, *, namespace: str | None = None) -> builtins.list[DatasetStats]:
        """Freshness and storage size of every dataset, optionally in one
        namespace: one call for a whole listing.

        ``size_bytes`` counts the table's live data files and the live delete
        files on them, as stored (compressed). Rows inlined in the catalog
        (DuckLake data inlining, see ``inlined_row_count``) are in no file and
        are not counted, so a small table can be 0 bytes. Files kept only for
        time travel are not counted either.
        """

    @abstractmethod
    def drop(self, name: str, *, namespace: str = "default") -> None:
        """Drop the current table. Historical snapshots retain data until expiry."""


def _require_identifier(value: str, label: str) -> str:
    import re

    text = str(value).strip()
    if not re.fullmatch(IDENTIFIER_PATTERN, text):
        raise DatasetRequestRefused(
            f"{label} {value!r} must match {IDENTIFIER_PATTERN} "
            "(letter, then letters, digits, or underscore)"
        )
    return text
