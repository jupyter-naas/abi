"""Logins and their orders as document values, with ``_schema`` (shared by the
store adapters). The token is only in ``sealed``: nonce and ciphertext."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.agent_session.AgentSessionPorts import SCHEMA
from naas_abi_core.services.agent_session.LoginPorts import (
    Login,
    LoginOrder,
    LoginState,
    Sealed,
    UsageReading,
    UsageWindow,
)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def reading_to_data(reading: UsageReading | None) -> dict[str, Any] | None:
    if reading is None:
        return None
    return {
        "read_at": _utc(reading.read_at),
        "extra_usage": reading.extra_usage,
        "windows": [
            {
                "name": w.name,
                "utilization": float(w.utilization),
                "resets_at": _utc(w.resets_at),
            }
            for w in reading.windows
        ],
    }


def reading_from_data(data: dict[str, Any] | None) -> UsageReading | None:
    if not data:
        return None
    return UsageReading(
        read_at=_utc(data["read_at"]),  # type: ignore[arg-type]
        extra_usage=data.get("extra_usage"),
        windows=tuple(
            UsageWindow(
                name=w["name"],
                utilization=float(w["utilization"]),
                resets_at=_utc(w.get("resets_at")),
            )
            for w in data.get("windows") or ()
        ),
    )


def login_to_data(login: Login) -> dict[str, Any]:
    sealed = login.sealed
    return {
        "_schema": SCHEMA,
        "id": login.id,
        "owner": login.owner,
        "kind": login.kind,
        "name": login.name,
        "name_key": login.name.casefold(),
        "sealed": None
        if sealed is None
        else {"nonce": sealed.nonce, "ciphertext": sealed.ciphertext},
        "key_id": login.key_id,
        "created_at": _utc(login.created_at),
        "updated_at": _utc(login.updated_at),
        "token_set_at": _utc(login.token_set_at),
        "acknowledged_at": _utc(login.acknowledged_at),
        "acknowledgement_version": login.acknowledgement_version,
        "state": login.state.value,
        "out_until": _utc(login.out_until),
        "reading": reading_to_data(login.reading),
        "usage_available": login.usage_available,
        "usage_checked_at": _utc(login.usage_checked_at),
    }


def login_from_data(data: dict[str, Any], version: int) -> Login:
    sealed = data.get("sealed")
    return Login(
        id=data["id"],
        owner=data["owner"],
        kind=data["kind"],
        name=data["name"],
        sealed=None
        if not sealed
        else Sealed(nonce=sealed["nonce"], ciphertext=sealed["ciphertext"]),
        key_id=data.get("key_id") or "",
        created_at=_utc(data["created_at"]),  # type: ignore[arg-type]
        updated_at=_utc(data["updated_at"]),  # type: ignore[arg-type]
        token_set_at=_utc(data["token_set_at"]),  # type: ignore[arg-type]
        acknowledged_at=_utc(data["acknowledged_at"]),  # type: ignore[arg-type]
        acknowledgement_version=int(data.get("acknowledgement_version") or 0),
        state=LoginState(data["state"]),
        out_until=_utc(data.get("out_until")),
        reading=reading_from_data(data.get("reading")),
        usage_available=bool(data.get("usage_available", True)),
        usage_checked_at=_utc(data.get("usage_checked_at")),
        version=version,
    )


def order_id(owner: str, kind: str) -> str:
    return f"{owner}#{kind}"


def order_to_data(order: LoginOrder) -> dict[str, Any]:
    return {
        "_schema": SCHEMA,
        "owner": order.owner,
        "kind": order.kind,
        "entries": list(order.entries),
    }


def order_from_data(data: dict[str, Any], version: int) -> LoginOrder:
    return LoginOrder(
        owner=data["owner"],
        kind=data["kind"],
        entries=tuple(str(e) for e in data.get("entries") or ()),
        version=version,
    )
