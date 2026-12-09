"""The one-time copy of the sign-in history of ``audit_logs`` into the event log
(#1941, ``auth_events_v1``): each sign-in, sign-out and token revocation becomes its
event, with its time and person, once whatever the number of starts; a row of another
kind is counted, not guessed; the administration changes are left to
``audit_events_v1``; nothing personal beyond ids and codes is copied."""

import asyncio
import json
import re
from pathlib import Path

import pytest
from naas_abi.apps.nexus.apps.api.app.services.oidc import auth_logs_migration as migration
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary import (
    audit_logs_migration,
)
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.EventService import EventService
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

ABI = "http://ontology.naas.ai/abi/"
SIGN_IN = f"{ABI}identity/SignIn"
SIGN_OUT = f"{ABI}identity/SignOut"
TOKEN_REVOCATION = f"{ABI}iam/TokenRevocation"
MIGRATIONS = Path(__file__).parents[3] / "migrations"
ROWS = [
    # id, user_id, action, details, success, created_at
    ("audit-l1", "u1", "login", {"method": "oidc"}, True, "2026-10-05 08:00:00"),
    (
        "audit-l2",
        None,
        "login",
        {"method": "oidc", "reason": "browser_mismatch"},
        False,
        "2026-10-05 08:01:00",
    ),
    # The old built-in login kept the email typed: it is not copied.
    (
        "audit-l3",
        None,
        "login",
        {"reason": "user_not_found", "email": "who@example.com"},
        False,
        "2026-10-05 08:02:00",
    ),
    ("audit-o1", "u1", "logout", None, True, "2026-10-05 09:00:00"),
    (
        "audit-t1",
        "u1",
        "token_revocation",
        {"reason": "password_change"},
        True,
        "2026-10-05 10:00:00",
    ),
    # Kinds no type names: counted, left in the table.
    ("audit-r1", "u1", "register", None, True, "2026-01-01 08:00:00"),
    ("audit-r2", "u1", "token_refresh", None, True, "2026-01-01 08:30:00"),
    ("audit-r3", "u1", "token_refresh", "not json", True, "2026-01-01 08:31:00"),
    # The administration changes are audit_events_v1's.
    ("audit-a1", "u1", "iam.attach_policy", {"phase": "succeeded"}, True, "2026-10-01 09:00:00"),
    ("audit-g1", "u1", "group_member_added", {"member_id": "u3"}, True, "2026-10-03 11:00:00"),
]
COPIED = {"audit-l1", "audit-l2", "audit-l3", "audit-o1", "audit-t1"}


def _ddl(table: str, file: str) -> str:
    found = re.search(
        rf"CREATE TABLE IF NOT EXISTS {table} \(.*?\n\);", (MIGRATIONS / file).read_text(), re.S
    )
    assert found, f"{table} DDL not found in {file}"
    return found.group(0)


