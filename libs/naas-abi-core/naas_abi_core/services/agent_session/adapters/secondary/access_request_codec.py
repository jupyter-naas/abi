"""Access requests as document values with ``_schema`` (shared by the store
adapters). The chunk's review token is never in one."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    AccessRequest,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    Placement,
)

ACCESS_REQUEST_SCHEMA = 1


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def request_to_data(request: AccessRequest) -> dict[str, Any]:
    return {
        "_schema": ACCESS_REQUEST_SCHEMA,
        "id": request.id,
        "chunk_id": request.chunk_id,
        "sandbox_id": request.sandbox_id,
        "session_id": request.session_id,
        "owner": request.owner,
        "container": request.container,
        "organization": request.placement.organization,
        "workspace": request.placement.workspace,
        "project": request.placement.project,
        "host": request.host,
        "port": request.port,
        "binary": request.binary,
        "protocol": request.protocol,
        "access": request.access,
        "rule": dict(request.rule),
        "state": request.state,
        "reason": request.reason,
        "decided_by": request.decided_by,
        "scope": request.scope,
        "announced": request.announced,
        "created_at": _utc(request.created_at),
        "updated_at": _utc(request.updated_at),
        "decided_at": _utc(request.decided_at),
    }


def request_from_data(data: dict[str, Any], version: int) -> AccessRequest:
    # ``_schema`` 1 is the only shape so far: upcast older shapes here.
    return AccessRequest(
        id=str(data["id"]),
        chunk_id=str(data["chunk_id"]),
        sandbox_id=str(data["sandbox_id"]),
        session_id=str(data["session_id"]),
        owner=str(data.get("owner") or ""),
        container=str(data.get("container") or ""),
        placement=Placement(
            organization=str(data.get("organization") or ""),
            workspace=str(data.get("workspace") or ""),
            project=str(data.get("project") or ""),
        ),
        host=str(data["host"]),
        port=int(data.get("port") or 443),
        binary=str(data.get("binary") or ""),
        protocol=str(data.get("protocol") or "rest"),
        access=str(data.get("access") or "read-write"),
        rule=dict(data.get("rule") or {}),
        state=str(data.get("state") or "pending"),
        reason=str(data.get("reason") or ""),
        decided_by=str(data.get("decided_by") or ""),
        scope=str(data.get("scope") or ""),
        announced=bool(data.get("announced")),
        created_at=_utc(data.get("created_at")),
        updated_at=_utc(data.get("updated_at")),
        decided_at=_utc(data.get("decided_at")),
        version=version,
    )
