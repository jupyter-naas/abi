"""The signed-in account's activity in its browser's calendar.

Events are the account's attributed EventService records (the activity projection,
#2136): the calendar's days, the events KPI (the sum of the selected period's days) and
the feed's total read the same records under the same filter. Page views and the top
page stay the tracker's (UI telemetry), as the organization analytics read them.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from naas_abi.apps.nexus.apps.api.app.services.analytics.activity_service import (
    FEED_PAGE,
    ActivityReader,
    filters_of,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.periods import resolve_usage_windows
from naas_abi.apps.nexus.apps.api.app.services.analytics.port import (
    AccountUsageQueryPort,
    ActivityFilter,
    ActivityQueryPort,
    MostVisitedPage,
    UsageDay,
    UsagePeriod,
    UsageResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.rollups import RETENTION_DAYS


class AccountUsageService:
    def __init__(
        self,
        queries: AccountUsageQueryPort,
        activity: ActivityQueryPort,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.queries = queries
        self.activity = ActivityReader(activity)
        self._now = now or (lambda: datetime.now(UTC))

    async def usage(
        self,
        user_id: str,
        period: UsagePeriod,
        timezone: str,
        selection: ActivityFilter | None = None,
        *,
        limit: int = FEED_PAGE,
        offset: int = 0,
    ) -> UsageResponse:
        now = self._now().astimezone(UTC)
        selection = selection or ActivityFilter()
        selected, calendar = resolve_usage_windows(period, timezone, now)
        # Page views: split at a complete UTC hour safely inside the raw retention
        # window. Old hourly buckets are indivisible; recent events keep their times.
        cutoff = now.replace(tzinfo=None) - timedelta(days=RETENTION_DAYS)
        raw_since = cutoff.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        views = await self.queries.usage_page_views(user_id, selected, raw_since)
        read = await self.activity.read(
            user_id,
            counted=calendar,
            listed=selected,
            selection=selection,
            limit=limit,
            offset=offset,
        )
        period_start = selected.local_start.date().isoformat()
        days = [
            UsageDay(date=slot.label, events=count)
            for slot, count in zip(calendar.slots, read.counts, strict=True)
        ]
        pages: Counter[str] = Counter()
        for path, count in views:
            if path:
                pages[path] += count
        top = min(pages, key=lambda path: (-pages[path], path), default=None)
        return UsageResponse(
            timezone=calendar.timezone,
            period_start=period_start,
            total_events=sum(day.events for day in days if day.date >= period_start),
            page_views=sum(count for _, count in views),
            top_page=MostVisitedPage(path=top, title=top, views=pages[top]) if top else None,
            days=days,
            filters=filters_of(selection),
            facets=read.facets,
            feed=read.feed,
            history_since=read.history_since,
        )
