"""Activity events stored in the Document Service.

Shared by every engine when the Document Service is (PostgreSQL), so deploys can
hand over without downtime.

Collections in the ``naas_abi_core.services.activity_log`` namespace:

- ``events``: one document per event, id ``<actor_id>#<seq, 20 digits>``.
- ``actors``: one document per actor, id ``<actor_id>``, holding ``newest_seq``.

Each actor's ``seq`` is the next number after its newest event, written
create-only: two writers never store the same ``seq``. A writer only picks n + 1
after event n is stored, so readers paging by ``seq`` never miss an event stored
late, and an actor's events are numbered 1..n without gaps.

A batch (``record_many``, and ``record``, a batch of one) is one
``put_batch``: one call to the Document Service (one NATS request when it is
remote) and one transaction. It creates each actor's events at the actor's
next seqs, in the batch's order (actors in sorted order), then moves each
actor document's ``newest_seq`` to the last of them by compare-and-set on its
version (create-only for a new actor). Everything is committed together or
not at all: readers see an actor's events of a batch at once, and the actor
document never lags behind what a batch stored. A batch larger than one
``put_batch`` (``MAX_BATCH_WRITES`` writes, about ``MAX_BATCH_BYTES``) is
stored in several, one after the other.

The newest ``seq`` and the actor document's version are kept in memory per
actor and read by key otherwise, never by scanning ``events``. When the
transaction conflicts (another writer stored an event or moved an actor
document first), nothing of it is stored: the writer reads each actor
document of the batch again, probes ``events/<actor>#<n + 1>``,
``#<n + 2>``... by key up to the first free ``seq`` (an engine of an earlier
version stores events before moving the actor document, which can lag), and
tries again, after a random pause that doubles at each conflict up to
``CONFLICT_PAUSE_MAX`` (the writer that won keeps its version and writes
again at once, the one that lost reads first: without the pause it can lose
every attempt). An actor document written before ``newest_seq`` existed is read
by the former query once; the batch then stores the field.
"""

from __future__ import annotations

import random
import threading
import time
from collections import OrderedDict
from collections.abc import Collection, Iterable, Iterator
from contextlib import ExitStack, contextmanager
from itertools import islice
from typing import Any

