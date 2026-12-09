"""The one-time copy of Nexus's ``audit_logs`` history into the event log (#1866).

Until #1866 the administration changes were rows of the ``audit_logs`` table:
``iam.<operation>`` (the IAM admin, the accounts, the views as someone, the access
pages), ``sysadmin.<operation>`` (the System app) and ``group_member_added`` /
``group_member_removed`` (the joins and leaves made for someone, ``memberships``).
They are now written to the event log only (``event_audit_log``); this copies the rows
written before, once, as the same event types:

- each row is one event of its kind (``event_class``), its time, its administrator
  (``user_id``), its phase (``details.phase``; a row without one: ``succeeded`` or
  ``failed`` from ``success``), its error, its detail and how they called (``via``);
- its id is the row's (``abi:audit_logs/<row id>``) and the row id is kept
  (``audit_log_id``): a copy interrupted half way is finished at the next start without
  copying a row twice;
- an operation no type names any more (an earlier release's) is filed under the IAM
  change type its name says (``_older``), else ``abi:iam/PolicyChange``, and counted
  in the report;
- once every row is copied, ``audit_events_v1`` is recorded in ``iam_migrations`` with
  its report, and the copy never runs again.

The table is left as it is, read only: nothing writes it any more (the sign-in records
of ``services/audit.py`` aside), and it is dropped in a later release.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
    APPENDER,
    IAM_PREFIX,
    SYSADMIN_PREFIX,
    ChangeClass,
    UnknownAdminOperation,
    change_event,
    event_class,
    types_of,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import (
    AdminAction,
    AuditRecord,
)
from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.ontologies.modules.IAMChangeEventOntology import (
    GroupChange,
    GroupMembershipChange,
    ManifestApproval,
    PolicyAttachmentChange,
    PolicyChange,
    PrincipalChange,
    ServiceAccountChange,
    ViewAsSession,
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

MIGRATION_NAME = "audit_events_v1"
EVENT_NAMESPACE = "http://ontology.naas.ai/abi/audit_logs/"
BATCH = 500
# The joins and leaves ``services/audit.audit_group_change`` wrote.
MEMBERSHIP_ACTIONS = {
    "group_member_added": "add_group_member",
    "group_member_removed": "remove_group_member",
}
ROWS = text(
    """
    SELECT id, user_id, action, resource_type, resource_id, details, success, created_at
    FROM audit_logs
    WHERE action LIKE 'iam.%' OR action LIKE 'sysadmin.%'
       OR action IN ('group_member_added', 'group_member_removed')
    ORDER BY created_at, id
    """
)
MARKER_TABLE = text(
    "CREATE TABLE IF NOT EXISTS iam_migrations ("
    "name VARCHAR(128) PRIMARY KEY, "
    "applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, "
    "report TEXT)"
)
RECORDED = text("SELECT 1 FROM iam_migrations WHERE name = :n")
RECORD = text("INSERT INTO iam_migrations (name, applied_at, report) VALUES (:n, :at, :r)")
# An earlier release's IAM operation, by the words of its name.
_OLDER: tuple[tuple[tuple[str, ...], ChangeClass], ...] = (
    (("attach", "detach", "grant"), PolicyAttachmentChange),
    (("member", "idp"), GroupMembershipChange),
    (("group", "capability"), GroupChange),
    (("key", "service_account"), ServiceAccountChange),
    (("principal",), PrincipalChange),
    (("manifest",), ManifestApproval),
    (("view_as",), ViewAsSession),
)


@dataclass
class Report:
    copied: int = 0
    already: int = 0
    # Operations no type names any more, by the type they were filed under.
    older: Counter[str] = field(default_factory=Counter)

    def to_json(self) -> str:
        return json.dumps(
            {"copied": self.copied, "already": self.already, "older": dict(self.older)}
        )


def _older(operation: str) -> ChangeClass:
    for words, kind in _OLDER:
        if any(word in operation for word in words):
            return kind
    return PolicyChange


def _at(value: Any) -> datetime:
    """Rows are written as naive UTC; SQLite hands them back as strings."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        raise ValueError(f"not a time: {value!r}")
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def legacy_event(row: Any, report: Report | None = None) -> Any:
    """The event of one ``audit_logs`` row."""
    row_id, user_id, action, service, resource_id, details, success, created_at = row
    info = json.loads(details) if details else {}
    if action in MEMBERSHIP_ACTIONS:
        prefix, operation, service = IAM_PREFIX, MEMBERSHIP_ACTIONS[action], "iam"
        member, container = info.get("member_id"), info.get("container")
        detail = " ".join(
            part
            for part in (
                f"member {member}" if member else "",
                f"at {container}" if container else "",
            )
            if part
        )
    else:
        prefix = IAM_PREFIX if action.startswith(IAM_PREFIX) else SYSADMIN_PREFIX
        operation = action.removeprefix(prefix)
        service = service or ("iam" if prefix == IAM_PREFIX else "")
        detail = info.get("detail", "")
    phase = info.get("phase") or ("succeeded" if success else "failed")
    record = AuditRecord(
        AdminAction(
            user_id or "",
            service,
            operation,
            resource_id or "",
            detail=detail,
            via="api_key" if info.get("via") == "api_key" else "user",
        ),
        phase,
        error=info.get("error", ""),
    )
    try:
        kind = event_class(prefix, service, operation)
    except UnknownAdminOperation:
        kind = _older(operation)
        if report is not None:
            report.older[f"{operation} -> {kind._name}"] += 1
    event = change_event(
        record,
        prefix,
        kind=kind,
        at=_at(created_at),
        uri=f"{EVENT_NAMESPACE}{row_id}",
        audit_log_id=str(row_id),
    )
    if not user_id:
        # No user (a record of the deployment's ABI_API_KEY, or the system's): not
        # the copy's own account, which the event log would stamp.
        event.actor_id = event.actor_user_id = ""
    return event


