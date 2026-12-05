"""The session key of an agent's ABI tools (MCP).

A running agent calls ABI's tools (``list_agents``, ``ask_agent``, ``ask``)
on ABI's MCP route with a **session key**: a personal key of the session's
owner (audience ``abi:delegated:agent-session``), bound to the session by its
``resource`` and narrowed by its ``abi_scope`` to the session's workspace and
to what the profile's tools need. The runner mints a key at each start of the
agent, renews it at half its life, and revokes it when the agent stops. The
session records the key's id and the reference its ``resource`` binds, never
its value; the MCP route takes only the session's current key.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from naas_abi_core.services.agent_session.AgentSessionPorts import McpKeyRef, Session
from naas_abi_core.services.iam.names import PLATFORM, below, resource_name

# The tools a profile may give its agent (``ProfilePorts.TOOLS``).
LIST_AGENTS, ASK_AGENT, ASK = "list_agents", "ask_agent", "ask"
# The name of ABI's MCP server in ``session/new`` and ``session/load``.
MCP_SERVER_NAME = "abi"
# A key's ``resource``: ``agent_session/<session id>/<reference>``. The
# reference is new at each mint, so a replaced key names another one.
RESOURCE_PREFIX = "agent_session/"
_PART = r"[A-Za-z0-9_-]{1,128}"
_RESOURCE = re.compile(rf"agent_session/({_PART})/({_PART})")
# What the MCP route does on the bound session (``iam_catalog``).
SESSION_ACTIONS = (
    "agent_session:GetSession",
    "agent_session:ReadEvents",
    "agent_session:AskUser",
)


def mcp_resource(session_id: str, ref: str) -> str:
    """What a session key is bound to."""
    resource = f"{RESOURCE_PREFIX}{session_id}/{ref}"
    if _RESOURCE.fullmatch(resource) is None:
        raise ValueError("A session id and a key reference are plain ids")
    return resource


def parse_mcp_resource(resource: str | None) -> tuple[str, str] | None:
    """``(session id, reference)`` of a key's ``resource``, or None."""
    if not resource:
        return None
    match = _RESOURCE.fullmatch(resource)
    return (match.group(1), match.group(2)) if match else None


def session_resource_name(session: Session) -> str:
    """The IAM name of the session (placed in the container of its start)."""
    return resource_name(
        "agent_session",
        "session",
        [session.owner, session.id],
        kind="path",
        container=session.container or PLATFORM,
    )


def mcp_scope(session: Session, tools: Sequence[str]) -> tuple[dict[str, Any], ...]:
    """The ``abi_scope`` of a session key: the session itself (read it, follow
    its events, ask its user); and with ``list_agents`` or ``ask_agent``, what
    an agent of the session's workspace may do there, and the platform's models
    and agents. The user's own policy still decides: a scope only narrows."""
    statements: list[dict[str, Any]] = [
        {
            "effect": "Allow",
            "actions": list(SESSION_ACTIONS),
            "resources": [session_resource_name(session)],
        }
    ]
    if LIST_AGENTS in tools or ASK_AGENT in tools:
        resources = [f"{PLATFORM}model_registry:*", f"{PLATFORM}discovery:*"]
        container = session.container
        if container and container != PLATFORM:
            resources[:0] = [container, below(container)]
        statements.append({"effect": "Allow", "actions": ["*"], "resources": resources})
    return tuple(statements)


@dataclass(frozen=True)
class McpKey:
    """A minted session key. ``value`` is given once, to ``CredentialDelivery``:
    never in a ``repr``, a log, an event or a stored document."""

    key_id: str
    ref: str
    expires_at: datetime
    value: str = field(repr=False)

    @property
    def record(self) -> McpKeyRef:
        return McpKeyRef(key_id=self.key_id, ref=self.ref, expires_at=self.expires_at)


class McpSessionKey(ABC):
    """Mint and revoke the session keys of agents (the session's owner's)."""

    @abstractmethod
    def mint(
        self,
        session: Session,
        *,
        ref: str,
        tools: Sequence[str],
        expires_at: datetime,
    ) -> McpKey:
        """A new key of ``session.owner``, bound to ``mcp_resource(session.id,
        ref)`` and narrowed by ``mcp_scope(session, tools)``."""

    @abstractmethod
    def revoke(self, session: Session, key_id: str) -> None:
        """The key stops working. Can be done again; a key that is gone is no
        error."""


__all__ = [
    "ASK",
    "ASK_AGENT",
    "LIST_AGENTS",
    "MCP_SERVER_NAME",
    "McpKey",
    "McpSessionKey",
    "mcp_resource",
    "mcp_scope",
    "parse_mcp_resource",
    "session_resource_name",
]
