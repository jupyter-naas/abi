from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from threading import Thread
from typing import Any


class EventNotFoundError(Exception):
    pass


class InvalidEventError(Exception):
    """Raised when a published object is not a LogProcess subclass instance."""


class EventQueryTimeoutError(Exception):
    """A read of the log gave up past its deadline (or found no free
    connection in time): narrower bounds (period, type, filters) read less.
    Over NATS: ``QUERY_TIMEOUT``."""


@dataclass(frozen=True)
class StoredEvent:
    """Adapter-level representation of a persisted event.

    The service layer round-trips this back to an onto2py instance using the
    class IRI (`event_type`) to look up the target Python class.
    """

    id: str            # instance IRI (the LogProcess instance's _uri)
    event_type: str    # class IRI (the LogProcess subclass's _class_uri)
    seq: int           # global monotonic sequence
    timestamp: str     # ISO 8601
    payload: bytes     # serialized RDF graph (n-triples)


@dataclass(frozen=True)
class NewEvent:
    """An event to append, already serialized: what ``append`` takes, as one
    value, for ``append_many``."""

    event_id: str
    event_type: str
    timestamp: str
    payload: bytes


@dataclass(frozen=True)
class EventTypeSummary:
    """One event type present in the log (admin views, tooling)."""

    event_type: str      # class IRI
    count: int           # events of this type currently stored
    last_seq: int        # seq of the newest one
    last_timestamp: str  # its ISO 8601 timestamp


STREAM_PAGE = 500  # events per page read by the default ``query_stream``


class IEventAdapter(ABC):
    """Secondary port: durable event log."""

    @abstractmethod
    def append(
        self,
        event_id: str,
        event_type: str,
        timestamp: str,
        payload: bytes,
    ) -> StoredEvent:
        """Persist one event. Returns the stored record with its assigned `seq`."""

    @abstractmethod
    def append_many(self, events: Sequence[NewEvent]) -> list[StoredEvent]:
        """Persist ``events`` in one transaction, in order: all or none. Returns
        them stored, with the ``seq`` each was given (ascending). A batch writer
        (IAM's action log, #1865) uses it: one call and one commit per batch."""

    @abstractmethod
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
        """Read events matching the filters.

        Ordered by `seq` ascending by default; pass ``newest_first=True`` to order
        descending so ``limit`` returns the most recent N matching rows.

        ``json_filter`` is an EventBridge-style dict translated by the adapter
        into backend-native pushdown (SQLite JSON1 for the SQLite adapter).
        ``search`` is a case-insensitive substring matched against the raw payload
        text (keys and values).
        """

    @contextmanager
    def query_stream(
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
    ) -> Iterator[Iterator[StoredEvent]]:
        """``query``, read as the caller iterates, inside the block.

        Same filters and order as ``query``. The highest ``seq`` is pinned
        when the block opens: events appended while it is read are not
        included, so the stream always ends. This default reads
        ``STREAM_PAGE`` events at a time, paging on ``seq``; memory holds one
        page.
        """
        upper = self.max_seq(event_type=event_type)
        if until_seq is not None:
            upper = min(upper, until_seq)
        yield self._paged(
            event_type,
            since_seq,
            upper,
            since_timestamp,
            until_timestamp,
            json_filter,
            limit,
            newest_first,
            search,
        )

    def _paged(
        self,
        event_type: str | None,
        since_seq: int | None,
        until_seq: int,
        since_timestamp: str | None,
        until_timestamp: str | None,
        json_filter: dict | None,
        limit: int | None,
        newest_first: bool,
        search: str | None,
    ) -> Iterator[StoredEvent]:
        remaining = limit
        while remaining is None or remaining > 0:
            page = STREAM_PAGE if remaining is None else min(STREAM_PAGE, remaining)
            rows = self.query(
                event_type=event_type,
                since_seq=since_seq,
                until_seq=until_seq,
                since_timestamp=since_timestamp,
                until_timestamp=until_timestamp,
                json_filter=json_filter,
                limit=page,
                newest_first=newest_first,
                search=search,
            )
            yield from rows
            if len(rows) < page:
                return
            if remaining is not None:
                remaining -= len(rows)
            if newest_first:
                until_seq = rows[-1].seq - 1
            else:
                since_seq = rows[-1].seq

    @abstractmethod
    def max_seq(self, event_type: str | None = None) -> int:
        """Return the highest `seq` currently stored (0 if empty).

        Used by iterators to capture a snapshot upper bound at start of
        iteration so that events appended during iteration are not included.
        """

    @abstractmethod
    def list_event_types(self) -> list[EventTypeSummary]:
        """Every event type with at least one stored event, ordered by type IRI."""

    @abstractmethod
    def get_cursor(self, consumer_id: str, event_type: str) -> int:
        """Return last delivered seq for (consumer_id, event_type). 0 if unset."""

    @abstractmethod
    def set_cursor(self, consumer_id: str, event_type: str, last_seq: int) -> None:
        """Set last delivered seq for (consumer_id, event_type).

        Used to seek a consumer to a known position (for example the current
        max seq) without draining events. ``last_seq`` may be lower than the
        stored cursor — that is how a reset event log is repaired after
        ``seq`` restarts from 1 while the cursor row still holds an old value.
        """

    @abstractmethod
    def query_for_consumer(
        self,
        consumer_id: str,
        event_type: str,
        limit: int | None = None,
        json_filter: dict | None = None,
    ) -> list[StoredEvent]:
        """Return events with seq > cursor, then advance cursor to the last seq read.

        Atomic: the cursor advance happens in the same transaction as the read,
        so a crashed caller cannot skip events — at-most-once delivery only if
        the caller processes successfully after this returns.

        ``json_filter`` is an EventBridge-style dict (same syntax as
        :meth:`query`) pushed down into the read; only matching events count
        against ``limit`` and advance the cursor.

        The cursor advances to the last *matching* seq, so non-matching events
        below it (interior or not) are skipped permanently. A given
        ``(consumer_id, event_type)`` MUST therefore be drained with a stable
        filter for its lifetime: the filter is not part of the cursor key, so
        changing or dropping it permanently loses whatever a prior filter
        skipped.
        """


