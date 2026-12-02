"""Machines and enrol codes as document values, with ``_schema`` (shared by
the store adapters)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.agent_session.AgentSessionPorts import SCHEMA
from naas_abi_core.services.agent_session.MachinePorts import (
    Machine,
    MachineState,
    StoredEnrolCode,
)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def machine_to_data(machine: Machine) -> dict[str, Any]:
    return {
        "_schema": SCHEMA,
        "id": machine.id,
        "owner": machine.owner,
        "name": machine.name,
        "account_id": machine.account_id,
        "account_name": machine.account_name,
        "subject_token": machine.subject_token,
        "os": machine.os,
        "arch": machine.arch,
        "node_version": machine.node_version,
        "direct_allowed": machine.direct_allowed,
        "state": machine.state.value,
        "created_at": _utc(machine.created_at),
        "last_seen_at": _utc(machine.last_seen_at),
        "removed_at": _utc(machine.removed_at),
    }


def machine_from_data(data: dict[str, Any], version: int) -> Machine:
    return Machine(
        id=data["id"],
        owner=data["owner"],
        name=data["name"],
        account_id=data["account_id"],
        account_name=data["account_name"],
        subject_token=data["subject_token"],
        os=data.get("os") or "",
        arch=data.get("arch") or "",
        node_version=data.get("node_version") or "",
        direct_allowed=bool(data.get("direct_allowed")),
        state=MachineState(data["state"]),
        created_at=_utc(data["created_at"]),  # type: ignore[arg-type]
        last_seen_at=_utc(data.get("last_seen_at")),
        removed_at=_utc(data.get("removed_at")),
        version=version,
    )


def code_to_data(code: StoredEnrolCode) -> dict[str, Any]:
    # The digest is the document id: the code itself is never stored.
    return {
        "_schema": SCHEMA,
        "owner": code.owner,
        "created_at": _utc(code.created_at),
        "expires_at": _utc(code.expires_at),
        "used_at": _utc(code.used_at),
    }


def code_from_data(digest: str, data: dict[str, Any], version: int) -> StoredEnrolCode:
    return StoredEnrolCode(
        digest=digest,
        owner=data["owner"],
        created_at=_utc(data["created_at"]),  # type: ignore[arg-type]
        expires_at=_utc(data["expires_at"]),  # type: ignore[arg-type]
        used_at=_utc(data.get("used_at")),
        version=version,
    )
