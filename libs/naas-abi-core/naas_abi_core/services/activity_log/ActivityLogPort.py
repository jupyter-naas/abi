import heapq
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from itertools import chain
from typing import Any

from naas_abi_core.utils.aggregation import (
    Aggregation,
    Grouping,
    Path,
    fold,
    paths_of,
    validate_groupings,
)
from pydantic import BaseModel, ConfigDict, Field


class ActivityEvent(BaseModel):
    """A single activity log entry.

    ``actor_id`` is opaque — the core service never parses it. An
    ``ActivityLogService`` wired with IAM sets it to the call's principal id
    (its user, else the calling service account), whatever a caller passes.
    Logs written before that name actors ``"user:<id>"`` and ``"anonymous"``.

    ``event_type`` is a dotted namespace string (e.g. ``"http.request"``,
    ``"triple_store.insert"``). The service never enumerates them.
    """

    model_config = ConfigDict(extra="forbid")

    actor_id: str
    event_type: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    correlation_id: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    # Assigned by the store, increasing per actor; set on events read back,
    # ignored on ``record``. Used to page through an actor's log.
    seq: int | None = None


class ActivityLogQuery(BaseModel):
    """Optional filters for ``query``. All fields are AND-ed.

    Paging: ``newest_first`` orders by ``seq`` descending (default ascending);
    ``before_seq`` / ``after_seq`` keep events strictly below / above a seq, so
    the last ``seq`` of a page is the cursor for the next one.
    """

    model_config = ConfigDict(extra="forbid")

    event_type: str | None = None
    since: datetime | None = None
    until: datetime | None = None
    limit: int | None = None
    newest_first: bool = False
    before_seq: int | None = None
    after_seq: int | None = None


STREAM_PAGE = 500  # events per page read by the default ``query_stream``

_Query = Callable[[str, "ActivityLogQuery | None"], "list[ActivityEvent]"]


def pin_snapshot(
    query: _Query, actor_id: str, filters: ActivityLogQuery | None
) -> ActivityLogQuery | None:
    """``filters`` bounded below the actor's newest event at this moment, so a
    stream opened now never includes events recorded while it is read;
    ``None`` when the actor has no events."""
    newest = query(actor_id, ActivityLogQuery(newest_first=True, limit=1))
    if not newest or newest[0].seq is None:
        return None
    filters = filters or ActivityLogQuery()
    bound = newest[0].seq + 1
    if filters.before_seq is not None:
        bound = min(bound, filters.before_seq)
    return filters.model_copy(update={"before_seq": bound})


def paged_events(
    query: _Query, actor_id: str, filters: ActivityLogQuery | None
) -> Iterator[ActivityEvent]:
    """The actor's events matching ``filters``, read ``STREAM_PAGE`` at a time
    by keyset on ``seq``; the snapshot is pinned when this is called."""
    pinned = pin_snapshot(query, actor_id, filters)
    if pinned is None:
        return iter(())
    return _pages(query, actor_id, pinned)


def _pages(
    query: _Query, actor_id: str, filters: ActivityLogQuery
) -> Iterator[ActivityEvent]:
    remaining = filters.limit
    while remaining is None or remaining > 0:
        page = STREAM_PAGE if remaining is None else min(STREAM_PAGE, remaining)
        rows = query(actor_id, filters.model_copy(update={"limit": page}))
        yield from rows
        if len(rows) < page:
            return
        if remaining is not None:
            remaining -= len(rows)
        cursor = "before_seq" if filters.newest_first else "after_seq"
        filters = filters.model_copy(update={cursor: rows[-1].seq})


def as_utc(at: datetime) -> datetime:
    """A time recorded without a zone is UTC."""
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at


def timeline_key(event: ActivityEvent) -> tuple[datetime, str, int]:
    """The order of ``query_across``: timestamp (UTC), then actor, then seq."""
    return (
        as_utc(event.timestamp),
        event.actor_id,
        event.seq if event.seq is not None else -1,
    )


def across_filters(query: ActivityLogQuery | None) -> ActivityLogQuery:
    """``query`` for ``query_across``, which pages by time, not by an actor's seq."""
    query = query or ActivityLogQuery()
    if query.before_seq is not None or query.after_seq is not None:
        raise ValueError(
            "before_seq and after_seq page one actor's log, not query_across"
        )
    return query


def aggregated_events(
    across: Callable[
        [ActivityLogQuery, Collection[str] | None],
        AbstractContextManager[Iterator[ActivityEvent]],
    ],
    groupings: Iterable[Grouping],
    query: ActivityLogQuery | None,
    actors: Collection[str] | None,
) -> Aggregation:
    """``aggregate`` for a store that has no figures of its own: the events of
    its ``query_across``, folded here."""
    groupings = event_groupings(groupings)
    query = across_filters(query)
    limit = query.limit
    if limit is not None:  # one more tells whether the figures are partial
        query = query.model_copy(update={"limit": max(limit, 0) + 1})
    paths = paths_of(groupings)
    with across(query, actors) as events:
        return fold(
            ([_event_value(event, path) for path in paths] for event in events),
            groupings,
            limit,
        )


def event_groupings(groupings: Iterable[Grouping]) -> tuple[Grouping, ...]:
    """Validated ``groupings``, whose paths start with a field of an event."""
    groupings = validate_groupings(groupings)
    for path in paths_of(groupings):
        if path[0] not in ActivityEvent.model_fields:
            raise ValueError(f"An activity event has no field {path[0]!r}")
    return groupings