class IEventService(ABC):
    """Primary port: event publishing, querying, and live subscription."""

    @abstractmethod
    def publish(self, event: Any) -> StoredEvent:
        """Persist `event` (a LogProcess subclass instance) and broadcast on the bus.

        Raises `InvalidEventError` if `event` is not a LogProcess subclass instance.
        """

    @abstractmethod
    def emit(self, event: Any) -> StoredEvent | None:
        """A kernel service's own audit event: stamped with the call's user,
        appended as the engine, never raising (None when it could not be kept)."""

    @abstractmethod
    def query(
        self,
        event_class: type | None = None,
        since_seq: int | None = None,
        until_seq: int | None = None,
        since_timestamp: str | None = None,
        until_timestamp: str | None = None,
        filter: dict | None = None,
        limit: int | None = None,
        newest_first: bool = False,
        search: str | None = None,
    ) -> list[Any]:
        """Return reconstructed event instances matching the filters.

        ``newest_first=True`` orders by ``seq`` descending so ``limit`` yields the
        most recent N matches. ``search`` is a case-insensitive substring match
        over the raw payload text.
        """

    @abstractmethod
    def query_stream(
        self,
        event_class: type | None = None,
        since_seq: int | None = None,
        until_seq: int | None = None,
        since_timestamp: str | None = None,
        until_timestamp: str | None = None,
        filter: dict | None = None,
        limit: int | None = None,
        newest_first: bool = False,
        search: str | None = None,
    ) -> AbstractContextManager[Iterator[Any]]:
        """:meth:`query`, reconstructed as the caller iterates, inside the
        block; memory holds one page or frame. Events appended after the block
        opened are not included (``IEventAdapter.query_stream``)."""

    @abstractmethod
    def event_types(self) -> list[EventTypeSummary]:
        """Every event type present in the log, with counts, by type IRI."""

    @abstractmethod
    def query_stored(
        self,
        event_type: str | None = None,
        since_seq: int | None = None,
        until_seq: int | None = None,
        limit: int | None = None,
        newest_first: bool = False,
        search: str | None = None,
        *,
        since_timestamp: str | None = None,
        until_timestamp: str | None = None,
        filter: dict | None = None,
    ) -> list[StoredEvent]:
        """Raw stored records, filtered by type IRI (no event class needed).

        For admin views and tools that must read any type, including ones
        whose Python class is not importable here, and for the NATS endpoint.
        Same ordering, bounds and filters as :meth:`query` (``since_seq``
        exclusive, ``until_seq`` inclusive).
        """

    @abstractmethod
    def query_stored_stream(
        self,
        event_type: str | None = None,
        since_seq: int | None = None,
        until_seq: int | None = None,
        limit: int | None = None,
        newest_first: bool = False,
        search: str | None = None,
        *,
        since_timestamp: str | None = None,
        until_timestamp: str | None = None,
        filter: dict | None = None,
    ) -> AbstractContextManager[Iterator[StoredEvent]]:
        """:meth:`query_stored`, read as the caller iterates, inside the block."""

    @abstractmethod
    def append_stored(
        self, event_id: str, event_type: str, timestamp: str, payload: bytes
    ) -> StoredEvent:
        """Append an event already serialized by a remote ``publish``.

        Its publisher stamped it and broadcasts it on its own bus, so this
        only makes it durable: nothing is broadcast here.
        """

    @abstractmethod
    def append_stored_many(self, events: Sequence[NewEvent]) -> list[StoredEvent]:
        """``append_stored`` for several events, in one transaction: all are
        appended or none. The caller needs ``event:Append`` on each event's type."""

    @abstractmethod
    def publish_many(self, events: Sequence[Any]) -> list[StoredEvent]:
        """``publish`` for several events (LogProcess instances), stored in one
        call and one transaction, then broadcast one by one. Each is stamped
        from the current call where it does not say otherwise, so a batch writer
        sets the fields of the call each event belongs to before it queues it."""

    @abstractmethod
    def max_seq(self, event_type: str | None = None) -> int:
        """The highest ``seq`` in the log, of ``event_type`` if given; 0 if none."""

    @abstractmethod
    def get_cursor(self, consumer_id: str, event_type: str) -> int:
        """The last ``seq`` ``consumer_id`` read of ``event_type``; 0 if none."""

    @abstractmethod
    def set_cursor(self, consumer_id: str, event_type: str, last_seq: int) -> None:
        """Move ``consumer_id``'s cursor on ``event_type`` to ``last_seq``."""

    @abstractmethod
    def query_stored_for_consumer(
        self,
        consumer_id: str,
        event_type: str,
        limit: int | None = None,
        filter: dict | None = None,
    ) -> list[StoredEvent]:
        """Raw records of ``event_type`` after the consumer's cursor, advancing it
        (``IEventAdapter.query_for_consumer``)."""

    @abstractmethod
    def get_stored(self, seq: int) -> StoredEvent:
        """The raw record with this ``seq``; ``EventNotFoundError`` if none."""

    @abstractmethod
    def iter_query(
        self,
        event_class: type | None = None,
        since_seq: int | None = None,
        since_timestamp: str | None = None,
        until_timestamp: str | None = None,
        filter: dict | None = None,
        limit: int | None = None,
        batch_size: int = 500,
    ) -> Iterator[Any]:
        """Stream events matching the filters as reconstructed instances.

        Snapshot semantics: the iterator captures the current max `seq` at the
        first call and stops once it has yielded everything up to that point.
        Events appended **during iteration are not included** — call again to
        pick them up. This guarantees deterministic termination.
        """

    @abstractmethod
    def query_for_consumer(
        self,
        consumer_id: str,
        event_class: type,
        limit: int | None = None,
        filter: dict | None = None,
    ) -> list[Any]:
        """Return undelivered events for `consumer_id` and advance the cursor.

        ``filter`` is an EventBridge-style dict pushed down into the read; only
        matching events count against ``limit`` and advance the cursor.

        WARNING: the cursor is keyed by ``(consumer_id, event_class)`` and does
        not include the filter. The cursor advances past non-matching events, so
        a given ``consumer_id`` must use a *stable* filter for its lifetime —
        draining it later with a different filter (or none) permanently skips the
        events that did not match the earlier filter.
        """

    @abstractmethod
    def iter_query_for_consumer(
        self,
        consumer_id: str,
        event_class: type,
        limit: int | None = None,
        batch_size: int = 500,
        filter: dict | None = None,
    ) -> Iterator[Any]:
        """Stream undelivered events for `consumer_id`, advancing the cursor.

        Drains all currently-pending events in batches of `batch_size`. The
        cursor is advanced per batch (same atomic semantics as `query_for_consumer`).
        Stops when the consumer is caught up.

        ``filter`` follows the same pushdown and stable-filter-per-consumer
        contract as :meth:`query_for_consumer` — see its warning.
        """

    @abstractmethod
    def subscribe(
        self,
        event_class: type,
        callback: Callable[[Any], None],
        filter: dict | None = None,
    ) -> Thread:
        """Subscribe to live events of `event_class` via the bus.

        Live-only — does not replay history. Use `query_for_consumer` for catch-up.
        ``filter`` is an EventBridge-style dict evaluated client-side.
        """
