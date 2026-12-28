"""The activity projection's cost (#2136): projection throughput and lag, and the
latency of its reads over a year of records.

    python -m naas_abi.apps.nexus.apps.api.app.services.analytics.activity_benchmark \\
        postgresql+asyncpg://user:pass@host:5432/bench [records] [runs]

The database (its name must contain ``bench``: every Nexus table is dropped) is
emptied and seeded: 10 organizations of 10 workspaces, 20 members per workspace and
``records`` (1,000,000 by default) attributed records over the last 365 days, in the
mix the FRV log showed (two thirds IAM decisions and service effects, a third
actions and navigation), applied through ``apply_activity`` in batches of 500: the
projection's throughput. Then:

- **lag**: a real EventService (SQLite, in a temporary directory) holds 20,000 mixed
  records, of which a third attributed; ``AnalyticsJobs.drain_activity`` reads and
  applies them: records per second from the log to the committed projection;
- **reads**, ``runs`` times each, p50 and p95: Account Usage of one person for this
  week, this month and this year (the year's calendar, the facets and a feed page;
  also a feed page at offset 1,000), an organization's and a workspace's activity for
  this month.
"""

from __future__ import annotations

import asyncio
import random
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.database import Base
from naas_abi.apps.nexus.apps.api.app.models import OrganizationModel, UserModel, WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.analytics.activity_service import (
    ActivityReader,
    selection_of,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.secondary.analytics__secondary_adapter__activity import (  # noqa: E501
    ActivitySecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.secondary.analytics__secondary_adapter__postgres import (  # noqa: E501
    AccountUsageSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.periods import resolve_period
from naas_abi.apps.nexus.apps.api.app.services.analytics.port import AnalyticsScope
from naas_abi.apps.nexus.apps.api.app.services.analytics.usage_service import AccountUsageService
from naas_abi.apps.nexus.apps.api.app.services.event_log.normalize import (
    ACTION_DENIED,
    ACTION_PERFORMED,
    NormalizedEvent,
    category_of,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ORGS = 10
WORKSPACES_PER_ORG = 10
MEMBERS_PER_WORKSPACE = 20
ABI = "http://ontology.naas.ai/abi/"
NEXUS = "http://ontology.naas.ai/nexus/"
TRACKER = f"{ABI}nexus/analytics/AnalyticsEventRecorded"
# (type, kind, outcome, weight): the FRV sample's attributed mix, roughly.
MIX: list[tuple[str, str, str, int]] = [
    (ACTION_PERFORMED, "nexus:CreateConversation", "success", 18),
    (ACTION_PERFORMED, "nexus:PutFile", "success", 6),
    (ACTION_DENIED, "nexus:GetOrganization", "denied", 22),
    (f"{ABI}triple_store/TriplesInserted", "", "success", 12),
    (f"{ABI}object_storage/ObjectPut", "", "success", 8),
    (f"{ABI}document/DocumentsPut", "", "success", 4),
    (TRACKER, "page_viewed", "success", 20),
    (TRACKER, "session_started", "success", 2),
    (f"{ABI}identity/SignIn", "", "success", 1),
    (f"{NEXUS}OpenSession", "", "success", 1),
    (f"{NEXUS}UpdateWorkspace", "", "success", 2),
    (f"{ABI}agent/AgentMessageSent", "", "success", 4),
]


def _people() -> list[tuple[str, str, str]]:
    return [
        (f"user-{o:02d}-{w:02d}-{m:02d}", f"ws-{o:02d}-{w:02d}", f"org-{o:02d}")
        for o in range(ORGS)
        for w in range(WORKSPACES_PER_ORG)
        for m in range(MEMBERS_PER_WORKSPACE)
    ]


def _records(count: int, now: datetime, rng: random.Random) -> list[NormalizedEvent]:
    people = _people()
    weights = [w for *_, w in MIX]
    end = now.astimezone(UTC).replace(tzinfo=None)  # the tables hold naive UTC
    start = end - timedelta(days=365)
    span = (end - start).total_seconds()
    found = []
    for index in range(count):
        event_type, kind, outcome, _ = rng.choices(MIX, weights)[0]
        user, workspace, org = rng.choice(people)
        found.append(
            NormalizedEvent(
                key=f"http://ontology.naas.ai/abi/bench-{index}",
                seq=index + 1,
                event_type=event_type,
                kind=kind,
                label="",
                service="",
                category=category_of(event_type),
                outcome=outcome,  # type: ignore[arg-type]
                timestamp=start + timedelta(seconds=rng.random() * span),
                user_id=user,
                attribution="actor",
                workspace_id=workspace,
                organization_id=org,
                page_path="/workspace/home" if event_type == TRACKER else None,
            )
        )
    return found


async def seed(engine, count: int, now: datetime) -> float:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(engine) as db:
        db.add(UserModel(id="x", email="owner@bench.test", name="Owner"))
        for user, _workspace, _org in _people():
            db.add(UserModel(id=user, email=f"{user}@bench.test", name=user))
        await db.flush()
        for o in range(ORGS):
            db.add(OrganizationModel(id=f"org-{o:02d}", name=f"O{o}", slug=f"o{o}", owner_id="x"))
        await db.flush()
        for o in range(ORGS):
            for w in range(WORKSPACES_PER_ORG):
                ws = f"ws-{o:02d}-{w:02d}"
                db.add(
                    WorkspaceModel(
                        id=ws, name=ws, slug=ws, owner_id="x", organization_id=f"org-{o:02d}"
                    )
                )
        await db.commit()
    records = _records(count, now, random.Random(7))
    started = time.perf_counter()
    async with AsyncSession(engine) as db:
        port = ActivitySecondaryAdapterPostgres(db)
        for index in range(0, len(records), 500):
            await port.apply_activity(records[index : index + 500], not_before=datetime(2000, 1, 1))
            await db.commit()
    return len(records) / (time.perf_counter() - started)


def _lag(engine_url: str, count: int = 20_000) -> float:
    """Records per second from a real log to the committed projection."""
    from naas_abi.apps.nexus.apps.api.app.services.analytics.jobs import AnalyticsJobs
    from naas_abi.apps.nexus.apps.api.app.services.analytics.ontologies.AnalyticsEventOntology import (  # noqa: E501
        AnalyticsEventRecorded,
    )
    from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
        EventSQLiteAdapter,
    )
    from naas_abi_core.services.event.EventService import EventService
    from naas_abi_core.services.event.ontologies.modules.EventOntology import LogProcess

    class Effect(LogProcess):
        _class_uri = f"{ABI}triple_store/TriplesInserted"

    with tempfile.TemporaryDirectory() as directory:
        events = EventService(EventSQLiteAdapter(str(Path(directory) / "events.sqlite")))
        people = _people()
        batch: list[Any] = []
        for index in range(count):
            user = people[index % len(people)][0]
            if index % 3 == 0:
                batch.append(
                    AnalyticsEventRecorded(
                        event_id=f"e{index}",
                        timestamp=datetime.now(UTC).isoformat(),
                        event_name="page_viewed",
                        user_id=user,
                        session_id="s",
                        page_path="/home",
                        payload_json="{}",
                    )
                )
            else:
                batch.append(Effect(actor_id="sa_module", actor_user_id=""))
            if len(batch) == 500:
                events.publish_many(batch)
                batch = []
        if batch:
            events.publish_many(batch)

        async def drain() -> float:
            engine = create_async_engine(engine_url)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            jobs = AnalyticsJobs(sessions, events=events)
            started = time.perf_counter()
            read = await jobs.drain_activity()
            elapsed = time.perf_counter() - started
            await engine.dispose()
            return read / elapsed

        return asyncio.run(drain())


def _summary(name: str, timings: list[float]) -> str:
    ms = sorted(t * 1000 for t in timings)
    p95 = ms[max(0, int(round(0.95 * len(ms))) - 1)]
    return f"{name:<38} p50 {statistics.median(ms):7.1f} ms   p95 {p95:7.1f} ms"


async def reads(engine, runs: int, now: datetime) -> list[str]:
    rng = random.Random(11)
    people = _people()
    own = selection_of(None, None, None)
    lines = []

    async def timed(name: str, read) -> None:
        timings = []
        for _ in range(runs):
            async with AsyncSession(engine) as db:
                started = time.perf_counter()
                await read(db)
                timings.append(time.perf_counter() - started)
        lines.append(_summary(name, timings))

    for period in ("this_week", "this_month", "this_year"):

        async def usage(db, period=period):
            user = rng.choice(people)[0]
            await AccountUsageService(
                AccountUsageSecondaryAdapterPostgres(db),
                ActivitySecondaryAdapterPostgres(db),
                now=lambda: now,
            ).usage(user, period, "Europe/Paris", own)

        await timed(f"usage {period}", usage)

    async def deep_page(db):
        user = rng.choice(people)[0]
        window = resolve_period("this_month", "UTC", now)
        await ActivitySecondaryAdapterPostgres(db).activity_feed(
            user, window, own, limit=50, offset=1000
        )

    await timed("usage feed page at offset 1,000", deep_page)

    def org_scope(o: int, w: int | None = None) -> AnalyticsScope:
        members = tuple(
            u
            for u, ws, org in people
            if org == f"org-{o:02d}" and (w is None or ws.endswith(f"-{w:02d}"))
        )
        workspaces = tuple(
            f"ws-{o:02d}-{i:02d}" for i in range(WORKSPACES_PER_ORG) if w is None or i == w
        )
        kind = "organization" if w is None else "workspace"
        return AnalyticsScope(kind, f"org-{o:02d}", workspaces, members, "Europe/Paris")

    for name, scope_of in (
        ("organization activity this_month", lambda: org_scope(rng.randrange(ORGS))),
        (
            "workspace activity this_month",
            lambda: org_scope(rng.randrange(ORGS), rng.randrange(WORKSPACES_PER_ORG)),
        ),
    ):

        async def scoped(db, scope_of=scope_of):
            scope = scope_of()
            window = resolve_period("this_month", scope.timezone, now)
            await ActivityReader(ActivitySecondaryAdapterPostgres(db)).read(
                scope, counted=window, listed=window, selection=own, with_people=True
            )

        await timed(name, scoped)
    return lines


async def main(url: str, count: int, runs: int) -> None:
    if "bench" not in url.rsplit("/", 1)[-1]:
        raise SystemExit("The database's name must contain 'bench': its tables are dropped.")
    now = datetime.now(UTC)
    engine = create_async_engine(url)
    throughput = await seed(engine, count, now)
    print(f"projection: {count:,} records applied at {throughput:,.0f} records/s")
    for line in await reads(engine, runs, now):
        print(line)
    await engine.dispose()
    print(f"log to projection: {_lag_in_thread(url):,.0f} records/s (EventService on SQLite)")


def _lag_in_thread(url: str) -> float:
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        return pool.submit(_lag, url).result()


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        raise SystemExit(__doc__)
    asyncio.run(
        main(
            args[0],
            int(args[1]) if len(args) > 1 else 1_000_000,
            int(args[2]) if len(args) > 2 else 30,
        )
    )
