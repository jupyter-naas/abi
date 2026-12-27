"""Reading the activity projection (#2136): one person's records (Account Usage) or a
scope's (organization and workspace Analytics), with the same filters, counts and feed.

The counts come from the quarter-hour rollup and the feed from the records, read with
the same subject, window and filter: the events KPI, the calendar or series and the
feed's ``total`` are the same number. ``facets`` lists what the window holds before
any filter, so a type never seen by the tracker still appears as a choice.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.services.analytics.port import (
    ActivityCount,
    ActivityEvent,
    ActivityFacetRow,
    ActivityFacets,
    ActivityFeed,
    ActivityFilter,
    ActivityFilters,
    ActivityQueryPort,
    ActivityRecord,
    ActivitySubject,
    ActivityTypeFacet,
    AnalyticsScope,
    PeriodWindow,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.scoped_service import (
    organization_name_of,
)
from naas_abi.apps.nexus.apps.api.app.services.event_log.normalize import (
    CATEGORIES,
    DEFAULT_CATEGORIES,
    OUTCOMES,
    analytics_service_of,
    label_for,
    type_key,
)

FEED_PAGE = 50
MAX_FEED_PAGE = 200
MAX_TYPES = 200
MAX_TYPE_KEY = 400


class InvalidActivityFilter(ValueError):
    """A filter value the activity cannot read: answered 422."""


def _clean(values: Iterable[str] | None) -> list[str]:
    found: list[str] = []
    for raw in values or ():
        for part in raw.split(","):
            value = part.strip()
            if value and value not in found:
                found.append(value)
    return found


def selection_of(
    categories: Sequence[str] | None,
    types: Sequence[str] | None,
    outcomes: Sequence[str] | None,
) -> ActivityFilter:
    """The filter a request names (repeated or comma-separated values). Without a
    ``categories`` value, a person's own actions (``DEFAULT_CATEGORIES``); ``all``
    lifts it."""
    chosen = _clean(categories)
    if not chosen:
        chosen = list(DEFAULT_CATEGORIES)
    elif "all" in chosen:
        chosen = []
    unknown = [c for c in chosen if c not in CATEGORIES]
    if unknown:
        raise InvalidActivityFilter(f"Unknown category: {', '.join(unknown)}")
    picked_outcomes = _clean(outcomes)
    unknown = [o for o in picked_outcomes if o not in OUTCOMES]
    if unknown:
        raise InvalidActivityFilter(f"Unknown outcome: {', '.join(unknown)}")
    picked_types = _clean(types)
    if len(picked_types) > MAX_TYPES or any(len(t) > MAX_TYPE_KEY for t in picked_types):
        raise InvalidActivityFilter("Too many or too long event types")
    return ActivityFilter(
        categories=tuple(c for c in CATEGORIES if c in chosen),
        types=tuple(picked_types),
        outcomes=tuple(o for o in OUTCOMES if o in picked_outcomes),
    )


def filters_of(selection: ActivityFilter) -> ActivityFilters:
    return ActivityFilters(
        categories=list(selection.categories),
        types=list(selection.types),
        outcomes=list(selection.outcomes),
    )


def facets_of(rows: Iterable[ActivityFacetRow]) -> ActivityFacets:
    categories: Counter[str] = Counter()
    outcomes: Counter[str] = Counter()
    types: dict[str, ActivityTypeFacet] = {}
    for row in rows:
        categories[row.category] += row.count
        outcomes[row.outcome] += row.count
        key = type_key(row.event_type, row.kind)
        found = types.get(key)
        if found is None:
            types[key] = ActivityTypeFacet(
                key=key,
                event_type=row.event_type,
                kind=row.kind,
                label=label_for(row.event_type, row.kind),
                service=analytics_service_of(row.event_type),
                category=row.category,
                count=row.count,
            )
        else:
            found.count += row.count

    def ranked(counts: Counter[str], order: Sequence[str]) -> list[ActivityCount]:
        return [ActivityCount(name=name, count=counts[name]) for name in order if counts[name]]

    return ActivityFacets(
        categories=ranked(categories, CATEGORIES),
        outcomes=ranked(outcomes, OUTCOMES),
        types=sorted(types.values(), key=lambda t: (-t.count, t.label.lower(), t.key)),
    )


def iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds") + "Z"


@dataclass(frozen=True)
class ActivityRead:
    counts: tuple[int, ...]
    facets: ActivityFacets
    feed: ActivityFeed
    history_since: str | None


class ActivityReader:
    def __init__(self, queries: ActivityQueryPort) -> None:
        self.queries = queries

    async def _events(
        self, subject: ActivitySubject, records: list[ActivityRecord], *, with_people: bool
    ) -> list[ActivityEvent]:
        names = await self.queries.workspace_names(
            sorted({r.workspace_id for r in records if r.workspace_id})
        )
        emails = (
            await self.queries.user_emails(sorted({r.user_id for r in records}))
            if with_people
            else {}
        )
        return [
            ActivityEvent(
                id=r.key,
                event_type=r.event_type,
                kind=r.kind,
                label=label_for(r.event_type, r.kind),
                service=analytics_service_of(r.event_type),
                category=r.category,
                outcome=r.outcome,
                timestamp=iso(r.timestamp),
                user_id=r.user_id if with_people else None,
                user_email=emails.get(r.user_id) if with_people else None,
                workspace_id=r.workspace_id or None,
                workspace_name=(names.get(r.workspace_id) or r.workspace_id or None)
                if r.workspace_id
                else None,
                organization_name=organization_name_of(subject, r.workspace_id)
                if isinstance(subject, AnalyticsScope)
                else None,
                page_path=r.page_path or None,
            )
            for r in records
        ]

    async def read(
        self,
        subject: ActivitySubject,
        *,
        counted: PeriodWindow,
        listed: PeriodWindow,
        selection: ActivityFilter,
        limit: int = FEED_PAGE,
        offset: int = 0,
        with_people: bool = False,
    ) -> ActivityRead:
        """``counted``'s slots counted, ``listed``'s facets and a page of its feed."""
        limit = max(1, min(limit, MAX_FEED_PAGE))
        offset = max(0, offset)
        counts = await self.queries.activity_counts(subject, counted, selection)
        facets = facets_of(await self.queries.activity_facets(subject, listed))
        records, total = await self.queries.activity_feed(
            subject, listed, selection, limit=limit, offset=offset
        )
        since = await self.queries.activity_history_since()
        return ActivityRead(
            counts=counts,
            facets=facets,
            feed=ActivityFeed(
                total=total,
                offset=offset,
                limit=limit,
                events=await self._events(subject, records, with_people=with_people),
            ),
            history_since=iso(since) if since else None,
        )


__all__ = [
    "FEED_PAGE",
    "ActivityRead",
    "ActivityReader",
    "InvalidActivityFilter",
    "facets_of",
    "filters_of",
    "selection_of",
]