from naas_abi_core.services.activity_log.ActivityLogPort import (
    ActivityEvent,
    ActivityLogQuery,
    IActivityLogAdapter,
    across_filters,
    as_utc,
    event_groupings,
)
from naas_abi_core.services.document.adapters.secondary.document_codec import (
    dumps,
    encode,
)
from naas_abi_core.services.document.DocumentPort import (
    MAX_AGGREGATE_IN_VALUES,
    MAX_BATCH_WRITES,
    MAX_IN_VALUES,
    MAX_PAGE_SIZE,
    CollectionSpec,
    Document,
    DocumentNotFound,
    DocumentWrite,
    FieldSpec,
    OrderBy,
    Predicate,
    Value,
    VersionConflict,
    validate_data,
    validate_name,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.enforcement import own_storage
from naas_abi_core.utils.aggregation import Aggregation, Grouping

NAMESPACE = "naas_abi_core.services.activity_log"
EVENTS = "events"
ACTORS = "actors"
NEWEST_SEQ = "newest_seq"  # in the actor document
MAX_ATTEMPTS = 20
# After a conflict, a random pause up to FIRST * 2**attempt seconds, at most MAX:
# about 1.5 s in all before a writer gives up.
CONFLICT_PAUSE_FIRST = 0.002
CONFLICT_PAUSE_MAX = 0.1
REMEMBERED_ACTORS = 10_000  # newest seq kept in memory per actor
# The events of one ``put_batch``, by their stored JSON: well within the NATS
# broker's limit (8 MiB) once encoded, without RPC overflow.
MAX_BATCH_BYTES = 1024 * 1024
EVENTS_SPEC = CollectionSpec(
    name=EVENTS,
    fields=(
        FieldSpec(name="actor_id", type="string", indexed=True),
        FieldSpec(name="seq", type="int", indexed=True),
        FieldSpec(name="event_type", type="string", indexed=True),
        FieldSpec(name="timestamp", type="datetime", indexed=True),
    ),
)


_sleep = time.sleep  # tests replace it


def _pause_after_conflict(attempt: int) -> None:
    """Wait a random time before trying again: the writers of one actor do not
    meet again at once, and the writer that lost gets a turn."""
    _sleep(
        random.uniform(0, min(CONFLICT_PAUSE_MAX, CONFLICT_PAUSE_FIRST * 2**attempt))
    )


def _event_id(actor_id: str, seq: int) -> str:
    # The fixed-width suffix keeps ids distinct whatever the actor id contains.
    return f"{actor_id}#{seq:020d}"


def _event_data(event: ActivityEvent) -> dict[str, Value]:
    return {
        "actor_id": event.actor_id,
        "event_type": event.event_type,
        "timestamp": as_utc(event.timestamp),
        "correlation_id": event.correlation_id,
        "attributes": event.attributes,
    }


def _filters(query: ActivityLogQuery) -> list[Predicate]:
    """The type and time filters of ``query``."""
    where: list[Predicate] = []
    if query.event_type is not None:
        where.append(("event_type", "eq", query.event_type))
    if query.since is not None:
        where.append(("timestamp", "gte", as_utc(query.since)))
    if query.until is not None:
        where.append(("timestamp", "lte", as_utc(query.until)))
    return where


def _across(query: ActivityLogQuery, actors: set[str] | None) -> list[Predicate]:
    """``_filters``, and ``actors`` (None: every actor)."""
    where = _filters(query)
    if actors is not None:
        names: list[Value] = [*sorted(actors)]
        where.append(("actor_id", "in", names))
    return where


def _by_time(query: ActivityLogQuery) -> OrderBy:
    return ("timestamp", "desc" if query.newest_first else "asc")


def _event(doc: Document) -> ActivityEvent:
    return ActivityEvent(
        actor_id=doc.data["actor_id"],  # type: ignore[arg-type]
        event_type=doc.data["event_type"],  # type: ignore[arg-type]
        timestamp=doc.data["timestamp"],  # type: ignore[arg-type]
        correlation_id=doc.data.get("correlation_id"),  # type: ignore[arg-type]
        attributes=doc.data.get("attributes") or {},  # type: ignore[arg-type]
        seq=doc.data["seq"],  # type: ignore[arg-type]
    )


# One ``put_batch``: per actor, in actor order, its events' data in order.
Chunk = dict[str, list[dict[str, Value]]]


def _chunks(by_actor: dict[str, list[dict[str, Value]]]) -> Iterator[Chunk]:
    """The batch cut into ``put_batch`` calls of at most ``MAX_BATCH_WRITES``
    writes (each actor's events and its actor document) and about
    ``MAX_BATCH_BYTES``. Actors in sorted order, so that two writers lock
    rows in the same order; an actor's events stay in order, split across
    consecutive chunks when they do not fit in one."""
    chunk: Chunk = {}
    writes = size = 0
    for actor_id in sorted(by_actor):
        for data in by_actor[actor_id]:
            weight = len(dumps(encode(data)))
            extra = 1 if actor_id in chunk else 2  # a new actor: its document too
            if chunk and (
                writes + extra > MAX_BATCH_WRITES or size + weight > MAX_BATCH_BYTES
            ):
                yield chunk
                chunk, writes, size = {}, 0, 0
                extra = 2
            chunk.setdefault(actor_id, []).append(data)
            writes += extra
            size += weight
    if chunk:
        yield chunk


class ActivityLogDocumentAdapter(IActivityLogAdapter):
    def __init__(self, documents: DocumentService | None = None) -> None:
        """``documents``: bound to this adapter's namespace; the engine binds it
        through ``wire_services`` instead."""
        self._documents = documents
        self._ensured = False
        # Per actor: (newest seq known stored, actor document version). The seq
        # is never below the actor document's ``newest_seq`` at that version.
        self._newest: OrderedDict[str, tuple[int, int]] = OrderedDict()
        self._locks: dict[str, threading.Lock] = {}
        self._registry = threading.Lock()

    def wire_services(self, services: Any) -> None:
        """Bind the engine's Document Service (``CacheService`` wires the same way).

        The log's own namespace, used as the engine: callers are authorized
        on the activity log, not on its storage.
        """
        self._documents = own_storage(services.document.for_namespace(NAMESPACE))
        self._ensured = False

    def _store(self) -> DocumentService:
        documents = self._documents
        if documents is None:
            raise RuntimeError(
                "The activity log's document adapter is not wired to a Document Service"
            )
        if not self._ensured:
            documents.ensure_collection(EVENTS_SPEC)
            documents.ensure_collection(CollectionSpec(name=ACTORS))
            self._ensured = True
        return documents

    def _lock_for(self, actor_id: str) -> threading.Lock:
        with self._registry:
            return self._locks.setdefault(actor_id, threading.Lock())

    @contextmanager
    def _locked(self, actors: list[str]) -> Iterator[None]:
        """This engine's locks of ``actors``, taken in sorted order: its own
        batches never conflict with each other, nor wait on each other in a
        cycle."""
        with ExitStack() as stack:
            for actor_id in sorted(actors):
                stack.enter_context(self._lock_for(actor_id))
            yield

    def _stored_newest(self, documents: DocumentService, actor_id: str) -> int:
        """The former query, for actor documents written before ``newest_seq``:
        a scan of the actor's events on backends without a matching index."""
        newest = documents.find(
            EVENTS,
            where=[("actor_id", "eq", actor_id)],
            order_by=("seq", "desc"),
            limit=1,
        ).items
        return int(newest[0].data["seq"]) if newest else 0  # type: ignore[arg-type]

    def _read_actor(self, documents: DocumentService, actor_id: str) -> tuple[int, int]:
        """The actor document's ``newest_seq`` and version, read by key; ``(0,
        0)`` for an actor without one (the batch creates it). A document
        written before ``newest_seq`` is given it by the next batch."""
        try:
            document = documents.get(ACTORS, actor_id)
        except DocumentNotFound:
            return 0, 0
        stored = document.data.get(NEWEST_SEQ)
        if type(stored) is int:
            return stored, document.version
        return self._stored_newest(documents, actor_id), document.version

    def _catch_up(
        self, documents: DocumentService, actor_id: str, known: int
    ) -> tuple[int, int]:
        """After a conflict: the newest stored seq (at least ``known``, a seq
        known stored), from the actor document then by key past it, and the
        actor document's version."""
        stored, version = self._read_actor(documents, actor_id)
        newest = max(stored, known)
        while documents.exists(EVENTS, _event_id(actor_id, newest + 1)):
            newest += 1
        return newest, version

    def _remember(self, actor_id: str, state: tuple[int, int]) -> None:
        with self._registry:
            self._newest[actor_id] = state
            self._newest.move_to_end(actor_id)
            while len(self._newest) > REMEMBERED_ACTORS:
                self._newest.popitem(last=False)

    def _known(self, documents: DocumentService, actor_id: str) -> tuple[int, int]:
        with self._registry:
            state = self._newest.get(actor_id)
        return state or self._read_actor(documents, actor_id)

    def record(self, event: ActivityEvent) -> None:
        self.record_many([event])

    def record_many(self, events: list[ActivityEvent]) -> None:
        """The batch in one ``put_batch`` (more past its limits): each actor's
        events at its next seqs, in order, and its actor document moved once.
        An event the store would refuse (``ValueError``) keeps no other out;
        the first error is raised once the others are stored."""
        documents = self._store()
        by_actor: dict[str, list[dict[str, Value]]] = {}
        error: Exception | None = None
        for event in events:
            data = _event_data(event)
            try:
                # What the Document Service checks: the ids, then the values
                # against the collection's declared types.
                validate_name(event.actor_id)
                validate_data({**data, "seq": 0}, EVENTS_SPEC)
            except ValueError as exc:
                error = error or exc
                continue
            by_actor.setdefault(event.actor_id, []).append(data)
        for chunk in _chunks(by_actor):
            try:
                self._record_chunk(documents, chunk)
            except Exception as exc:  # noqa: BLE001 - the next chunks still record
                error = error or exc
        if error is not None:
            raise error

    def _record_chunk(self, documents: DocumentService, chunk: Chunk) -> None:
        """One transaction: each actor's events create-only at its next seqs,
        then each actor document by compare-and-set. On a conflict, nothing
        is stored: catch up by key and try again."""
        actors = list(chunk)
        with self._locked(actors):
            states = {actor_id: self._known(documents, actor_id) for actor_id in actors}
            for attempt in range(MAX_ATTEMPTS):
                writes: list[DocumentWrite] = []
                moved: list[DocumentWrite] = []  # the actor documents, after
                newest_of: list[int] = []  # each one's new newest seq
                for actor_id, batch in chunk.items():
                    newest, version = states[actor_id]
                    for data in batch:
                        newest += 1
                        writes.append(
                            DocumentWrite(
                                EVENTS,
                                _event_id(actor_id, newest),
                                {**data, "seq": newest},
                                if_version=0,
                            )
                        )
                    newest_of.append(newest)
                    moved.append(
                        DocumentWrite(
                            ACTORS,
                            actor_id,
                            {"actor_id": actor_id, NEWEST_SEQ: newest},
                            if_version=version,
                        )
                    )
                # The events first (one INSERT on the SQL stores), then the
                # actor documents: every writer touches rows in this order.
                writes.extend(moved)
                try:
                    versions = documents.put_batch(writes)
                except VersionConflict:  # another writer first: nothing stored
                    _pause_after_conflict(attempt)
                    states = {
                        actor_id: self._catch_up(
                            documents, actor_id, states[actor_id][0]
                        )
                        for actor_id in actors
                    }
                    continue
                for write, newest, version in zip(
                    moved, newest_of, versions[-len(moved) :], strict=True
                ):
                    self._remember(write.id, (newest, version))
                return
            raise RuntimeError(
                f"Could not record activity events for {len(actors)} actors: "
                f"{MAX_ATTEMPTS} concurrent writes in a row"
            )

    def query(
        self, actor_id: str, query: ActivityLogQuery | None = None
    ) -> list[ActivityEvent]:
        query = query or ActivityLogQuery()
        if query.limit is not None and query.limit <= 0:
            return []
        where: list[Predicate] = [("actor_id", "eq", actor_id), *_filters(query)]
        if query.before_seq is not None:
            where.append(("seq", "lt", query.before_seq))
        if query.after_seq is not None:
            where.append(("seq", "gt", query.after_seq))
        batch = min(query.limit or 500, MAX_PAGE_SIZE)
        documents = self._store().iterate(
            EVENTS,
            where=where,
            order_by=("seq", "desc" if query.newest_first else "asc"),
            batch=batch,
        )
        return [_event(doc) for doc in islice(documents, query.limit)]

    @contextmanager
    def query_across(
        self,
        query: ActivityLogQuery | None = None,
        actors: Collection[str] | None = None,
    ) -> Iterator[Iterator[ActivityEvent]]:
        """Every actor's events in one query ordered by ``timestamp``, read a
        page at a time: the frame is a range of the ``timestamp`` index, not a
        scan of each actor's log. Ties are in id order (``<actor>#<seq>``)."""
        query = across_filters(query)
        wanted = None if actors is None else set(actors)
        if (query.limit is not None and query.limit <= 0) or wanted == set():
            yield iter(())
            return
        # More actors than a page's filter can name: read them all, keep those.
        nameable = wanted is None or len(wanted) <= MAX_IN_VALUES
        documents = self._store().iterate(
            EVENTS,
            where=_across(query, wanted if nameable else None),
            order_by=_by_time(query),
            batch=min(query.limit or MAX_PAGE_SIZE, MAX_PAGE_SIZE),
        )
        events = (
            _event(doc)
            for doc in documents
            if wanted is None or doc.data["actor_id"] in wanted
        )
        yield islice(events, query.limit)

    def aggregate(
        self,
        groupings: Iterable[Grouping],
        query: ActivityLogQuery | None = None,
        actors: Collection[str] | None = None,
    ) -> Aggregation:
        """The Document Service's own ``aggregate``, on the range of the
        ``timestamp`` index ``query_across`` reads: no event leaves the store.
        More actors than one filter can name are read and folded here."""
        query = across_filters(query)
        groupings = event_groupings(groupings)
        wanted = None if actors is None else set(actors)
        if (
            (query.limit is not None and query.limit <= 0)
            or wanted == set()
            or (wanted is not None and len(wanted) > MAX_AGGREGATE_IN_VALUES)
        ):
            return super().aggregate(groupings, query, wanted)
        return self._store().aggregate(
            EVENTS,
            groupings,
            where=_across(query, wanted),
            order_by=_by_time(query),
            limit=query.limit,
        )

    def list_actors(self) -> list[str]:
        return [doc.id for doc in self._store().iterate(ACTORS)]

    def job_owners(self, services: Any) -> dict[str, Any]:
        """``activity_log_migrate``, the copy of the per-actor SQLite logs this
        adapter replaced (``Engine.job_owners`` collects these from adapters)."""
        if not services.document_available():
            return {}
        from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSqliteCopy import (
            ACTIVITY_LOG_JOBS_OWNER,
            ActivityLogCopyJobs,
        )

        return {
            ACTIVITY_LOG_JOBS_OWNER: ActivityLogCopyJobs(
                self, own_storage(services.document.for_namespace(NAMESPACE))
            )
        }

    def shutdown(self) -> None:
        """Nothing to release: the Document Service belongs to the engine."""
