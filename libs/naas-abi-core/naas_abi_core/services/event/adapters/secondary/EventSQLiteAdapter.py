"""SQLite-backed durable event log.

Single-file SQLite database in WAL mode. One `events` table for the durable
log and one `consumer_cursors` table for per-(consumer_id, event_type) read
positions used by `query_for_consumer`.
"""

from __future__ import annotations

import datetime
import os
import queue
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from naas_abi_core.services.event.EventFilter import build_where
from naas_abi_core.services.event.EventPort import (
    EventQueryTimeoutError,
    EventTypeSummary,
    IEventAdapter,
    NewEvent,
    StoredEvent,
)

# A read gives up past this many seconds (``EventQueryTimeoutError``): a search
# over the whole log must not run for a minute while its caller has gone.
DEFAULT_READ_TIMEOUT_SECONDS = 10.0
# Reads run on their own connections, at most this many at once.
DEFAULT_READ_CONNECTIONS = 4
# The read deadline is checked every this many SQLite VM steps.
_PROGRESS_STEPS = 10_000
# How many windows' first seq (``_seq_floor``) are remembered.
_SEQ_FLOORS = 256

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    id         TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL,
    timestamp  TEXT NOT NULL,
    payload    BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_type_seq  ON events(event_type, seq);
CREATE INDEX IF NOT EXISTS idx_events_timestamp ON events(timestamp);

