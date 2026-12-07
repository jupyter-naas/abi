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

A batch (``record_many``) keeps these rules: each actor's events are stored
one at a time, in the batch's order, each create-only at the next free ``seq``
and only once the one before it is stored (another writer's events may fall
in between). The actor document is moved once per actor and batch, after its
last event, so it lags by up to the batch's size meanwhile.

The newest ``seq`` is read by key, never by scanning ``events``. After storing
event n (the last of its batch), the writer moves the actor document's
``newest_seq`` to n by compare-and-set on its version, never backwards. The
actor document can lag (another writer stored events and has not moved it
yet, or stopped in between): on a conflict, the writer reads the actor
document again and probes ``events/<actor>#<n + 1>``, ``#<n + 2>``... by key
up to the first free ``seq``. An actor document written before ``newest_seq``
existed is read by the former query once, then holds the field.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from datetime import UTC, datetime
from itertools import islice
from typing import Any

from naas_abi_core.services.activity_log.ActivityLogPort import (
    ActivityEvent,
    ActivityLogQuery,
    IActivityLogAdapter,
)
from naas_abi_core.services.document.DocumentPort import (
    MAX_PAGE_SIZE,
    CollectionSpec,
    DocumentNotFound,
    FieldSpec,
    Predicate,
    Value,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.enforcement import own_storage

NAMESPACE = "naas_abi_core.services.activity_log"
EVENTS = "events"
ACTORS = "actors"
NEWEST_SEQ = "newest_seq"  # in the actor document
MAX_ATTEMPTS = 20
REMEMBERED_ACTORS = 10_000  # newest seq kept in memory per actor


def _event_id(actor_id: str, seq: int) -> str:
    # The fixed-width suffix keeps ids distinct whatever the actor id contains.
    return f"{actor_id}#{seq:020d}"


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _event_data(event: ActivityEvent) -> dict[str, Value]:
    return {
        "actor_id": event.actor_id,
        "event_type": event.event_type,
        "timestamp": _utc(event.timestamp),
        "correlation_id": event.correlation_id,
        "attributes": event.attributes,
    }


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
            documents.ensure_collection(
                CollectionSpec(
                    name=EVENTS,
                    fields=(
                        FieldSpec(name="actor_id", type="string", indexed=True),
                        FieldSpec(name="seq", type="int", indexed=True),
                        FieldSpec(name="event_type", type="string", indexed=True),
                        FieldSpec(name="timestamp", type="datetime", indexed=True),
                    ),
                )
            )
            documents.ensure_collection(CollectionSpec(name=ACTORS))
            self._ensured = True
        return documents

    def _lock_for(self, actor_id: str) -> threading.Lock:
        with self._registry:
            return self._locks.setdefault(actor_id, threading.Lock())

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
        """The actor document's ``newest_seq`` and version, read by key; the
        document is created if missing and given the field if it lacks it."""
        for _ in range(MAX_ATTEMPTS):
            try:
                document = documents.get(ACTORS, actor_id)
            except DocumentNotFound:
                try:
                    created = documents.put(
                        ACTORS,
                        actor_id,
                        {"actor_id": actor_id, NEWEST_SEQ: 0},
                        if_version=0,
                    )
                except VersionConflict:
                    continue  # created meanwhile, by this engine or another
                return 0, created.version
            stored = document.data.get(NEWEST_SEQ)
            if type(stored) is int:
                return stored, document.version
            # Written before ``newest_seq``: query once, then store the field.
            newest = self._stored_newest(documents, actor_id)
            try:
                updated = documents.put(
                    ACTORS,
                    actor_id,
                    {**document.data, NEWEST_SEQ: newest},
                    if_version=document.version,
                )
            except VersionConflict:
                continue  # another writer stored it first: read theirs
            return newest, updated.version
        raise RuntimeError(
            f"Could not read the activity log's actor {actor_id!r}: "
            f"{MAX_ATTEMPTS} concurrent writes in a row"
        )

    def _catch_up(
        self, documents: DocumentService, actor_id: str, taken: int
    ) -> tuple[int, int]:
        """After event ``taken`` turned out stored by another writer: the newest
        stored seq, from the actor document then by key past it."""
        stored, version = self._read_actor(documents, actor_id)
        newest = max(stored, taken)
        while documents.exists(EVENTS, _event_id(actor_id, newest + 1)):
            newest += 1
        return newest, version

    def _advance(
        self, documents: DocumentService, actor_id: str, version: int, seq: int
    ) -> tuple[int, int]:
        """Move the actor document's ``newest_seq`` to the stored ``seq`` by
        compare-and-set, never backwards. Gives up after ``MAX_ATTEMPTS``: a
        lagging actor document is caught up by key on the next conflict."""
        for _ in range(MAX_ATTEMPTS):
            try:
                updated = documents.put(
                    ACTORS,
                    actor_id,
                    {"actor_id": actor_id, NEWEST_SEQ: seq},
                    if_version=version,
                )
            except VersionConflict:
                stored, version = self._read_actor(documents, actor_id)
                if stored >= seq:  # another writer is ahead
                    return stored, version
                continue
            return seq, updated.version
        return seq, version

    def _remember(self, actor_id: str, state: tuple[int, int]) -> None:
        with self._registry:
            self._newest[actor_id] = state
            self._newest.move_to_end(actor_id)
            while len(self._newest) > REMEMBERED_ACTORS:
                self._newest.popitem(last=False)

    def record(self, event: ActivityEvent) -> None:
        self.record_many([event])

    def record_many(self, events: list[ActivityEvent]) -> None:
        """Each actor's events of the batch stored in order, then its actor
        document moved once. An event the store refuses (``ValueError``) keeps
        no other out; the first error is raised once every actor is done."""
        documents = self._store()
        by_actor: dict[str, list[ActivityEvent]] = {}
        for event in events:
            by_actor.setdefault(event.actor_id, []).append(event)
        error: Exception | None = None
        for actor_id, batch in by_actor.items():
            try:
                self._record_batch(documents, actor_id, batch)
            except Exception as exc:  # noqa: BLE001 - the other actors still record
                error = error or exc
        if error is not None:
            raise error

    def _record_batch(
        self, documents: DocumentService, actor_id: str, events: list[ActivityEvent]
    ) -> None:
        """Store ``events`` as the actor's next seqs, one at a time: each
        create-only, and only once the one before it is stored, so readers
        paging by ``seq`` never miss one. Then move ``newest_seq`` once, to the
        last seq this batch stored."""
        with self._lock_for(actor_id):
            with self._registry:
                state = self._newest.get(actor_id)
            newest, version = state or self._read_actor(documents, actor_id)
            taken: int | None = None  # the newest seq this batch stored
            refused: ValueError | None = None
            try:
                for event in events:
                    data = _event_data(event)
                    for _ in range(MAX_ATTEMPTS):
                        seq = newest + 1
                        try:
                            documents.put(
                                EVENTS,
                                _event_id(actor_id, seq),
                                {**data, "seq": seq},
                                if_version=0,
                            )
                        except VersionConflict:  # another engine recorded first
                            newest, version = self._catch_up(documents, actor_id, seq)
                            continue
                        except ValueError as exc:  # a value the store refuses
                            refused = refused or exc
                            break
                        newest = taken = seq
                        break
                    else:
                        raise RuntimeError(
                            f"Could not record an activity event for {actor_id!r}: "
                            f"{MAX_ATTEMPTS} concurrent writes in a row"
                        )
            finally:
                if taken is not None:
                    self._remember(
                        actor_id, self._advance(documents, actor_id, version, taken)
                    )
            if refused is not None:
                raise refused

    def query(
        self, actor_id: str, query: ActivityLogQuery | None = None
    ) -> list[ActivityEvent]:
        query = query or ActivityLogQuery()
        if query.limit is not None and query.limit <= 0:
            return []
        where: list[Predicate] = [("actor_id", "eq", actor_id)]
        if query.event_type is not None:
            where.append(("event_type", "eq", query.event_type))
        if query.since is not None:
            where.append(("timestamp", "gte", _utc(query.since)))
        if query.until is not None:
            where.append(("timestamp", "lte", _utc(query.until)))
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
        return [
            ActivityEvent(
                actor_id=actor_id,
                event_type=doc.data["event_type"],  # type: ignore[arg-type]
                timestamp=doc.data["timestamp"],  # type: ignore[arg-type]
                correlation_id=doc.data.get("correlation_id"),  # type: ignore[arg-type]
                attributes=doc.data.get("attributes") or {},  # type: ignore[arg-type]
                seq=doc.data["seq"],  # type: ignore[arg-type]
            )
            for doc in islice(documents, query.limit)
        ]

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
