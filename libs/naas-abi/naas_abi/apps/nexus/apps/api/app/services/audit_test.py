from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import pytest
from naas_abi.apps.nexus.apps.api.app.services import audit
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import (
    ADD_MEMBER,
    REMOVE_MEMBER,
    GroupChange,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
    IAM_PREFIX,
    EventAdminAuditLog,
)
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.EventService import EventService


@pytest.mark.asyncio
async def test_a_group_change_is_recorded_in_the_event_log_under_who_asked(tmp_path) -> None:
    events = EventService(adapter=EventSQLiteAdapter(str(tmp_path / "events.sqlite")))
    log = EventAdminAuditLog(lambda: events, prefix=IAM_PREFIX)
    at = datetime(2026, 1, 1)
    await audit.audit_group_change(
        GroupChange(
            ADD_MEMBER, "grp_admins", "usr_bob", "abi:nexus:organization/acme", "alice", at
        ),
        log,
    )
    await audit.audit_group_change(
        GroupChange(REMOVE_MEMBER, "grp_people", "usr_bob", None, None, at), log
    )

    removed, added = await log.history()
    assert {added.type, removed.type} == {"http://ontology.naas.ai/abi/iam/GroupMembershipChange"}
    assert (added.operation, added.actor_id, added.resource_id, added.detail, added.phase) == (
        "add_group_member",
        "alice",
        "grp_admins",
        "member usr_bob at abi:nexus:organization/acme",
        "succeeded",
    )
    assert (removed.operation, removed.resource_id, removed.detail) == (
        "remove_group_member",
        "grp_people",
        "member usr_bob",
    )


# -- Nexus's own administration changes (#1868) ---------------------------------------


@pytest.mark.asyncio
async def test_a_change_is_recorded_requested_then_succeeded_under_who_asked(
    admin_changes,
) -> None:
    from types import SimpleNamespace

    async def change() -> str:
        assert [r.phase for r in admin_changes.records] == ["requested"]
        return "done"

    result = await audit.audited_change(
        "settings.",
        "servers",
        "create_server",
        "gpu-1",
        change,
        user=SimpleNamespace(id="alice"),
        detail="in ws-1",
    )
    assert result == "done"
    assert [
        (r.action.actor_id, r.action.service, r.action.operation, r.action.resource_id, r.phase)
        for r in admin_changes.records
    ] == [
        ("alice", "servers", "create_server", "gpu-1", "requested"),
        ("alice", "servers", "create_server", "gpu-1", "succeeded"),
    ]


@pytest.mark.asyncio
async def test_without_a_record_the_change_does_not_run(admin_changes) -> None:
    from fastapi import HTTPException

    ran = []

    async def change() -> None:
        ran.append(True)

    admin_changes.fail = "no event log"
    with pytest.raises(HTTPException) as refused:
        await audit.audited_change("organization.", "organizations", "add_domain", "o1", change)
    assert refused.value.status_code == 503
    assert ran == []


@pytest.mark.asyncio
async def test_a_failed_change_is_recorded_failed_and_raised(admin_changes) -> None:
    async def change() -> None:
        raise ValueError("refused")

    with pytest.raises(ValueError):
        await audit.audited_change("settings.", "code", "set_default_repo", "ws-1", change)
    assert [(r.phase, r.error) for r in admin_changes.records] == [
        ("requested", ""),
        ("failed", "ValueError"),
    ]


@pytest.mark.asyncio
async def test_the_administrator_is_the_calls_when_no_user_is_given(admin_changes) -> None:
    from naas_abi_core.engine.call_context import CallContext, use_call_context, user

    async def change() -> None:
        return None

    with use_call_context(CallContext(principal=user("bob"))):
        await audit.audited_change("settings.", "abi_servers", "delete_abi_server", "a1", change)
    assert {r.action.actor_id for r in admin_changes.records} == {"bob"}


@pytest.mark.asyncio
async def test_the_change_types_are_recorded_in_the_event_log(tmp_path, monkeypatch) -> None:
    """Through the real event log: a settings change is an abi:settings/
    ConfigurationChange, a domain change an abi:organization/DomainChange."""
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
        audit_types,
    )

    events = EventService(adapter=EventSQLiteAdapter(str(tmp_path / "events.sqlite")))
    monkeypatch.setattr(
        audit, "audit_log", lambda prefix: EventAdminAuditLog(lambda: events, prefix=prefix)
    )

    async def change() -> None:
        return None

    await audit.audited_change("settings.", "secrets", "delete_secret", "s1", change)
    await audit.audited_change("organization.", "organizations", "remove_domain", "d1", change)
    found = await EventAdminAuditLog(lambda: events, prefix=IAM_PREFIX).history(types=audit_types())
    assert sorted({(e.type.rsplit("/", 2)[-2], e.operation) for e in found}) == [
        ("organization", "remove_domain"),
        ("settings", "delete_secret"),
    ]


# A statement that writes the former table, in SQL text or through a helper of it.
_WRITES_AUDIT_LOGS = re.compile(
    r"(INSERT\s+INTO|UPDATE|DELETE\s+FROM|TRUNCATE(\s+TABLE)?)\s+audit_logs\b"
    r"|\b(log_audit_event|log_login|log_logout|log_token_revocation)\s*\(",
    re.IGNORECASE,
)


def test_nothing_writes_audit_logs_any_more() -> None:
    """#1941: the sign-ins, sign-outs and token revocations were its last writers.
    The table is read once, by the copies into the event log, and dropped later."""
    app = Path(audit.__file__).resolve().parents[1]
    writers = sorted(
        f"{path.relative_to(app)}:{number}"
        for path in app.rglob("*.py")
        if not path.name.endswith("_test.py") and path.name != "conftest.py"
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if _WRITES_AUDIT_LOGS.search(line)
    )
    assert writers == []
    for gone in ("log_audit_event", "log_login", "log_logout", "log_token_revocation"):
        assert not hasattr(audit, gone), gone
