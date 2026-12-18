"""The one-time copy of ``audit_logs`` into the event log (#1866): every row becomes
its kind of change with its time, administrator and outcome, once, whatever the
number of starts; then the history reads it."""

import asyncio
import json
import re
from pathlib import Path

import pytest
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary import (
    audit_logs_migration as migration,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
    IAM_PREFIX,
    OTHER_CHANGE,
    EventAdminAuditLog,
    audit_types,
)
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.EventService import EventService
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

ABI = "http://ontology.naas.ai/abi/"
MIGRATIONS = Path(__file__).parents[5] / "migrations"
ROWS = [
    # id, user_id, action, resource_type, resource_id, details, success, created_at
    (
        "audit-a1",
        "u1",
        "iam.attach_policy",
        "iam",
        "builtin.admin/u2",
        {"phase": "requested", "detail": "at abi:acme:-"},
        True,
        "2026-10-01 09:00:00",
    ),
    (
        "audit-a2",
        "u1",
        "iam.attach_policy",
        "iam",
        "builtin.admin/u2",
        {"phase": "failed", "error": "PermissionDeniedError"},
        False,
        "2026-10-01 09:00:01",
    ),
    (
        "audit-s1",
        None,
        "sysadmin.trigger",
        "jobs",
        "acme.flows/ingest",
        {"phase": "succeeded", "via": "api_key"},
        True,
        "2026-10-02 10:00:00",
    ),
    (
        "audit-g1",
        "u1",
        "group_member_added",
        "iam_group",
        "grp-1",
        {"member_id": "u3", "container": "abi:nexus:organization/acme"},
        True,
        "2026-10-03 11:00:00",
    ),
    ("audit-o1", "u1", "iam.put_set", "iam", "set-1", None, True, "2026-10-04 12:00:00"),
    # Not an administration change: stays where it is.
    ("audit-l1", "u1", "login", None, None, {"method": "oidc"}, True, "2026-10-05 08:00:00"),
]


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
            for row_id, user, action, kind, resource, details, success, at in ROWS:
                await conn.execute(
                    text(
                        "INSERT INTO audit_logs (id, user_id, action, resource_type, "
                        "resource_id, details, success, created_at) VALUES "
                        "(:id, :u, :a, :t, :r, :d, :s, :at)"
                    ),
                    {
                        "id": row_id,
                        "u": user,
                        "a": action,
                        "t": kind,
                        "r": resource,
                        "d": json.dumps(details) if details else None,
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
        row.id: (row.event_type, row.timestamp, json.loads(row.payload))
        for row in events.query_stored()
    }


def test_every_administration_row_becomes_its_kind_of_change(engine, events):
    report = asyncio.run(migration.migrate(lambda: engine, events))

    assert report is not None and (report.copied, report.already) == (5, 0)
    assert dict(report.other) == {"iam.put_set": 1}
    stored = _stored(events)
    assert set(stored) == {
        f"{migration.EVENT_NAMESPACE}{row_id}"
        for row_id in ("audit-a1", "audit-a2", "audit-s1", "audit-g1", "audit-o1")
    }
    kind, at, failed = stored[f"{migration.EVENT_NAMESPACE}audit-a2"]
    assert kind == f"{ABI}iam/PolicyAttachmentChange"
    assert at.startswith("2026-10-01T09:00:01")
    assert (failed["phase"], failed["error_type"], failed["actor_id"]) == (
        "failed",
        "PermissionDeniedError",
        "u1",
    )
    assert failed["audit_log_id"] == "audit-a2"
    kind, _, job = stored[f"{migration.EVENT_NAMESPACE}audit-s1"]
    assert kind == f"{ABI}sysadmin/JobChange"
    assert (job["via"], job["actor_id"], job["target_service"]) == ("api_key", "", "jobs")
    kind, _, joined = stored[f"{migration.EVENT_NAMESPACE}audit-g1"]
    assert kind == f"{ABI}iam/GroupMembershipChange"
    assert (joined["operation"], joined["phase"], joined["resource_id"]) == (
        "add_group_member",
        "succeeded",
        "grp-1",
    )
    assert joined["detail"] == "member u3 at abi:nexus:organization/acme"


def test_an_operation_no_type_names_is_an_other_change_not_a_guess(engine, events):
    asyncio.run(migration.migrate(lambda: engine, events))

    kind, at, other = _stored(events)[f"{migration.EVENT_NAMESPACE}audit-o1"]
    assert kind == f"{ABI}AdminChange" == OTHER_CHANGE
    assert at.startswith("2026-10-04T12:00:00")
    assert (other["operation"], other["phase"], other["resource_id"]) == (
        "put_set",
        "succeeded",
        "set-1",
    )
    assert (other["target_service"], other["actor_id"], other["audit_log_id"]) == (
        "iam",
        "u1",
        "audit-o1",
    )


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
    assert json.loads(report)["copied"] == 5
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


def test_the_history_reads_the_copied_rows_with_the_new_ones(engine, events):
    asyncio.run(migration.migrate(lambda: engine, events))

    async def names(ids):
        return {"u1": ("Ada", "ada@example.com")} if "u1" in ids else {}

    iam = EventAdminAuditLog(lambda: events, prefix=IAM_PREFIX, names=names)
    entries = asyncio.run(iam.history(service="iam"))
    assert [(e.operation, e.phase) for e in entries] == [
        ("put_set", "succeeded"),
        ("add_group_member", "succeeded"),
        ("attach_policy", "failed"),
        ("attach_policy", "requested"),
    ]
    assert entries[-1].actor == "Ada" and entries[-1].detail == "at abi:acme:-"
    assert entries[0].type == OTHER_CHANGE
    system = EventAdminAuditLog(lambda: events)
    (job,) = asyncio.run(system.history(service="jobs"))
    assert (job.actor, job.at) == ("ABI API key", "2026-10-02T10:00:00+00:00")
    # What Activity's Administration filter reads: both families and the other changes, any service.
    audit = asyncio.run(iam.history(types=audit_types()))
    assert [e.type.rsplit("/", 1)[-1] for e in audit] == [
        "AdminChange",
        "GroupMembershipChange",
        "JobChange",
        "PolicyAttachmentChange",
        "PolicyAttachmentChange",
    ]
    (other,) = asyncio.run(iam.history(types=[OTHER_CHANGE]))
    assert other.operation == "put_set"