def _copied_ids(events: Any) -> set[str]:
    """The ids of the rows already copied (a copy interrupted half way)."""
    types = [*types_of(IAM_PREFIX), *types_of(SYSADMIN_PREFIX)]
    rows = events.query_stored(filter={"$type": types, "audit_log_id": {"exists": True}})
    return {row.id for row in rows}


def _copy(events: Any, built: list[Any], report: Report) -> None:
    with as_service_account(APPENDER):
        known = _copied_ids(events)
        fresh = [event for event in built if str(event._uri) not in known]
        report.already = len(built) - len(fresh)
        for start in range(0, len(fresh), BATCH):
            chunk = fresh[start : start + BATCH]
            events.publish_many(chunk)
            report.copied += len(chunk)


async def migrate(engine: Callable[[], Any], events: Any | None) -> Report | None:
    """Copy the ``audit_logs`` history into ``events``, once (``audit_events_v1``).
    None when there is nothing to do now: recorded already, or no event log (the next
    start tries again)."""
    async with engine().begin() as conn:
        await conn.execute(MARKER_TABLE)
        if (await conn.execute(RECORDED, {"n": MIGRATION_NAME})).first() is not None:
            return None
    if events is None:
        logger.info(f"{MIGRATION_NAME}: no event log, the audit history is copied at a later start")
        return None
    async with engine().connect() as conn:
        rows = (await conn.execute(ROWS)).all()
    report = Report()
    built = [legacy_event(row, report) for row in rows]
    await asyncio.to_thread(_copy, events, built, report)
    try:
        async with engine().begin() as conn:
            await conn.execute(
                RECORD,
                {
                    "n": MIGRATION_NAME,
                    "at": datetime.now(UTC).replace(tzinfo=None),
                    "r": report.to_json(),
                },
            )
    except IntegrityError:
        pass  # another process recorded it first
    return report