def _event_value(event: ActivityEvent, path: Path) -> Any:
    value = getattr(event, path[0])
    for key in path[1:]:
        value = value.get(key) if isinstance(value, dict) else None
    return as_utc(value) if isinstance(value, datetime) else value


@contextmanager
def merged_actors(
    stream: Callable[
        [str, ActivityLogQuery], AbstractContextManager[Iterator[ActivityEvent]]
    ],
    actors: Collection[str],
    query: ActivityLogQuery | None,
) -> Iterator[Iterator[ActivityEvent]]:
    """``query_across`` for a store that keeps each actor's log apart: each
    actor's ``stream`` read in turn, one open at a time (a remote store bounds
    the streams a caller holds open), then ordered by ``timeline_key``. With a
    ``limit``, only that many events are held; without one, every match is."""
    query = across_filters(query)
    per_actor = query.model_copy(update={"limit": None})
    keep = heapq.nlargest if query.newest_first else heapq.nsmallest
    held: list[ActivityEvent] = []
    for actor in actors:
        with stream(actor, per_actor) as events:
            if query.limit is None:
                held.extend(events)
            else:
                held = keep(query.limit, chain(held, events), key=timeline_key)
    held.sort(key=timeline_key, reverse=query.newest_first)
    yield iter(held)


class IActivityLogAdapter(ABC):
    @abstractmethod
    def record(self, event: ActivityEvent) -> None:
        raise NotImplementedError()

    @abstractmethod
    def record_many(self, events: list[ActivityEvent]) -> None:
        """Store ``events``, each under its own ``actor_id``, in the order given:
        an actor's events get increasing ``seq`` in that order, as if recorded
        one by one. An event the store refuses keeps no other out; the first
        such error is raised once the others are stored."""
        raise NotImplementedError()

    @abstractmethod
    def query(
        self, actor_id: str, query: ActivityLogQuery | None = None
    ) -> list[ActivityEvent]:
        raise NotImplementedError()

    @contextmanager
    def query_stream(
        self, actor_id: str, query: ActivityLogQuery | None = None
    ) -> Iterator[Iterator[ActivityEvent]]:
        """``query``, read as the caller iterates, inside the block. Events
        recorded after the block opened are not included, so the stream always
        ends. This default reads ``STREAM_PAGE`` events at a time by keyset on
        ``seq``, holding no lock between pages."""
        yield paged_events(self.query, actor_id, query)

    @contextmanager
    def query_across(
        self,
        query: ActivityLogQuery | None = None,
        actors: Collection[str] | None = None,
    ) -> Iterator[Iterator[ActivityEvent]]:
        """The events of every actor (or of ``actors``) matching ``query``, in
        one stream ordered by ``timeline_key`` (newest first with
        ``newest_first``), read as the caller iterates, inside the block;
        ``limit`` bounds the whole stream. ``before_seq`` and ``after_seq``
        page one actor's log: a caller pages across actors with ``until`` /
        ``since``. This default merges the actors' ``query_stream``; a store
        holding every actor's events together reads them in one query."""
        with merged_actors(
            self.query_stream,
            self.list_actors() if actors is None else list(actors),
            query,
        ) as events:
            yield events

    def aggregate(
        self,
        groupings: Iterable[Grouping],
        query: ActivityLogQuery | None = None,
        actors: Collection[str] | None = None,
    ) -> Aggregation:
        """The figures (``utils/aggregation``) of the events ``query_across``
        would stream: counts, newest dates and quantiles, per group. A path
        starts with a field of ``ActivityEvent``; ``query.limit`` bounds the
        events summed, in the stream's order. This default reads the events
        and folds them; a store that can compute the figures itself does."""
        return aggregated_events(self.query_across, groupings, query, actors)

    @abstractmethod
    def list_actors(self) -> list[str]:
        raise NotImplementedError()

    @abstractmethod
    def shutdown(self) -> None:
        raise NotImplementedError()


class IActivityLogDomain(ABC):
    @abstractmethod
    def record(self, event: ActivityEvent) -> None:
        raise NotImplementedError()

    @abstractmethod
    def record_many(self, events: list[ActivityEvent]) -> None:
        """A batch, each event under its own ``actor_id``, in order."""
        raise NotImplementedError()

    @abstractmethod
    def query(
        self, actor_id: str, query: ActivityLogQuery | None = None
    ) -> list[ActivityEvent]:
        raise NotImplementedError()

    @contextmanager
    def query_stream(
        self, actor_id: str, query: ActivityLogQuery | None = None
    ) -> Iterator[Iterator[ActivityEvent]]:
        """``query``, read as the caller iterates, inside the block; events
        recorded after the block opened are not included."""
        yield paged_events(self.query, actor_id, query)

    @contextmanager
    def query_across(
        self,
        query: ActivityLogQuery | None = None,
        actors: Collection[str] | None = None,
    ) -> Iterator[Iterator[ActivityEvent]]:
        """The events of every actor (or of ``actors``) matching ``query``, in
        one stream ordered by ``timeline_key``, inside the block (the
        adapter's ``query_across``)."""
        with merged_actors(
            self.query_stream,
            self.list_actors() if actors is None else list(actors),
            query,
        ) as events:
            yield events

    def aggregate(
        self,
        groupings: Iterable[Grouping],
        query: ActivityLogQuery | None = None,
        actors: Collection[str] | None = None,
    ) -> Aggregation:
        """The figures of the events ``query_across`` would stream (the
        adapter's ``aggregate``)."""
        return aggregated_events(self.query_across, groupings, query, actors)

    @abstractmethod
    def list_actors(self) -> list[str]:
        raise NotImplementedError()

    @abstractmethod
    def shutdown(self) -> None:
        raise NotImplementedError()
