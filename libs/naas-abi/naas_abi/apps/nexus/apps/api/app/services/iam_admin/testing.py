"""Fakes for the IAM admin tests: an audit log that remembers (and can break)."""

from __future__ import annotations

from collections.abc import Sequence

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
    IAM_PREFIX,
    OTHER_CHANGE,
    SYSADMIN_PREFIX,
    UnknownAdminOperation,
    event_class,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import (
    AdminAction,
    AuditEntry,
    AuditRecord,
    AuditUnavailable,
)


def type_of(action: AdminAction) -> str:
    """The event type that records a change: an IAM change, else a System app's, else
    an other change (``OTHER_CHANGE``)."""
    for prefix in (IAM_PREFIX, SYSADMIN_PREFIX):
        try:
            return str(event_class(prefix, action.service, action.operation)._class_uri)
        except UnknownAdminOperation:
            continue
    return OTHER_CHANGE


class MemoryAudit:
    """``AdminAuditLog`` in memory, the records oldest first in ``records``."""

    def __init__(self) -> None:
        self.records: list[AuditRecord] = []
        self.broken = False
        self.broken_after: int | None = None

    async def record(self, record: AuditRecord) -> None:
        if self.broken or (
            self.broken_after is not None and len(self.records) >= self.broken_after
        ):
            raise AuditUnavailable("OperationalError")
        self.records.append(record)

    async def history(
        self,
        *,
        service: str | None = None,
        resource_id: str | None = None,
        limit: int = 50,
        types: Sequence[str] | None = None,
    ) -> list[AuditEntry]:
        entries = [
            AuditEntry(
                at="2026-10-20T10:00:00+00:00",
                actor_id=r.action.actor_id,
                actor=r.action.actor_id,
                service=r.action.service,
                operation=r.action.operation,
                resource_id=r.action.resource_id,
                phase=r.phase,
                error=r.error,
                detail=r.action.detail,
                type=type_of(r.action),
            )
            for r in reversed(self.records)
            if (service is None or r.action.service == service)
            and (resource_id is None or r.action.resource_id == resource_id)
            and (types is None or type_of(r.action) in types)
        ]
        return entries[:limit]

    def phases(self, operation: str) -> list[str]:
        return [r.phase for r in self.records if r.action.operation == operation]
