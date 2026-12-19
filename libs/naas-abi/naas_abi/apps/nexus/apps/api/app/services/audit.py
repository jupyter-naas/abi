"""
Audit Logging Service
Tracks sensitive operations for security and compliance.

The administration changes are in the event log (``sysadmin/adapters/secondary/
event_audit_log.py``, #1866), the joins and leaves of groups included
(``audit_group_change``), and Nexus's own: an organization's domains and the
settings' configuration (``audited_change``, #1868). Sign-ins and sign-outs are
there too (``identity:SignIn``, ``identity:SignOut``: ``oidc/sign_in_log.py``), and
token revocations (IAM's ``iam:TokenRevocation``), since #1941: nothing writes the
former ``audit_logs`` table any more; its history is copied once
(``audit_logs_migration``, ``auth_logs_migration``) and it is dropped in a later
release.
"""

from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from fastapi import HTTPException
from naas_abi_core.engine.call_context import current_call_context

T = TypeVar("T")


async def audit_group_change(change: Any, audit: Any | None = None) -> None:
    """A join or a leave of a group made for someone (``iam.memberships.GroupChange``,
    #1589), in the event log as an ``abi:iam/GroupMembershipChange`` (#1866) under who
    asked (None: the system). Recorded once made: a failure is the sink's, never the
    change's (``MEMBERSHIPS`` logs it)."""
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
        IAM_PREFIX,
        default_audit_log,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import (
        AdminAction,
        AuditRecord,
    )

    detail = f"member {change.member_id}" + (f" at {change.container}" if change.container else "")
    action = AdminAction(
        change.by or "",
        "iam",
        "add_group_member" if change.action.endswith("AddGroupMember") else "remove_group_member",
        change.group_id,
        detail=detail,
    )
    await (audit or default_audit_log(IAM_PREFIX)).record(AuditRecord(action, "succeeded"))


def audit_log(prefix: str) -> Any:
    """The ``AdminAuditLog`` of the ``prefix`` history, in the engine's event log."""
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
        default_audit_log,
    )

    return default_audit_log(prefix)


def _actor_id(user: Any) -> str:
    found = getattr(user, "id", None) if user is not None else None
    if found:
        return str(found)
    named = current_call_context().user
    return named.id if named is not None else ""


async def audited_change(
    prefix: str,
    service: str,
    operation: str,
    resource_id: str,
    call: Callable[[], Awaitable[T]],
    *,
    user: Any = None,
    detail: str = "",
) -> T:
    """One of Nexus's own administration changes (#1868): an organization's domains
    (``organization.``, ``abi:organization/DomainChange``) or the configuration of the
    settings (``settings.``, ``abi:settings/ConfigurationChange``), recorded in the
    event log like the IAM and System changes (``run_audited``): ``requested``
    before ``call`` runs, then ``succeeded`` or ``failed``. When the request cannot be
    recorded nothing runs (503). ``detail`` says what changed in words, never a
    secret's value; the administrator is ``user``, else the call's."""
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import (
        AdminAction,
        AuditUnavailable,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources_service import (
        run_audited,
    )

    action = AdminAction(_actor_id(user), service, operation, resource_id, detail=detail)
    try:
        return await run_audited(audit_log(prefix), action, call)
    except AuditUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="The audit log is unavailable: nothing was changed"
        ) from exc
