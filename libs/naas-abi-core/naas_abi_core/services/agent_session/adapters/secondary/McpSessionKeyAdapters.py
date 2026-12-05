"""``McpSessionKey`` adapters: the engine's IAM (personal keys of the
session's owner, audience ``abi:delegated:agent-session``) and in memory
(tests)."""

from __future__ import annotations

import secrets
import threading
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.nats_auth import AGENT_SESSION_AUDIENCE
from naas_abi_core.services.agent_session.AgentSessionPorts import Session
from naas_abi_core.services.agent_session.McpKeyPorts import (
    McpKey,
    McpSessionKey,
    mcp_resource,
    mcp_scope,
)
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError

ENGINE = "engine"


def key_description(session: Session) -> str:
    """What the owner sees in their keys: the session, never a secret."""
    return f"agent session {session.id}"[:200]


class McpSessionKeyIAMAdapter(McpSessionKey):
    """Keys of the session's owner, made and revoked by the engine (as
    ``engine``, which holds ``iam:*``). IAM caps the active keys of this kind
    of one user, refuses a key with no expiry or one that lasts more than a
    day, and ``revoke_tokens`` of the user ends them."""

    def __init__(self, iam: Any = None) -> None:
        self._iam = iam

    def wire_services(self, services: Any) -> None:
        if self._iam is None and services.iam_available():
            self._iam = services.iam

    def _service(self) -> Any:
        if self._iam is None:
            raise RuntimeError("A session key needs the engine's IAM service")
        return self._iam

    def mint(
        self,
        session: Session,
        *,
        ref: str,
        tools: Sequence[str],
        expires_at: datetime,
    ) -> McpKey:
        iam = self._service()
        with as_service_account(ENGINE):
            created = iam.create_key(
                session.owner,
                description=key_description(session),
                audience=AGENT_SESSION_AUDIENCE,
                resource=mcp_resource(session.id, ref),
                scope=mcp_scope(session, tools),
                expires_at=expires_at,
            )
        record = created.record
        return McpKey(
            key_id=record.key_id,
            ref=ref,
            expires_at=record.expires_at or expires_at,
            value=created.value,
        )

    def revoke(self, session: Session, key_id: str) -> None:
        iam = self._service()
        with as_service_account(ENGINE):
            try:
                iam.revoke_key(session.owner, key_id)
            except IAMNotFoundError:
                return  # gone already


class McpSessionKeyInMemoryAdapter(McpSessionKey):
    """Tests: keys in memory. ``active`` maps each usable key's value to its
    session and reference; ``minted`` and ``revoked`` list the key ids."""

    def __init__(self) -> None:
        self.active: dict[str, tuple[str, str]] = {}
        self.minted: list[str] = []
        self.revoked: list[str] = []
        self.tools: dict[str, tuple[str, ...]] = {}
        self._values: dict[str, str] = {}
        self._lock = threading.Lock()

    def mint(
        self,
        session: Session,
        *,
        ref: str,
        tools: Sequence[str],
        expires_at: datetime,
    ) -> McpKey:
        key_id = f"key_{secrets.token_hex(8)}"
        value = f"test-session-key-{secrets.token_hex(8)}"
        with self._lock:
            self.active[value] = (session.id, ref)
            self._values[key_id] = value
            self.minted.append(key_id)
            self.tools[key_id] = tuple(tools)
        return McpKey(key_id=key_id, ref=ref, expires_at=expires_at, value=value)

    def revoke(self, session: Session, key_id: str) -> None:
        with self._lock:
            value = self._values.pop(key_id, None)
            if value is not None:
                self.active.pop(value, None)
            self.revoked.append(key_id)

    def is_active(self, key_id: str) -> bool:
        with self._lock:
            return key_id in self._values


__all__ = ["McpSessionKeyIAMAdapter", "McpSessionKeyInMemoryAdapter"]
