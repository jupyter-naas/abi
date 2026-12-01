import math
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import RLock

from naas_abi_core import logger
from naas_abi_core.services.document.adapters.secondary.document_codec import (
    compare_numeric_text,
    encoded_bytes_sort_key,
    sqlite_field,
    sqlite_json_key,
    sqlite_legacy_json_key,
    sqlite_numeric_text,
)
from naas_abi_core.services.document.adapters.secondary.document_sql import DocumentSQL
from naas_abi_core.services.document.DocumentPort import (
    CollectionSpec,
    DocumentAdapterError,
    DocumentStorageError,
    UniqueViolation,
)

# Idle file connections kept for reuse. Opening one parses the whole schema
# (every collection's indexes) before its first statement: tens of
# milliseconds on a large store, against about one for a reused connection.
POOL_SIZE = 8
# Planner statistics. SQLite chooses among indexes with sqlite_stat1, which
# only ANALYZE writes: without it, a find on an indexed field can read every
# document of the collection through the primary key. A full ANALYZE of the
# documents table runs at the first ensure_collection, then at most once per
# ANALYZE_MIN_SECONDS: after ensure_collection, or after ANALYZE_EVERY_WRITES
# committed writes (in a background thread, so no writer waits for it).
# Between two, ensure_collection analyzes only the collection's own indexes.
# The statistics are exact (no analysis_limit): sampled ones underestimate
# the rows of one (namespace, collection) and make the planner prefer the
# primary key.
ANALYZE_EVERY_WRITES = 1000
ANALYZE_MIN_SECONDS = 600.0