@pytest.fixture
def engine(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.db'}")

    async def create():
        async with engine.begin() as conn:
            await conn.execute(text(_ddl("users", "0001_initial.sql")))
            await conn.execute(text(_ddl("audit_logs", "0002_security_enhancements.sql")))
            await conn.execute(
                text(
                    "INSERT INTO users (id, email, name, hashed_password) "
                    "VALUES ('u1', 'ada@example.com', 'Ada', 'x')"
                )
            )
            for row_id, user, action, details, success, at in ROWS:
                await conn.execute(
                    text(
                        "INSERT INTO audit_logs (id, user_id, action, details, ip_address, "
                        "user_agent, success, created_at) VALUES "
                        "(:id, :u, :a, :d, '203.0.113.7', 'Browser/1.0', :s, :at)"
                    ),
                    {
                        "id": row_id,
                        "u": user,
                        "a": action,
                        "d": details
                        if isinstance(details, str) or details is None
                        else json.dumps(details),
                        "s": success,
                        "at": at,
                    },
                )

    asyncio.run(create())
    yield engine
    asyncio.run(engine.dispose())


@pytest.fixture
def events(tmp_path):
    return EventService(adapter=EventSQLiteAdapter(str(tmp_path / "events.sqlite")))


def _stored(events):
    return {
        row.id.removeprefix(migration.EVENT_NAMESPACE): (
            row.event_type,
            row.timestamp,
            json.loads(row.payload),
        )
        for row in events.query_stored()
    }


def test_each_sign_in_sign_out_and_revocation_becomes_its_event(engine, events):
    report = asyncio.run(migration.migrate(lambda: engine, events))

    assert report is not None and (report.copied, report.already) == (5, 0)
    assert dict(report.skipped) == {"register": 1, "token_refresh": 2}
    stored = _stored(events)
    assert set(stored) == COPIED

    kind, at, signed_in = stored["audit-l1"]
    assert (kind, at[:19]) == (SIGN_IN, "2026-10-05T08:00:00")
    assert (signed_in["outcome"], signed_in["method"], signed_in["user_id"]) == (
        "signed_in",
        "oidc",
        "u1",
    )
    assert signed_in["actor_id"] == "u1" and signed_in.get("reason") is None

    kind, _, refused = stored["audit-l2"]
    assert kind == SIGN_IN
    assert (refused["outcome"], refused["reason"], refused["actor_id"]) == (
        "failed",
        "browser_mismatch",
        "",  # no one: not the copy's own account
    )
    assert refused.get("user_id") is None

    kind, _, signed_out = stored["audit-o1"]
    assert (kind, signed_out["user_id"], signed_out["actor_id"]) == (SIGN_OUT, "u1", "u1")

    kind, _, revoked = stored["audit-t1"]
    assert (kind, revoked["principal_id"]) == (TOKEN_REVOCATION, "u1")
    assert revoked["label"] == "token_revocation password_change"


def test_nothing_personal_beyond_ids_and_codes_is_copied(engine, events):
    asyncio.run(migration.migrate(lambda: engine, events))

    payloads = json.dumps([payload for _, _, payload in _stored(events).values()])
    for value in ("who@example.com", "203.0.113.7", "Browser/1.0", "ada@example.com"):
        assert value not in payloads
    _, _, old_login = _stored(events)["audit-l3"]
    assert (old_login["outcome"], old_login["reason"]) == ("failed", "user_not_found")


def test_the_copy_runs_once_and_is_recorded(engine, events):
    asyncio.run(migration.migrate(lambda: engine, events))
    assert asyncio.run(migration.migrate(lambda: engine, events)) is None

    async def recorded():
        async with engine.connect() as conn:
            return (
                await conn.execute(
                    text("SELECT report FROM iam_migrations WHERE name = :n"),
                    {"n": migration.MIGRATION_NAME},
                )
            ).one()

    (report,) = asyncio.run(recorded())
    assert json.loads(report) == {
        "copied": 5,
        "already": 0,
        "skipped": {"register": 1, "token_refresh": 2},
    }
    assert len(_stored(events)) == 5


def test_a_copy_interrupted_half_way_copies_no_row_twice(engine, events):
    asyncio.run(migration.migrate(lambda: engine, events))

    async def forget():
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM iam_migrations"))

    asyncio.run(forget())  # as if the start had stopped before recording it
    report = asyncio.run(migration.migrate(lambda: engine, events))

    assert report is not None and (report.copied, report.already) == (0, 5)
    assert len(_stored(events)) == 5


def test_without_an_event_log_nothing_is_recorded_for_the_next_start(engine, events):
    assert asyncio.run(migration.migrate(lambda: engine, None)) is None
    assert asyncio.run(migration.migrate(lambda: engine, events)).copied == 5


def test_the_two_copies_share_the_table_and_never_a_row(engine, events):
    """``audit_events_v1`` copies the administration changes, ``auth_events_v1`` the
    rest, in either order: each row once, under its own id; no row is deleted."""
    auth = asyncio.run(migration.migrate(lambda: engine, events))
    admin = asyncio.run(audit_logs_migration.migrate(lambda: engine, events))

    assert (auth.copied, admin.copied) == (5, 2)
    assert set(_stored(events)) == COPIED | {"audit-a1", "audit-g1"}

    async def rows():
        async with engine.connect() as conn:
            return (await conn.execute(text("SELECT COUNT(*) FROM audit_logs"))).scalar_one()

    assert asyncio.run(rows()) == len(ROWS)
