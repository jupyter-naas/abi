"""
Audit Logging Service
Tracks sensitive operations for security and compliance.

Sign-ins, sign-outs and token revocations are rows of the ``audit_logs`` table. The
administration changes are in the event log (``sysadmin/adapters/secondary/
event_audit_log.py``, #1866), the joins and leaves of groups included
(``audit_group_change``), and Nexus's own: an organization's domains and the
settings' configuration (``audited_change``, #1868).
"""

import json
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any, TypeVar
from uuid import uuid4

from fastapi import HTTPException, Request
from naas_abi.apps.nexus.apps.api.app.core import database
from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi_core.engine.call_context import current_call_context
from sqlalchemy import text

T = TypeVar("T")


async def log_audit_event(
    action: str,
    user_id: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    details: dict | None = None,
    request: Request | None = None,
    success: bool = True,
) -> None:
    """
    Log an audit event.

    Args:
        action: Action type ('login', 'logout', 'token_revocation', etc.)
        user_id: User performing the action
        resource_type: Type of resource affected ('user', 'workspace', 'conversation', etc.)
        resource_id: ID of the resource
        details: Additional context as dict (will be JSON-encoded)
        request: FastAPI Request object (for IP/user-agent extraction)
        success: Whether the action succeeded
    """
    log_id = f"audit-{uuid4().hex[:12]}"
    now = datetime.now(UTC).replace(tzinfo=None)

    ip_address = None
    user_agent = None
    if request:
        ip_address = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent")

    details_json = json.dumps(details) if details else None

    try:
        # Read when called: the engine of the database in use, not the one at import.
        async with database.async_engine.begin() as conn:
            await conn.execute(
                text("""
                    INSERT INTO audit_logs
                    (id, user_id, action, resource_type, resource_id, details, ip_address, user_agent, success, created_at)
                    VALUES
                    (:id, :user_id, :action, :resource_type, :resource_id, :details, :ip_address, :user_agent, :success, :created_at)
                """),
                {
                    "id": log_id,
                    "user_id": user_id,
                    "action": action,
                    "resource_type": resource_type,
                    "resource_id": resource_id,
                    "details": details_json,
                    "ip_address": ip_address,
                    "user_agent": user_agent,
                    "success": success,
                    "created_at": now,
                },
            )
    except Exception as e:
        # Don't fail the request if audit logging fails
        print(f"Audit log failed: {e}")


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


async def log_login(
    user_id: str | None, success: bool, request: Request | None = None, details: dict | None = None
) -> None:
    """Log a login attempt."""
    await log_audit_event(
        "login", user_id=user_id, success=success, request=request, details=details
    )


async def log_logout(user_id: str, request: Request | None = None) -> None:
    """Log a logout."""
    await log_audit_event("logout", user_id=user_id, request=request)


async def log_token_revocation(user_id: str, reason: str, request: Request | None = None) -> None:
    """Log a token revocation."""
    await log_audit_event(
        "token_revocation", user_id=user_id, request=request, details={"reason": reason}
    )
