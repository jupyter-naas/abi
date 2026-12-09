from __future__ import annotations

from datetime import datetime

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
