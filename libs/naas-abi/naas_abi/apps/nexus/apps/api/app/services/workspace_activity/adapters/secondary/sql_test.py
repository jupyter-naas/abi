"""The ``workspace_activity`` table: written, coalesced, paged, with the actor's name."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from naas_abi.apps.nexus.apps.api.app.core.database import (
    run_migration_statements,
    split_statements,
)
from naas_abi.apps.nexus.apps.api.app.models import UserModel
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.sql import (
    SqlActivityStore,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import ActivityEntry
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

MIGRATIONS = Path(__file__).parents[5] / "migrations"
MIGRATION = MIGRATIONS / "0075_workspace_activity.sql"
LABEL_MIGRATION = MIGRATIONS / "0076_workspace_activity_label.sql"

T0 = datetime(2026, 12, 2, 9, 0, 0, 500)


def entry(i: int, **fields) -> ActivityEntry:
    values = {
        "id": f"e-{i:02d}",
        "workspace_id": "ws-1",
        "actor_id": "alice",
        "action": "created",
        "resource_type": "task",
        "resource_id": f"t-{i}",
        "summary": f"Task {i}",
        "created_at": T0 + timedelta(seconds=i),
    }
    return ActivityEntry(**{**values, **fields})


async def test_rows_page_newest_first_with_the_actors_name(nexus_db) -> None:
    async with nexus_db() as db:
        db.add(UserModel(id="alice", email="alice@example.org", name="Alice"))
        await db.commit()
    store = SqlActivityStore(lambda: nexus_db.kw["bind"])
    for i in range(4):
        await store.append(entry(i))
    await store.append(entry(9, workspace_id="ws-2"))
    # Two changes at the same time are both read, one per side of the cursor.
    await store.append(entry(10, created_at=T0 + timedelta(seconds=3), actor_id="gone"))

    first = await store.page("ws-1", limit=2)
    assert [e.id for e in first] == ["e-10", "e-03"]
    assert [e.actor_name for e in first] == ["", "Alice"]
    rest = await store.page("ws-1", before=first[-1].cursor, limit=10)
    assert [e.id for e in rest] == ["e-02", "e-01", "e-00"]
    assert rest[0].created_at == T0 + timedelta(seconds=2)
    one = await store.page("ws-1", resource_type="task", resource_id="t-1")
    assert [e.id for e in one] == ["e-01"]


async def test_a_rows_label_is_kept(nexus_db) -> None:
    store = SqlActivityStore(lambda: nexus_db.kw["bind"])
    await store.append(entry(1, label="Write spec"))
    await store.append(entry(2))
    assert [(e.id, e.label) for e in await store.page("ws-1")] == [
        ("e-02", ""),
        ("e-01", "Write spec"),
    ]


async def test_latest_and_touch_move_one_change(nexus_db) -> None:
    store = SqlActivityStore(lambda: nexus_db.kw["bind"])
    await store.append(entry(1, resource_id="deck", action="updated"))
    await store.append(entry(2, resource_id="deck", action="updated"))
    latest = await store.latest("ws-1", "task", "deck")
    assert latest is not None and latest.id == "e-02"
    later = T0 + timedelta(minutes=5)
    await store.touch("e-01", summary="Saved", label="Board deck", at=later)
    moved = await store.latest("ws-1", "task", "deck")
    assert moved is not None and (moved.id, moved.summary, moved.label, moved.created_at) == (
        "e-01",
        "Saved",
        "Board deck",
        later,
    )


async def test_the_migration_runs_twice_and_makes_the_table_the_store_writes(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}")
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE workspaces (id VARCHAR(255) PRIMARY KEY)"))
        await conn.run_sync(lambda sync: UserModel.__table__.create(sync))
    for _ in range(2):
        await run_migration_statements(split_statements(MIGRATION.read_text()), "sqlite", engine)
    async with engine.begin() as conn:  # a row recorded before the label
        await conn.execute(
            text(
                "INSERT INTO workspace_activity (id, workspace_id, action, resource_type,"
                " resource_id, created_at) VALUES ('e-01', 'ws-1', 'created', 'task', 't-1',"
                " '2026-12-02 09:00:01')"
            )
        )
    store = SqlActivityStore(lambda: engine)
    for _ in range(2):
        await run_migration_statements(
            split_statements(LABEL_MIGRATION.read_text()), "sqlite", engine
        )
    await store.append(entry(2, label="Write spec"))
    assert [(e.id, e.label) for e in await store.page("ws-1")] == [
        ("e-02", "Write spec"),
        ("e-01", ""),
    ]
    await engine.dispose()
