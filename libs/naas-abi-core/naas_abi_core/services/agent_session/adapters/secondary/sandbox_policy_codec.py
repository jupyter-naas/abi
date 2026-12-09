"""Sandbox policy documents as document values with ``_schema`` (shared by
the store adapters)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    AllowedHost,
    HostPattern,
    SandboxPolicyDocument,
)

SANDBOX_POLICY_SCHEMA = 1


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _pattern_to_data(pattern: HostPattern) -> dict[str, Any]:
    return {"host": pattern.host, "port": pattern.port}


def _pattern_from_data(data: dict[str, Any]) -> HostPattern:
    port = data.get("port")
    return HostPattern(host=str(data["host"]), port=None if port is None else int(port))


def document_to_data(document: SandboxPolicyDocument) -> dict[str, Any]:
    return {
        "_schema": SANDBOX_POLICY_SCHEMA,
        "container": document.container,
        "allowed": [
            {
                "host": e.host,
                "port": e.port,
                "binaries": list(e.binaries),
                "protocol": e.protocol,
                "access": e.access,
                "note": e.note,
            }
            for e in document.allowed
        ],
        "blocked": [_pattern_to_data(p) for p in document.blocked],
        "may_allow": [_pattern_to_data(p) for p in document.may_allow],
        "access_requests": document.access_requests,
        "direct_on_machines": document.direct_on_machines,
        "updated_by": document.updated_by,
        "updated_at": _utc(document.updated_at),
    }


def document_from_data(data: dict[str, Any], version: int) -> SandboxPolicyDocument:
    # ``_schema`` 1 is the only shape so far: upcast older shapes here.
    return SandboxPolicyDocument(
        container=str(data["container"]),
        allowed=tuple(
            AllowedHost(
                host=str(e["host"]),
                port=int(e.get("port") or 443),
                binaries=tuple(str(b) for b in e.get("binaries") or ()),
                protocol=str(e.get("protocol") or "rest"),
                access=str(e.get("access") or "read-write"),
                note=str(e.get("note") or ""),
            )
            for e in data.get("allowed") or ()
        ),
        blocked=tuple(_pattern_from_data(p) for p in data.get("blocked") or ()),
        may_allow=tuple(_pattern_from_data(p) for p in data.get("may_allow") or ()),
        access_requests=bool(data.get("access_requests", True)),
        # A document stored before the switch existed: off.
        direct_on_machines=bool(data.get("direct_on_machines", False)),
        version=version,
        updated_by=str(data.get("updated_by") or ""),
        updated_at=_utc(data.get("updated_at")),
    )
