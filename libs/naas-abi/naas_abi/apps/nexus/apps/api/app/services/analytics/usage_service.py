"""The signed-in account's activity in its browser's calendar."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from naas_abi.apps.nexus.apps.api.app.services.analytics.periods import resolve_usage_windows
from naas_abi.apps.nexus.apps.api.app.services.analytics.port import (
    AccountUsageQueryPort,
    MostVisitedPage,
    UsageDay,
    UsagePeriod,
    UsageResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.rollups import RETENTION_DAYS


class AccountUsageService:
    def __init__(
        self, queries: AccountUsageQueryPort, now: Callable[[], datetime] | None = None
    ) -> None:
        self.queries = queries
        self._now = now or (lambda: datetime.now(UTC))

    async def usage(self, user_id: str, period: UsagePeriod, timezone: str) -> UsageResponse:
        now = self._now().astimezone(UTC)
        selected, calendar = resolve_usage_windows(period, timezone, now)
        # Split at a complete UTC hour safely inside the raw retention window.
        # Old hourly buckets are indivisible. Recent events retain exact timestamps.
        cutoff = now.replace(tzinfo=None) - timedelta(days=RETENTION_DAYS)
        raw_since = cutoff.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        views = await self.queries.usage_page_views(user_id, selected, raw_since)
        daily = await self.queries.usage_days(user_id, calendar, raw_since)
        events = await self.queries.usage_feed(user_id, selected.end, limit=200)
        period_start = selected.local_start.date().isoformat()
        days = [
            UsageDay(date=slot.label, events=count)
            for slot, count in zip(calendar.slots, daily, strict=True)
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
            events=events,
        )
