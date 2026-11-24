"""#904 An3: the rows that only grow are purged on a schedule: rate limit events
past every window, and sessions that ended long ago."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
from naas_abi.apps.nexus.apps.api.app.models import AuthSessionModel, UserModel
from naas_abi.apps.nexus.apps.api.app.services import housekeeping, rate_limit
from sqlalchemy import select, text

NOW = datetime(2026, 11, 24, 12, 0, 0)


def _session(
    id: str, user: str, *, created_days: int, ended_days: int | None = None, how="revoked"
):
    created = NOW - timedelta(days=created_days)
    ended = NOW - timedelta(days=ended_days) if ended_days is not None else None
    return AuthSessionModel(
        id=id,
        user_id=user,
        principal_id=f"p-{user}",
        provider="idp",
        group_ids="[]",
        refresh_at=NOW + timedelta(minutes=5),
        expires_at=ended if how == "expired" and ended else NOW + timedelta(days=7),
        created_at=created,
        revoked_at=ended if how == "revoked" else None,
    )


@pytest.mark.asyncio
async def test_housekeeping_purges_old_rate_limit_events_and_ended_sessions(
    nexus_db, monkeypatch
) -> None:
    engine = nexus_db.kw["bind"]
    monkeypatch.setattr(rate_limit, "async_engine", engine)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE rate_limit_events "
                "(id TEXT PRIMARY KEY, identifier TEXT, endpoint TEXT, created_at TIMESTAMP)"
            )
        )
        for id, age in (("old", timedelta(days=2)), ("recent", timedelta(minutes=5))):
            await conn.execute(
                text("INSERT INTO rate_limit_events VALUES (:id, 'ip:1', '/x', :at)"),
                {"id": id, "at": datetime.utcnow() - age},
            )
    async with nexus_db() as db:
        for user in ("a", "b", "c"):
            db.add(UserModel(id=user, email=f"{user}@example.com", name=user))
        db.add_all(
            [
                _session("a-old", "a", created_days=60, ended_days=59),
                _session("a-live", "a", created_days=1),
                # B's only session: kept, view-as reads the groups it recorded.
                _session("b-only", "b", created_days=90, ended_days=89, how="expired"),
                # Ended within the retention: kept.
                _session("c-recent", "c", created_days=10, ended_days=9),
                _session("c-live", "c", created_days=5),
                _session("c-expired", "c", created_days=70, ended_days=60, how="expired"),
            ]
        )
        await db.commit()

    await housekeeping.run_housekeeping(nexus_db, now=NOW)

    async with engine.connect() as conn:
        events = (await conn.execute(text("SELECT id FROM rate_limit_events"))).scalars().all()
    async with nexus_db() as db:
        sessions = (await db.execute(select(AuthSessionModel.id))).scalars().all()
    assert sorted(events) == ["recent"]
    assert sorted(sessions) == ["a-live", "b-only", "c-live", "c-recent"]


@pytest.mark.asyncio
async def test_housekeeping_runs_on_a_schedule_and_survives_a_failure(monkeypatch) -> None:
    runs: list[int] = []

    async def run(sessions, now=None):
        runs.append(1)
        if len(runs) == 1:
            raise RuntimeError("database away")
        if len(runs) >= 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(housekeeping, "run_housekeeping", run)

    with pytest.raises(asyncio.CancelledError):
        await housekeeping.housekeeping_loop(object(), every=0)

    assert len(runs) == 3


def test_the_api_starts_the_housekeeping() -> None:
    import importlib.util
    from pathlib import Path

    # Read, not imported: importing main builds the app.
    spec = importlib.util.find_spec("naas_abi.apps.nexus.apps.api.app.main")
    assert spec is not None and spec.origin is not None
    source = Path(spec.origin).read_text()
    startup = source[source.index("async def _startup(") :]

    assert "start_housekeeping(" in startup
    assert "start_socket_revalidation(" in startup


@pytest.mark.asyncio
async def test_a_failed_step_does_not_skip_the_other(nexus_db, monkeypatch) -> None:
    async def broken() -> None:
        raise RuntimeError("rate_limit_events is locked")

    monkeypatch.setattr(rate_limit, "cleanup_old_rate_limit_events", broken)
    async with nexus_db() as db:
        db.add(UserModel(id="a", email="a@example.com", name="a"))
        db.add_all(
            [
                _session("a-old", "a", created_days=60, ended_days=59),
                _session("a-live", "a", created_days=1),
            ]
        )
        await db.commit()

    await housekeeping.run_housekeeping(nexus_db, now=NOW)

    async with nexus_db() as db:
        sessions = (await db.execute(select(AuthSessionModel.id))).scalars().all()
    assert sessions == ["a-live"]