class DocumentSecondaryAdapterSQLite(DocumentSQL):
    """Each file transaction borrows its own connection from a small pool, so
    concurrent and nested transactions stay independent; :memory: retains one."""

    def __init__(
        self,
        path: str = "storage/documents.sqlite",
        timeout: float = 5.0,
        pool_size: int = POOL_SIZE,
    ):
        super().__init__(
            postgres=False,
            documents="abi_documents",
            collections="abi_document_collections",
            outbox="abi_document_outbox",
            sequences="abi_document_outbox_sequences",
        )
        if not path or timeout <= 0 or not math.isfinite(timeout):
            raise ValueError("path must be nonempty and timeout must be positive")
        if pool_size < 0:
            raise ValueError("pool_size must not be negative")
        if sqlite3.sqlite_version_info < (3, 38, 0):
            raise RuntimeError(
                "Document storage requires SQLite >= 3.38 with JSON support"
            )
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._path = path
        self._timeout = timeout
        self._closed = False
        self._memory_connection: sqlite3.Connection | None = None
        self._pool_size = pool_size
        self._idle: list[sqlite3.Connection] = []
        self._writes = 0
        self._analyzed_at = float("-inf")
        self._analyzing = False
        try:
            if path == ":memory:":
                self._memory_connection = self._connect()
            with self._connection() as connection:
                connection.execute("PRAGMA journal_mode=WAL")
            with self.transaction(write=True) as connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS abi_document_collections (namespace TEXT NOT NULL, name TEXT NOT NULL, spec TEXT NOT NULL, PRIMARY KEY (namespace, name))"
                )
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS abi_documents (namespace TEXT NOT NULL, collection TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY (namespace, collection, id))"
                )
                # Partitions: a column added in place (no rewrite: existing
                # rows read the default, the one partition '').
                columns = {
                    row[1]
                    for row in connection.execute("PRAGMA table_info(abi_documents)")
                }
                if "partition" not in columns:
                    connection.execute(
                        "ALTER TABLE abi_documents ADD COLUMN partition TEXT NOT NULL DEFAULT ''"
                    )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS abi_documents_partition ON abi_documents (namespace, collection, partition, id)"
                )
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS abi_document_outbox (namespace TEXT NOT NULL, partition TEXT NOT NULL, seq INTEGER NOT NULL, type TEXT NOT NULL, payload TEXT NOT NULL, delivery TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (namespace, partition, seq))"
                )
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS abi_document_outbox_sequences (namespace TEXT NOT NULL, partition TEXT NOT NULL, seq INTEGER NOT NULL, PRIMARY KEY (namespace, partition))"
                )
        except sqlite3.Error as exc:
            self.close()
            raise DocumentStorageError(
                "Cannot initialize SQLite document storage"
            ) from exc
        except BaseException:
            self.close()
            raise

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path,
            timeout=self._timeout,
            check_same_thread=False,
            isolation_level=None,
        )
        try:
            connection.create_function(
                "document_field", 2, sqlite_field, deterministic=True
            )
            connection.create_function(
                "document_json_key", 1, sqlite_legacy_json_key, deterministic=True
            )
            connection.create_function(
                "document_bytes_key", 1, encoded_bytes_sort_key, deterministic=True
            )
            connection.create_function(
                "document_json_key_v2", 1, sqlite_json_key, deterministic=True
            )
            connection.create_function(
                "document_numeric_text", 1, sqlite_numeric_text, deterministic=True
            )
            connection.create_collation("document_numeric", compare_numeric_text)
            return connection
        except BaseException:
            connection.close()
            raise

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if self._closed:
                raise DocumentStorageError("Document adapter is closed")
            if self._memory_connection is not None:
                yield self._memory_connection
                return
            connection = self._idle.pop() if self._idle else None
        if connection is None:
            connection = self._connect()
            with self._lock:
                # close() may have run while _connect() was opening this file
                # connection; re-check so a closed adapter never hands out a
                # freshly opened connection to the caller.
                if self._closed:
                    connection.close()
                    raise DocumentStorageError("Document adapter is closed")
        try:
            yield connection
        finally:
            self._release(connection)

    def _release(self, connection: sqlite3.Connection) -> None:
        """Back to the pool, unless the adapter is closed, the pool is full, or
        the connection is still inside a transaction (its rollback failed)."""
        with self._lock:
            if (
                not self._closed
                and len(self._idle) < self._pool_size
                and not connection.in_transaction
            ):
                self._idle.append(connection)
                return
        connection.close()

    def ensure_index(
        self, connection: sqlite3.Connection, name: str, statement: str
    ) -> None:
        existing = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)
        ).fetchone()
        # Repair indexes built using the old JSON-path accessor. Rebuild and
        # uniqueness validation share ensure_collection's write transaction.
        # Compared on normalized text: SQLite stores CREATE INDEX statements
        # essentially verbatim, but drops "IF NOT EXISTS" and, across
        # versions, may reformat insignificant whitespace.
        if existing is not None and self._normalized_ddl(
            existing[0]
        ) != self._normalized_ddl(statement):
            connection.execute(f"DROP INDEX {name}")
        super().ensure_index(connection, name, statement)

    @staticmethod
    def _normalized_ddl(statement: str) -> str:
        return " ".join(statement.replace(" IF NOT EXISTS", "").split())

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self._translate_errors(), self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield connection
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        if write and self._analyze_due():
            threading.Thread(
                target=self.analyze, name="document-sqlite-analyze", daemon=True
            ).start()

    def _analyze_due(self) -> bool:
        with self._lock:
            self._writes += 1
            if (
                self._analyzing
                or self._writes < ANALYZE_EVERY_WRITES
                or time.monotonic() - self._analyzed_at < ANALYZE_MIN_SECONDS
            ):
                return False
            self._writes = 0
            return True

    def ensure_collection(self, namespace: str, spec: CollectionSpec) -> None:
        super().ensure_collection(namespace, spec)
        with self._lock:
            recent = time.monotonic() - self._analyzed_at < ANALYZE_MIN_SECONDS
        if not recent:
            self.analyze()
            return
        merged = self.collection_spec(namespace, spec.name)
        self.analyze([name for name, _ in self.index_statements(namespace, merged)])

    def analyze(self, indexes: list[str] | None = None) -> None:
        """Refresh the planner statistics: of the documents table, or of the
        named indexes only. Maintenance: a failure is logged, never raised
        (the write that asked for it has committed). ANALYZE changes the
        schema cookie, so the other connections, of this pool and of other
        processes, read the new statistics at their next statement."""
        targets = ["abi_documents"] if indexes is None else indexes
        if not targets:
            return
        with self._lock:
            if indexes is None:
                if self._analyzing:
                    return
                self._analyzing = True
                self._analyzed_at = time.monotonic()
                self._writes = 0
        try:
            with self._connection() as connection:
                for target in targets:
                    connection.execute(f"ANALYZE {target}")
        except (sqlite3.Error, DocumentStorageError) as exc:
            logger.debug(f"Document SQLite ANALYZE skipped: {exc!r}")
        finally:
            if indexes is None:
                with self._lock:
                    self._analyzing = False

    @contextmanager
    def _translate_errors(self) -> Iterator[None]:
        try:
            yield
        except sqlite3.IntegrityError as exc:
            if exc.sqlite_errorcode in (
                sqlite3.SQLITE_CONSTRAINT_UNIQUE,
                sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY,
            ):
                raise UniqueViolation("Document violates a unique constraint") from exc
            raise DocumentStorageError(
                "SQLite document storage constraint failed"
            ) from exc
        except sqlite3.Error as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_ERROR:
                # The generic "SQL logic error" code covers syntax errors and
                # undefined columns: a defect in the generated SQL, not a
                # transient condition; never retry these.
                raise DocumentAdapterError(
                    "SQLite rejected a malformed document store query"
                ) from exc
            raise DocumentStorageError(
                "SQLite document storage operation failed"
            ) from exc

    def close(self) -> None:
        with self._translate_errors(), self._lock:
            self._closed = True
            # Borrowed connections are closed when they come back (_release).
            idle, self._idle = self._idle, []
            for connection in idle:
                connection.close()
            if self._memory_connection is not None:
                self._memory_connection.close()
                self._memory_connection = None