CREATE TABLE IF NOT EXISTS consumer_cursors (
    consumer_id TEXT NOT NULL,
    event_type  TEXT NOT NULL,
    last_seq    INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (consumer_id, event_type)
);
"""


def _in_memory(db_path: str) -> bool:
    return db_path == ":memory:" or db_path == "" or "mode=memory" in db_path


class EventSQLiteAdapter(IEventAdapter):
    """Writes go through one connection, one at a time (``_lock``). Reads run on
    read-only connections of their own (WAL lets them read while a write
    commits), so a slow read never holds an append back; each read gives up
    after ``read_timeout_seconds`` (None: never) with ``EventQueryTimeoutError``.
    An in-memory database has one connection: its reads take the write lock."""

    def __init__(
        self,
        db_path: str,
        read_timeout_seconds: float | None = DEFAULT_READ_TIMEOUT_SECONDS,
        read_connections: int = DEFAULT_READ_CONNECTIONS,
    ):
        if read_timeout_seconds is not None and not read_timeout_seconds > 0:
            raise ValueError("read_timeout_seconds must be positive, or None")
        if read_connections < 1:
            raise ValueError("read_connections must be at least 1")
        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._db_path = db_path
        # check_same_thread=False because the adapter may be called from
        # publisher and consumer threads; we serialize writes ourselves.
        self._conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._conn.executescript(_SCHEMA)
        self._read_timeout = read_timeout_seconds
        self._shared_reads = _in_memory(db_path)
        self._max_readers = read_connections
        self._readers: queue.LifoQueue[sqlite3.Connection] = queue.LifoQueue()
        self._opened: list[sqlite3.Connection] = []
        self._readers_lock = threading.Lock()
        self._closed = False
        self._seq_floors: OrderedDict[str, int] = OrderedDict()
        self._seq_floors_lock = threading.Lock()

    def close(self) -> None:
        with self._readers_lock:
            self._closed = True
            readers, self._opened = self._opened, []
        for reader in readers:
            reader.close()
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # reads: their own connections, under a deadline
    # ------------------------------------------------------------------

    def _open_reader(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self._db_path, check_same_thread=False, isolation_level=None
        )
        conn.execute("PRAGMA query_only=ON;")
        return conn

    def _take_reader(self) -> sqlite3.Connection:
        try:
            return self._readers.get_nowait()
        except queue.Empty:
            pass
        with self._readers_lock:
            if self._closed:
                raise sqlite3.ProgrammingError("the event log is closed")
            if len(self._opened) < self._max_readers:
                reader = self._open_reader()
                self._opened.append(reader)
                return reader
        try:
            return self._readers.get(timeout=self._read_timeout)
        except queue.Empty:
            raise EventQueryTimeoutError(
                f"the event log is busy: {self._max_readers} reads already run"
            ) from None

    @contextmanager
    def _reading(self) -> Iterator[sqlite3.Connection]:
        """A connection to read with, under the read deadline: the statements
        run in the block (fetch included) stop past it."""
        if self._shared_reads:
            with self._lock, self._deadline(self._conn):
                yield self._conn
            return
        conn = self._take_reader()
        try:
            with self._deadline(conn):
                yield conn
        finally:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            self._readers.put(conn)

    @contextmanager
    def _deadline(self, conn: sqlite3.Connection) -> Iterator[None]:
        if self._read_timeout is None:
            yield
            return
        give_up_at = time.monotonic() + self._read_timeout
        conn.set_progress_handler(
            lambda: 1 if time.monotonic() > give_up_at else 0, _PROGRESS_STEPS
        )
        try:
            yield
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc) and time.monotonic() > give_up_at:
                raise EventQueryTimeoutError(
                    f"the read took more than {self._read_timeout:g} s: "
                    "narrow its period or its filters"
                ) from exc
            raise
        finally:
            conn.set_progress_handler(None, 0)

    # ------------------------------------------------------------------
    # append
    # ------------------------------------------------------------------

    def append(
        self,
        event_id: str,
        event_type: str,
        timestamp: str,
        payload: bytes,
    ) -> StoredEvent:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO events (id, event_type, timestamp, payload) "
                "VALUES (?, ?, ?, ?)",
                (event_id, event_type, timestamp, payload),
            )
            seq = cur.lastrowid
        assert seq is not None, "sqlite did not assign a seq on INSERT"
        return StoredEvent(
            id=event_id,
            event_type=event_type,
            seq=seq,
            timestamp=timestamp,
            payload=payload,
        )

    def append_many(self, events: Sequence[NewEvent]) -> list[StoredEvent]:
        stored: list[StoredEvent] = []
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                for event in events:
                    cur = self._conn.execute(
                        "INSERT INTO events (id, event_type, timestamp, payload) "
                        "VALUES (?, ?, ?, ?)",
                        (
                            event.event_id,
                            event.event_type,
                            event.timestamp,
                            event.payload,
                        ),
                    )
                    seq = cur.lastrowid
                    assert seq is not None, "sqlite did not assign a seq on INSERT"
                    stored.append(
                        StoredEvent(
                            id=event.event_id,
                            event_type=event.event_type,
                            seq=seq,
                            timestamp=event.timestamp,
                            payload=event.payload,
                        )
                    )
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")
        return stored

    # ------------------------------------------------------------------
    # query
    # ------------------------------------------------------------------

    def query(
        self,
        event_type: str | None = None,
        since_seq: int | None = None,
        until_seq: int | None = None,
        since_timestamp: str | None = None,
        until_timestamp: str | None = None,
        json_filter: dict | None = None,
        limit: int | None = None,
        newest_first: bool = False,
        search: str | None = None,
    ) -> list[StoredEvent]:
        """Read events matching the given filters.

        ``newest_first`` controls ordering: by default rows come back oldest-first
        (``seq ASC``) — the order cursor-based readers rely on. Pass
        ``newest_first=True`` to order ``seq DESC`` so ``limit`` yields the *most
        recent* N matching rows (e.g. "last 100 of this type") rather than the
        oldest N. The composite ``(event_type, seq)`` index serves both directions.

        ``search`` is a case-insensitive substring matched against the raw JSON
        payload text (keys and values) — a server-side equivalent of the admin
        viewer's previous client-side ``JSON.stringify(...).includes()``. LIKE
        wildcards in the term are escaped so they match literally.
        """
        clauses: list[str] = []
        params: list[object] = []
        if event_type is not None:
            clauses.append("event_type = ?")
            params.append(event_type)
        if since_seq is not None:
            clauses.append("seq > ?")
            params.append(since_seq)
        if until_seq is not None:
            clauses.append("seq <= ?")
            params.append(until_seq)
        if since_timestamp is not None:
            floor = self._seq_floor(since_timestamp)
            if floor is None:
                return []  # no event of the window
            clauses.append("timestamp >= ?")
            params.append(since_timestamp)
            # The same bound on seq: a scan by seq stops at the window's start
            # instead of reading the whole log when too few events match.
            clauses.append("seq >= ?")
            params.append(floor)
        if until_timestamp is not None:
            clauses.append("timestamp <= ?")
            params.append(until_timestamp)
        if json_filter:
            where_sql, where_params = build_where(json_filter, column="payload")
            if where_sql:
                clauses.append(where_sql)
                params.extend(where_params)
        if search:
            # Escape LIKE metacharacters so the term matches literally.
            like = (
                search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            )
            clauses.append("CAST(payload AS TEXT) LIKE ? ESCAPE '\\'")
            params.append(f"%{like}%")

        sql = "SELECT id, event_type, seq, timestamp, payload FROM events"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY seq DESC" if newest_first else " ORDER BY seq ASC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)

        with self._reading() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            StoredEvent(id=r[0], event_type=r[1], seq=r[2], timestamp=r[3], payload=r[4])
            for r in rows
        ]

    def _seq_floor(self, since_timestamp: str) -> int | None:
        """The seq of the first event at or after ``since_timestamp`` (None:
        none yet), found on the timestamp index: exact even when timestamps
        are out of seq order. Once found it never changes (a later append has
        a higher seq; this log deletes nothing), so it is remembered: a
        stream's pages look it up once."""
        with self._seq_floors_lock:
            floor = self._seq_floors.get(since_timestamp)
            if floor is not None:
                self._seq_floors.move_to_end(since_timestamp)
                return floor
        with self._reading() as conn:
            row = conn.execute(
                "SELECT MIN(seq) FROM events WHERE timestamp >= ?", (since_timestamp,)
            ).fetchone()
        if not row or row[0] is None:
            return None
        floor = int(row[0])
        with self._seq_floors_lock:
            self._seq_floors[since_timestamp] = floor
            while len(self._seq_floors) > _SEQ_FLOORS:
                self._seq_floors.popitem(last=False)
        return floor

    def max_seq(self, event_type: str | None = None) -> int:
        if event_type is None:
            sql = "SELECT COALESCE(MAX(seq), 0) FROM events"
            params: tuple = ()
        else:
            sql = "SELECT COALESCE(MAX(seq), 0) FROM events WHERE event_type = ?"
            params = (event_type,)
        with self._reading() as conn:
            row = conn.execute(sql, params).fetchone()
        return int(row[0]) if row else 0

    def list_event_types(self) -> list[EventTypeSummary]:
        # Served by idx_events_type_seq: one index range per type.
        with self._reading() as conn:
            rows = conn.execute(
                "SELECT event_type, COUNT(*), MAX(seq) FROM events "
                "GROUP BY event_type ORDER BY event_type"
            ).fetchall()
            last = {
                r[0]: r[1]
                for r in conn.execute(
                    "SELECT seq, timestamp FROM events WHERE seq IN "
                    "(SELECT MAX(seq) FROM events GROUP BY event_type)"
                ).fetchall()
            }
        return [
            EventTypeSummary(
                event_type=r[0],
                count=int(r[1]),
                last_seq=int(r[2]),
                last_timestamp=last.get(r[2], ""),
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # cursor / per-consumer
    # ------------------------------------------------------------------

    def get_cursor(self, consumer_id: str, event_type: str) -> int:
        with self._reading() as conn:
            row = conn.execute(
                "SELECT last_seq FROM consumer_cursors "
                "WHERE consumer_id = ? AND event_type = ?",
                (consumer_id, event_type),
            ).fetchone()
        return int(row[0]) if row else 0

    def set_cursor(self, consumer_id: str, event_type: str, last_seq: int) -> None:
        if last_seq < 0:
            raise ValueError(f"last_seq must be >= 0, got {last_seq}")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._upsert_cursor(consumer_id, event_type, last_seq)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def _upsert_cursor(
        self, consumer_id: str, event_type: str, last_seq: int
    ) -> None:
        self._conn.execute(
            "INSERT INTO consumer_cursors (consumer_id, event_type, last_seq, updated_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(consumer_id, event_type) DO UPDATE SET "
            "  last_seq = excluded.last_seq, "
            "  updated_at = excluded.updated_at",
            (
                consumer_id,
                event_type,
                last_seq,
                datetime.datetime.now(datetime.UTC).isoformat(),
            ),
        )

    def query_for_consumer(
        self,
        consumer_id: str,
        event_type: str,
        limit: int | None = None,
        json_filter: dict | None = None,
    ) -> list[StoredEvent]:
        # Translate the filter BEFORE BEGIN IMMEDIATE: build_where is pure
        # string work that can raise FilterError on a malformed filter, and we
        # don't want a bad filter to abort a transaction or hold the write lock
        # — it should fail fast as a plain caller error.
        #
        # Pushdown payload filter (EventBridge-style) so the per-tick `limit`
        # budget and the cursor advance only over events the consumer wants.
        # CURSOR SEMANTICS: the cursor advances to the last *matching* seq read,
        # so ANY non-matching event whose seq is below a matching one — interior
        # or not — is skipped *permanently* for this consumer (the cursor never
        # moves backward). Only non-matching events ABOVE the last match stay
        # pending. The filter predicate is an unindexed JSON extraction
        # (`payload ->> '$.path'`), so a long trailing run of non-matching
        # events is fully re-scanned on every tick until a matching event
        # advances the cursor past them — not free. And because the cursor key
        # is (consumer_id, event_type) and does NOT include the filter, a
        # consumer_id MUST use a stable filter for its lifetime; draining it
        # with a different filter (or none) permanently drops whatever an
        # earlier filter skipped.
        where_sql = ""
        where_params: list[object] = []
        if json_filter:
            where_sql, where_params = build_where(json_filter, column="payload")

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT last_seq FROM consumer_cursors "
                    "WHERE consumer_id = ? AND event_type = ?",
                    (consumer_id, event_type),
                ).fetchone()
                last_seq = int(row[0]) if row else 0

                sql = (
                    "SELECT id, event_type, seq, timestamp, payload FROM events "
                    "WHERE event_type = ? AND seq > ?"
                )
                params: list[object] = [event_type, last_seq]
                if where_sql:
                    sql += " AND " + where_sql
                    params.extend(where_params)
                sql += " ORDER BY seq ASC"
                if limit is not None:
                    sql += " LIMIT ?"
                    params.append(limit)
                rows = self._conn.execute(sql, params).fetchall()

                if rows:
                    self._upsert_cursor(consumer_id, event_type, rows[-1][2])
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return [
            StoredEvent(id=r[0], event_type=r[1], seq=r[2], timestamp=r[3], payload=r[4])
            for r in rows
        ]
