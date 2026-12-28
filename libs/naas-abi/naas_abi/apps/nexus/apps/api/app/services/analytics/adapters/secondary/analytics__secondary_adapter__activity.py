"""SQL adapter of the activity projection (#2136): every EventService record attributed
to a person, as rows (the feeds) and quarter-hour counts (the KPIs and calendars).

Writes are idempotent like the tracker rollups': a record is counted only when its row
is new (``INSERT ... ON CONFLICT DO NOTHING RETURNING``), so the consumer, the heal and
a replay may hand over the same record, from several processes at once. A record older
than the rows' retention is not applied (its row could not tell it was counted).

Reads take a subject: one person's id (Account Usage, across every scope), or an
analytics scope (an organization's or a workspace's members and workspaces, the same
predicate as the tracker rollups). The counts and the feed read the same subject,
window and filter, so the KPI, the sum of the calendar and the feed's total agree:
the window's start is a local midnight or hour, a whole quarter in every time zone, and
the feed reads the records of the same quarters (``_feed_end``).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from naas_abi.apps.nexus.apps.api.app.models import (
    AnalyticsActivityEventModel,
    AnalyticsActivityQuarterModel,
    AnalyticsConsumerModel,
    AnalyticsJobModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.secondary.analytics__secondary_adapter__postgres import (  # noqa: E501
    AnalyticsSecondaryAdapterPostgresQueries,
    _chunks,
    _Dialect,
    _per_slot,
    _slot,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.port import (
    ActivityFacetRow,
    ActivityFilter,
    ActivityProjectionPort,
    ActivityQueryPort,
    ActivityRecord,
    ActivitySubject,
    PeriodWindow,
)
from naas_abi.apps.nexus.apps.api.app.services.event_log.normalize import (
    NormalizedEvent,
    split_type_key,
)
from sqlalchemy import ColumnElement, and_, delete, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

QUARTER = timedelta(minutes=15)
# When the projection's first record was published: what its history starts with.
HISTORY_SINCE_JOB = "activity.history_since"


def quarter(moment: datetime) -> datetime:
    return moment.replace(minute=moment.minute - moment.minute % 15, second=0, microsecond=0)


def _feed_end(end: datetime) -> datetime:
    """The end of the quarter ``end`` falls in: the counts read whole quarters."""
    start = quarter(end)
    return start if start == end else start + QUARTER


class ActivitySecondaryAdapterPostgres(ActivityProjectionPort, ActivityQueryPort):
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self._directory = AnalyticsSecondaryAdapterPostgresQueries(db)

    # -- writes ----------------------------------------------------------------

    async def _organizations_of(self, workspace_ids: set[str]) -> dict[str, str]:
        if not workspace_ids:
            return {}
        rows = await self.db.execute(
            select(WorkspaceModel.id, WorkspaceModel.organization_id).where(
                WorkspaceModel.id.in_(workspace_ids)
            )
        )
        return {ws: org for ws, org in rows.all() if org}

    async def apply_activity(self, events: list[NormalizedEvent], *, not_before: datetime) -> int:
        keyed: dict[str, NormalizedEvent] = {}
        for event in events:
            if event.user_id and event.timestamp >= not_before:
                keyed.setdefault(event.key, event)
        if not keyed:
            return 0
        dialect = _Dialect(self.db)
        orgs = await self._organizations_of(
            {e.workspace_id for e in keyed.values() if e.workspace_id and not e.organization_id}
        )

        def organization(event: NormalizedEvent) -> str:
            return event.organization_id or orgs.get(event.workspace_id or "", "")

        table = AnalyticsActivityEventModel.__table__
        rows = [
            {
                "record_id": key,
                "seq": e.seq,
                "timestamp": e.timestamp,
                "event_type": e.event_type,
                "kind": e.kind,
                "category": e.category,
                "outcome": e.outcome,
                "user_id": e.user_id,
                "workspace_id": e.workspace_id or "",
                "organization_id": organization(e),
                "page_path": e.page_path or "",
            }
            for key, e in keyed.items()
        ]
        inserted: set[str] = set()
        for chunk in _chunks(rows):
            statement = (
                dialect.insert(table)
                .values(list(chunk))
                .on_conflict_do_nothing(index_elements=["record_id"])
                .returning(table.c.record_id)
            )
            inserted.update((await self.db.execute(statement)).scalars().all())
        if not inserted:
            return 0

        counts: dict[tuple[Any, ...], int] = defaultdict(int)
        for row in rows:
            if row["record_id"] not in inserted:
                continue
            counts[
                (
                    quarter(row["timestamp"]),
                    row["user_id"],
                    row["workspace_id"],
                    row["organization_id"],
                    row["event_type"],
                    row["kind"],
                    row["outcome"],
                    row["category"],
                )
            ] += 1
        quarters = AnalyticsActivityQuarterModel.__table__
        keys = (
            "bucket",
            "user_id",
            "workspace_id",
            "organization_id",
            "event_type",
            "kind",
            "outcome",
        )
        values = [
            {**dict(zip(keys, key[:7], strict=True)), "category": key[7], "count": n}
            for key, n in counts.items()
        ]
        for chunk in _chunks(values):
            statement = dialect.insert(quarters).values(list(chunk))
            statement = statement.on_conflict_do_update(
                index_elements=list(keys),
                set_={"count": quarters.c.count + statement.excluded.count},
            )
            await self.db.execute(statement)
        await self._note_history(min(row["timestamp"] for row in rows))
        await self.db.flush()
        return len(inserted)

    async def _note_history(self, oldest: datetime) -> None:
        """Keep the oldest record ever applied (``activity_history_since``)."""
        dialect = _Dialect(self.db)
        table = AnalyticsJobModel.__table__
        statement = dialect.insert(table).values(name=HISTORY_SINCE_JOB, last_run_at=oldest)
        statement = statement.on_conflict_do_update(
            index_elements=["name"],
            set_={
                "last_run_at": dialect.least(table.c.last_run_at, statement.excluded.last_run_at)
            },
        )
        await self.db.execute(statement)

    async def consumer_position(self, consumer_id: str) -> int:
        found = (
            await self.db.execute(
                select(AnalyticsConsumerModel.last_seq).where(
                    AnalyticsConsumerModel.consumer_id == consumer_id
                )
            )
        ).scalar_one_or_none()
        return int(found or 0)

    async def _set_consumer(
        self, consumer_id: str, last_seq: int, *, now: datetime, forward_only: bool
    ) -> None:
        dialect = _Dialect(self.db)
        table = AnalyticsConsumerModel.__table__
        statement = dialect.insert(table).values(
            consumer_id=consumer_id, last_seq=last_seq, updated_at=now
        )
        target = (
            dialect.greatest(table.c.last_seq, statement.excluded.last_seq)
            if forward_only
            else statement.excluded.last_seq
        )
        statement = statement.on_conflict_do_update(
            index_elements=["consumer_id"],
            set_={"last_seq": target, "updated_at": statement.excluded.updated_at},
        )
        await self.db.execute(statement)
        await self.db.flush()

    async def advance_consumer(self, consumer_id: str, last_seq: int, *, now: datetime) -> None:
        await self._set_consumer(consumer_id, last_seq, now=now, forward_only=True)

    async def reset_consumer(self, consumer_id: str, last_seq: int, *, now: datetime) -> None:
        await self._set_consumer(consumer_id, last_seq, now=now, forward_only=False)

    async def purge_activity(self, before: datetime) -> int:
        result = await self.db.execute(
            delete(AnalyticsActivityEventModel).where(
                AnalyticsActivityEventModel.timestamp < before
            )
        )
        await self.db.flush()
        return int(getattr(result, "rowcount", 0) or 0)

    # -- reads -----------------------------------------------------------------

    @staticmethod
    def _subject(model: Any, subject: ActivitySubject) -> list[ColumnElement[bool]]:
        if isinstance(subject, str):
            return [model.user_id == subject]
        if AnalyticsSecondaryAdapterPostgresQueries._empty(subject):
            return [false()]
        return AnalyticsSecondaryAdapterPostgresQueries._in_scope(model, subject)

    @staticmethod
    def _selection(model: Any, selection: ActivityFilter) -> list[ColumnElement[bool]]:
        where: list[ColumnElement[bool]] = []
        if selection.categories:
            where.append(model.category.in_(selection.categories))
        if selection.outcomes:
            where.append(model.outcome.in_(selection.outcomes))
        if selection.types:
            whole: list[str] = []
            parts: list[ColumnElement[bool]] = []
            for value in selection.types:
                event_type, kind = split_type_key(value)
                if kind:
                    parts.append(and_(model.event_type == event_type, model.kind == kind))
                else:
                    whole.append(event_type)
            if whole:
                parts.append(model.event_type.in_(whole))
            where.append(or_(*parts))
        return where

    async def activity_counts(
        self, subject: ActivitySubject, window: PeriodWindow, selection: ActivityFilter
    ) -> tuple[int, ...]:
        q = AnalyticsActivityQuarterModel
        slot = _slot(q.bucket, window)
        rows = await self.db.execute(
            select(slot, func.sum(q.count))
            .where(
                *self._subject(q, subject),
                *self._selection(q, selection),
                q.bucket >= window.start,
                q.bucket < window.end,
            )
            .group_by(slot)
        )
        return _per_slot(rows.all(), window)

    async def activity_facets(
        self, subject: ActivitySubject, window: PeriodWindow
    ) -> list[ActivityFacetRow]:
        q = AnalyticsActivityQuarterModel
        rows = await self.db.execute(
            select(q.event_type, q.kind, q.category, q.outcome, func.sum(q.count))
            .where(*self._subject(q, subject), q.bucket >= window.start, q.bucket < window.end)
            .group_by(q.event_type, q.kind, q.category, q.outcome)
        )
        return [
            ActivityFacetRow(
                event_type=event_type,
                kind=kind or "",
                category=category,
                outcome=outcome,
                count=int(count or 0),
            )
            for event_type, kind, category, outcome, count in rows.all()
            if count
        ]

    async def activity_feed(
        self,
        subject: ActivitySubject,
        window: PeriodWindow,
        selection: ActivityFilter,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[ActivityRecord], int]:
        e = AnalyticsActivityEventModel
        where = [
            *self._subject(e, subject),
            *self._selection(e, selection),
            e.timestamp >= window.start,
            e.timestamp < _feed_end(window.end),
        ]
        total = (await self.db.execute(select(func.count()).select_from(e).where(*where))).scalar()
        rows = await self.db.execute(
            select(
                e.record_id,
                e.timestamp,
                e.event_type,
                e.kind,
                e.category,
                e.outcome,
                e.user_id,
                e.workspace_id,
                e.organization_id,
                e.page_path,
            )
            .where(*where)
            .order_by(e.timestamp.desc(), e.seq.desc(), e.record_id)
            .limit(limit)
            .offset(offset)
        )
        return [ActivityRecord(*row) for row in rows.all()], int(total or 0)

    async def activity_history_since(self) -> datetime | None:
        return (
            await self.db.execute(
                select(AnalyticsJobModel.last_run_at).where(
                    AnalyticsJobModel.name == HISTORY_SINCE_JOB
                )
            )
        ).scalar_one_or_none()

    async def user_emails(self, user_ids: list[str]) -> dict[str, str]:
        return await self._directory.user_emails(user_ids)

    async def workspace_names(self, workspace_ids: list[str]) -> dict[str, str]:
        return await self._directory.workspace_names(workspace_ids)


__all__ = ["ActivitySecondaryAdapterPostgres", "HISTORY_SINCE_JOB", "quarter"]
