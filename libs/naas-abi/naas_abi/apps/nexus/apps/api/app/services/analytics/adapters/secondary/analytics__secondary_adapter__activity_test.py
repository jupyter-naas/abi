"""The activity projection (#2136) on SQLite (PostgreSQL too with a DSN): records
applied once, and the events KPI, the calendar and the feed reading the same records
in every time zone."""

from __future__ import annotations

import os
from collections import Counter
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.core.database import Base
from naas_abi.apps.nexus.apps.api.app.models import (
    AnalyticsActivityEventModel,
    AnalyticsActivityQuarterModel,
    OrganizationModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.activity_service import (
    ActivityReader,
    selection_of,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.secondary.analytics__secondary_adapter__activity import (  # noqa: E501
    ActivitySecondaryAdapterPostgres,
    quarter,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.secondary.analytics__secondary_adapter__postgres import (  # noqa: E501
    AccountUsageSecondaryAdapterPostgres,
    AnalyticsSecondaryAdapterPostgresEvents,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.periods import resolve_period
from naas_abi.apps.nexus.apps.api.app.services.analytics.port import (
    ActivityFilter,
    AnalyticsScope,
    RecordedEvent,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.usage_service import AccountUsageService
from naas_abi.apps.nexus.apps.api.app.services.event_log.normalize import (
    ACTION_DENIED,
    SIGN_IN,
    TRACKER_TYPE,
    NormalizedEvent,
    type_key,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

POSTGRES_DSN = os.environ.get("ANALYTICS_TEST_POSTGRES_DSN")
NEXUS = "http://ontology.naas.ai/nexus/"
CREATE_WORKSPACE = f"{NEXUS}CreateWorkspace"
OBJECT_PUT = "http://ontology.naas.ai/abi/object_storage/ObjectPut"
LONG_AGO = datetime(2020, 1, 1)
ALL = ActivityFilter()


@pytest_asyncio.fixture(params=["sqlite", "postgresql"])
async def db(request):
    if request.param == "postgresql" and not POSTGRES_DSN:
        pytest.skip("ANALYTICS_TEST_POSTGRES_DSN is not set")
    engine = create_async_engine(
        "sqlite+aiosqlite://" if request.param == "sqlite" else POSTGRES_DSN
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        for uid in ("alice", "bob", "eve"):
            session.add(UserModel(id=uid, email=f"{uid}@example.com", name=uid.title()))
        session.add(OrganizationModel(id="org-a", name="A", slug="a", owner_id="alice"))
        session.add(OrganizationModel(id="org-b", name="B", slug="b", owner_id="eve"))
        for wid, org in (("ws-1", "org-a"), ("ws-2", "org-a"), ("ws-x", "org-b")):
            session.add(
                WorkspaceModel(
                    id=wid, name=f"Space {wid}", slug=wid, owner_id="alice", organization_id=org
                )
            )
        await session.commit()
        yield session
    await engine.dispose()


_seq = iter(range(1, 10_000_000))


def record(
    key: str,
    at: datetime,
    *,
    user: str | None = "alice",
    event_type: str = CREATE_WORKSPACE,
    kind: str = "",
    category: str = "activity",
    outcome: str = "success",
    workspace: str | None = "ws-1",
    organization: str | None = None,
    page: str | None = None,
) -> NormalizedEvent:
    return NormalizedEvent(
        key=key,
        seq=next(_seq),
        event_type=event_type,
        kind=kind,
        label="",
        service="nexus",
        category=category,  # type: ignore[arg-type]
        outcome=outcome,  # type: ignore[arg-type]
        timestamp=at,
        user_id=user,
        attribution="actor" if user else "none",
        workspace_id=workspace,
        organization_id=organization,
        page_path=page,
    )


def page_view(key: str, at: datetime, **kw) -> NormalizedEvent:
    return record(
        key, at, event_type=TRACKER_TYPE, kind="page_viewed", category="interaction", **kw
    )


async def _count(db: AsyncSession, model) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


# -- writes ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_records_are_applied_once_and_only_when_attributed(db) -> None:
    port = ActivitySecondaryAdapterPostgres(db)
    at = datetime(2026, 12, 21, 9, 7)
    batch = [
        record("r1", at),
        record("r1", at),  # the same record twice in a batch
        record("r2", at, user=None),  # no person: not projected
        record("r3", at - timedelta(days=500)),  # past the records' retention
    ]
    assert await port.apply_activity(batch, not_before=at - timedelta(days=400)) == 1
    # Replayed (the heal, a rewound batch, another process): nothing new.
    assert await port.apply_activity(batch, not_before=at - timedelta(days=400)) == 0
    await db.commit()
    assert await _count(db, AnalyticsActivityEventModel) == 1
    rows = (await db.execute(select(AnalyticsActivityQuarterModel))).scalars().all()
    assert [(r.bucket, r.count, r.organization_id) for r in rows] == [
        (datetime(2026, 12, 21, 9, 0), 1, "org-a")  # the workspace's organization
    ]
    assert await port.activity_history_since() == at


@pytest.mark.asyncio
async def test_consumer_position_moves_forward_and_resets_on_request(db) -> None:
    port = ActivitySecondaryAdapterPostgres(db)
    now = datetime(2026, 12, 21)
    assert await port.consumer_position("c") == 0
    await port.advance_consumer("c", 40, now=now)
    await port.advance_consumer("c", 12, now=now)  # a slower process never moves it back
    assert await port.consumer_position("c") == 40
    await port.reset_consumer("c", 3, now=now)  # the log restarted its seq
    assert await port.consumer_position("c") == 3


@pytest.mark.asyncio
async def test_purge_drops_records_and_keeps_counts(db) -> None:
    port = ActivitySecondaryAdapterPostgres(db)
    old = datetime(2025, 1, 1, 12)
    await port.apply_activity(
        [record("old", old), record("new", old + timedelta(days=360))], not_before=LONG_AGO
    )
    assert await port.purge_activity(old + timedelta(days=1)) == 1
    await db.commit()
    year = resolve_period("this_month", "UTC", datetime(2025, 1, 20, tzinfo=UTC))
    assert sum(await port.activity_counts("alice", year, ALL)) == 1  # the count stays
    assert (await port.activity_feed("alice", year, ALL, limit=10, offset=0))[1] == 0


# -- Account Usage: KPI == calendar == feed --------------------------------------------


def _local_day(at: datetime, zone: str) -> str:
    return at.replace(tzinfo=UTC).astimezone(ZoneInfo(zone)).date().isoformat()


ZONES = (
    "UTC",
    "Asia/Kolkata",  # +5:30
    "Asia/Kathmandu",  # +5:45
    "Australia/Lord_Howe",  # +10:30, a 30-minute daylight saving shift
    "Pacific/Chatham",  # +12:45 / +13:45
    "America/St_Johns",  # -3:30 / -2:30
    "America/New_York",
    "Europe/Paris",
    "Pacific/Kiritimati",  # +14
    "Pacific/Pago_Pago",  # -11
)
# Around a Monday midnight, a month's and a year's turn, and daylight saving changes.
INSTANTS = [
    datetime(2025, 12, 31, 23, 50),
    datetime(2026, 1, 1, 0, 10),
    datetime(2026, 3, 8, 6, 59),  # New York springs forward at 07:00 UTC
    datetime(2026, 3, 8, 7, 1),
    datetime(2026, 4, 4, 14, 59),  # Lord Howe falls back 30 minutes at 15:00 UTC
    datetime(2026, 4, 4, 15, 1),
    datetime(2026, 10, 25, 0, 59),  # Paris falls back at 01:00 UTC
    datetime(2026, 10, 25, 1, 1),
    datetime(2026, 11, 1, 5, 30),
    datetime(2026, 11, 30, 23, 59),
    datetime(2026, 12, 1, 0, 0),
    datetime(2026, 12, 13, 18, 14),  # Kathmandu's Monday starts at 18:15 UTC on Sunday
    datetime(2026, 12, 13, 18, 15),
    datetime(2026, 12, 13, 18, 29),  # Kolkata's at 18:30
    datetime(2026, 12, 13, 18, 30),
    datetime(2026, 12, 14, 0, 0),
    datetime(2026, 12, 20, 23, 59, 59),
    datetime(2026, 12, 21, 9, 44, 59),
    datetime(2026, 12, 21, 9, 45),
]
NOW = datetime(2026, 12, 21, 10, 5, tzinfo=UTC)


async def _seed(db: AsyncSession) -> list[NormalizedEvent]:
    port = ActivitySecondaryAdapterPostgres(db)
    seeded = []
    for index, at in enumerate(INSTANTS):
        seeded.append(record(f"ws-{index}", at, workspace="ws-1" if index % 2 else "ws-x"))
        seeded.append(page_view(f"page-{index}", at, workspace=None, page="/account/usage"))
        seeded.append(
            record(
                f"denied-{index}",
                at,
                event_type=ACTION_DENIED,
                kind="nexus:GetOrganization",
                category="access",
                outcome="denied",
            )
        )
    seeded.append(record("bob", INSTANTS[-1], user="bob"))
    await port.apply_activity(seeded, not_before=LONG_AGO)
    await db.commit()
    return seeded


@pytest.mark.asyncio
@pytest.mark.parametrize("zone", ZONES)
async def test_kpi_calendar_and_feed_agree_in_every_time_zone(db, zone: str) -> None:
    seeded = await _seed(db)
    service = AccountUsageService(
        AccountUsageSecondaryAdapterPostgres(db),
        ActivitySecondaryAdapterPostgres(db),
        now=lambda: NOW,
    )
    mine = [e for e in seeded if e.user_id == "alice"]
    for period in ("this_week", "this_month", "this_year"):
        for selection, kept in (
            (ALL, mine),
            (selection_of(None, None, None), [e for e in mine if e.category != "access"]),
            (
                ActivityFilter(types=(type_key(TRACKER_TYPE, "page_viewed"),)),
                [e for e in mine if e.kind == "page_viewed"],
            ),
            (ActivityFilter(outcomes=("denied",)), [e for e in mine if e.outcome == "denied"]),
        ):
            usage = await service.usage("alice", period, zone, selection, limit=5)
            days = {d.date: d.events for d in usage.days}
            expected = Counter(_local_day(e.timestamp, zone) for e in kept)
            # Each local day holds exactly its records: fractional offsets and daylight
            # saving changes included.
            assert {d: n for d, n in days.items() if n} == {
                d: n for d, n in expected.items() if d in days
            }, (period, zone)
            in_period = sum(n for d, n in days.items() if d >= usage.period_start)
            assert usage.total_events == in_period == usage.feed.total, (period, zone, selection)
            assert len(usage.feed.events) == min(5, usage.feed.total)
            assert [e.timestamp for e in usage.feed.events] == sorted(
                (e.timestamp for e in usage.feed.events), reverse=True
            )


@pytest.mark.asyncio
async def test_week_runs_from_monday_and_the_calendar_is_a_year(db) -> None:
    await _seed(db)
    service = AccountUsageService(
        AccountUsageSecondaryAdapterPostgres(db),
        ActivitySecondaryAdapterPostgres(db),
        now=lambda: NOW,
    )
    week = await service.usage("alice", "this_week", "Asia/Kathmandu", ALL)
    assert week.period_start == "2026-12-21"  # Monday 21 December, Kathmandu
    assert len(week.days) == 365 and week.days[-1].date == "2026-12-21"
    paris = await service.usage("alice", "this_week", "Europe/Paris", ALL)
    assert paris.period_start == "2026-12-21"
    year = await service.usage("alice", "this_year", "UTC", ALL)
    assert year.period_start == "2026-01-01"
    # The first instant (23:50 on 31 December UTC) is last year's in UTC.
    assert (
        year.total_events
        == year.feed.total
        == sum(3 for at in INSTANTS if at >= datetime(2026, 1, 1))
    )


@pytest.mark.asyncio
async def test_usage_is_personal_and_lists_what_the_period_holds(db) -> None:
    await _seed(db)
    service = AccountUsageService(
        AccountUsageSecondaryAdapterPostgres(db),
        ActivitySecondaryAdapterPostgres(db),
        now=lambda: NOW,
    )
    usage = await service.usage("alice", "this_month", "UTC", selection_of(None, None, None))
    assert {e.user_id for e in usage.feed.events} == {None}  # no person named in one's own feed
    assert {c.name for c in usage.facets.categories} == {"interaction", "activity", "access"}
    labels = {t.key: t.label for t in usage.facets.types}
    assert labels[type_key(TRACKER_TYPE, "page_viewed")] == "Page viewed"
    assert labels[type_key(ACTION_DENIED, "nexus:GetOrganization")] == "Get organization"
    assert labels[CREATE_WORKSPACE] == "Create workspace"
    names = {e.workspace_name for e in usage.feed.events}
    assert names <= {"Space ws-1", "Space ws-x", None}
    own = selection_of(None, None, None)
    first = await service.usage("alice", "this_month", "UTC", own, limit=4)
    page = await service.usage("alice", "this_month", "UTC", own, limit=2, offset=2)
    assert first.feed.total == page.feed.total == usage.feed.total >= 4
    assert page.feed.offset == 2
    assert [e.id for e in page.feed.events] == [e.id for e in first.feed.events][2:4]
    eve = await service.usage("eve", "this_year", "UTC", ALL)
    assert eve.total_events == eve.feed.total == 0 and eve.facets.types == []


@pytest.mark.asyncio
async def test_page_views_stay_the_trackers(db) -> None:
    writer = AnalyticsSecondaryAdapterPostgresEvents(db)
    at = datetime(2026, 12, 21, 9)
    await writer.apply_events(
        [
            RecordedEvent(
                event_id=f"p{i}",
                timestamp=at,
                session_id="s",
                event_name="page_viewed",
                user_id="alice",
                page_path="/home",
            )
            for i in range(2)
        ],
        not_before=LONG_AGO,
    )
    await db.commit()
    service = AccountUsageService(
        AccountUsageSecondaryAdapterPostgres(db),
        ActivitySecondaryAdapterPostgres(db),
        now=lambda: NOW,
    )
    usage = await service.usage("alice", "this_week", "UTC", ALL)
    assert (usage.page_views, usage.top_page and usage.top_page.views) == (2, 2)
    assert usage.total_events == 0  # the rollups' events are not the activity's


# -- organization and workspace analytics ---------------------------------------------

ORG_A = AnalyticsScope(
    "organization", "org-a", ("ws-1", "ws-2"), ("alice", "bob"), organization_pages=True
)
WS_1 = AnalyticsScope("workspace", "org-a", ("ws-1",), ("alice", "bob"))


@pytest.mark.asyncio
async def test_scopes_count_their_members_in_their_workspaces_only(db) -> None:
    port = ActivitySecondaryAdapterPostgres(db)
    at = datetime(2026, 12, 21, 9)
    await port.apply_activity(
        [
            record("a-ws1", at),
            record("a-ws2", at, workspace="ws-2"),
            record("b-ws1", at, user="bob"),
            record("a-org", at, workspace=None, organization="org-a"),  # the org's own
            record("a-other-org", at, workspace="ws-x"),
            record("eve-ws1", at, user="eve"),  # not a member
            record("a-account", at, workspace=None),  # personal: no organization
            # Recorded while ws-1 belonged to org-b: stays org-b's.
            record("a-moved", at, organization="org-b"),
        ],
        not_before=LONG_AGO,
    )
    await db.commit()
    reader = ActivityReader(port)
    today = resolve_period("today", "UTC", NOW)
    org = await reader.read(ORG_A, counted=today, listed=today, selection=ALL, with_people=True)
    assert sum(org.counts) == org.feed.total == 4
    assert {e.id for e in org.feed.events} == {"a-ws1", "a-ws2", "b-ws1", "a-org"}
    assert {e.user_email for e in org.feed.events} == {"alice@example.com", "bob@example.com"}
    ws = await reader.read(WS_1, counted=today, listed=today, selection=ALL, with_people=True)
    assert {e.id for e in ws.feed.events} == {"a-ws1", "b-ws1", "a-moved"}
    only_bob = await reader.read(
        WS_1.narrowed(user_id="bob"), counted=today, listed=today, selection=ALL
    )
    assert [e.id for e in only_bob.feed.events] == ["b-ws1"]
    # The platform (#2192): what counts in one of its organizations, nothing more.
    org_b = AnalyticsScope("organization", "org-b", ("ws-x",), ("alice",))
    org_c = AnalyticsScope("organization", "org-c", (), ("eve",))
    platform = await reader.read(
        AnalyticsScope.platform([ORG_A, org_b, org_c]), counted=today, listed=today, selection=ALL
    )
    assert sum(platform.counts) == platform.feed.total == 5
    assert {e.id for e in platform.feed.events} == {
        "a-ws1",
        "a-ws2",
        "b-ws1",
        "a-org",
        "a-other-org",
    }
    nobody = AnalyticsScope("workspace", "org-a", ("ws-1",), ())
    empty = await reader.read(nobody, counted=today, listed=today, selection=ALL)
    assert sum(empty.counts) == empty.feed.total == 0


@pytest.mark.asyncio
async def test_unknown_types_are_choices_and_filters_compose(db) -> None:
    port = ActivitySecondaryAdapterPostgres(db)
    at = datetime(2026, 12, 21, 9)
    module_type = "http://example.com/billing/InvoiceIssued"
    await port.apply_activity(
        [
            record("m1", at, event_type=module_type),
            record("m2", at, event_type=module_type, outcome="failure"),
            record("s1", at, event_type=SIGN_IN),
            record("o1", at, event_type=OBJECT_PUT),
        ],
        not_before=LONG_AGO,
    )
    await db.commit()
    reader = ActivityReader(port)
    today = resolve_period("today", "UTC", NOW)
    read = await reader.read(
        "alice",
        counted=today,
        listed=today,
        selection=ActivityFilter(types=(module_type, SIGN_IN), outcomes=("success",)),
    )
    assert sum(read.counts) == read.feed.total == 2
    assert {e.id for e in read.feed.events} == {"m1", "s1"}
    facet = {t.key: t for t in read.facets.types}[module_type]
    assert (facet.label, facet.count, facet.service) == ("Invoice issued", 2, "platform")
    assert {o.name: o.count for o in read.facets.outcomes} == {"success": 3, "failure": 1}


def test_quarter_floors_to_the_quarter_hour() -> None:
    assert quarter(datetime(2026, 1, 1, 9, 44, 59, 999)) == datetime(2026, 1, 1, 9, 30)
    assert quarter(datetime(2026, 1, 1, 9, 45)) == datetime(2026, 1, 1, 9, 45)
