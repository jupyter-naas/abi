"""Access requests: the domain (no adapter import).

A connection that an agent's sandbox denies becomes a pending chunk of the
sandbox's draft policy (``DraftChunk``, read through ``SandboxPolicyWriter``).
ABI keeps one ``AccessRequest`` for each chunk, and shows it in the agent's
session; an approver allows the host for this sandbox (a grant the composer
adds), for its workspace or its project (an ``allowed`` entry there), or
rejects it. ABI refuses at once what the floor refuses.

States: ``pending`` (shown, waiting for an answer), ``approved``,
``rejected``, ``refused`` (the floor: no prompt) and ``closed`` (its sandbox
or its session ended with no answer, or the sandbox does not hold the chunk
any more).
"""

from __future__ import annotations

import builtins
import hashlib
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    DEFAULT_ACCESS,
    DEFAULT_PROTOCOL,
    MAX_PATH,
    AllowedHost,
    DraftChunk,
    Placement,
)

PENDING = "pending"
APPROVED = "approved"
REJECTED = "rejected"
REFUSED = "refused"
CLOSED = "closed"
STATES = (PENDING, APPROVED, REJECTED, REFUSED, CLOSED)
# The states of an answered request: an answer to one is a conflict.
DECIDED = frozenset({APPROVED, REJECTED, REFUSED, CLOSED})

# Where an approval lets the host through.
SCOPE_SANDBOX = "sandbox"  # this sandbox only: a grant of its policy
SCOPE_WORKSPACE = "workspace"  # the workspace's allowed list
SCOPE_PROJECT = "project"  # the project's allowed list
SCOPES = (SCOPE_SANDBOX, SCOPE_WORKSPACE, SCOPE_PROJECT)

# The longest text a record keeps of a reason, and an event or the activity
# log shows of a binary path. The record keeps the whole path when a policy
# takes it (``MAX_PATH``): the rule of an approval matches it.
MAX_REASON = 300


def request_id(sandbox_id: str, chunk_id: str) -> str:
    """The id of the request of one chunk of one sandbox: the same chunk gives
    the same id, so a chunk seen twice makes one record."""
    digest = hashlib.sha256(f"{sandbox_id}\x1f{chunk_id}".encode()).hexdigest()
    return "ar_" + digest[:32]


@dataclass(frozen=True)
class AccessRequest:
    """One connection a sandbox denied, and what became of it.

    ``container`` is the session's (where ``ApproveAccess`` is checked);
    ``placement`` the sandbox's organisation, workspace and project (the
    floor, the scopes, the lists). ``rule`` is the rule the sandbox proposed
    (``DraftChunk.rule``). ``reason``: why the floor refused it, or why it
    closed. ``decided_by``: the principal who answered (the service account
    for a refusal). ``scope``: an approval's. ``announced``: its
    ``access_request`` event is written. ``version``: the store's
    compare-and-set version (0: not stored)."""

    id: str
    chunk_id: str
    sandbox_id: str
    session_id: str
    owner: str
    container: str
    placement: Placement
    host: str
    port: int
    binary: str = ""
    protocol: str = DEFAULT_PROTOCOL
    access: str = DEFAULT_ACCESS
    rule: dict[str, Any] = field(default_factory=dict)
    state: str = PENDING
    reason: str = ""
    decided_by: str = ""
    scope: str = ""
    announced: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None
    decided_at: datetime | None = None
    version: int = 0

    def but(self, **changes: Any) -> AccessRequest:
        return replace(self, **changes)

    @property
    def open(self) -> bool:
        return self.state == PENDING

    def entry(self, note: str = "") -> AllowedHost:
        """What an approval lets through: the host and port, for the binary
        that asked (or the rule's binaries), with the rule's protocol and
        access."""
        binaries = (
            (self.binary,) if self.binary else tuple(self.rule.get("binaries") or ())
        )
        return AllowedHost(
            host=self.host,
            port=self.port,
            binaries=tuple(binaries),
            protocol=self.protocol,
            access=self.access,
            note=note,
        )

    @classmethod
    def of_chunk(
        cls,
        chunk: DraftChunk,
        *,
        sandbox_id: str,
        session_id: str,
        owner: str,
        container: str,
        placement: Placement,
        at: datetime,
    ) -> AccessRequest:
        """The pending request of a chunk: its host in lower case (a host name
        has no case), the rest as the sandbox proposed it. A binary path
        longer than a policy takes is kept to ``MAX_PATH`` + 1 characters:
        still too long, so the floor refuses it (never a rule for another
        process, nor for any)."""
        return cls(
            id=request_id(sandbox_id, chunk.id),
            chunk_id=chunk.id,
            sandbox_id=sandbox_id,
            session_id=session_id,
            owner=owner,
            container=container,
            placement=placement,
            rule=chunk.rule(),
            created_at=at,
            updated_at=at,
            **cls._shown(chunk),
        )

    @staticmethod
    def _shown(chunk: DraftChunk) -> dict[str, Any]:
        """What a request shows of its chunk's connection."""
        return {
            "host": chunk.host.strip().lower(),
            "port": chunk.port,
            "binary": chunk.binary[: MAX_PATH + 1],
            "protocol": chunk.protocol,
            "access": "full" if chunk.protocol == "tcp" else chunk.access,
        }

    def asks_for(self, chunk: DraftChunk) -> bool:
        """Whether ``chunk``, read again, still asks for the connection of
        this request: the same host, port, process, protocol and access. The
        sandbox can change the rule of a chunk that waits."""
        shown = self._shown(chunk)
        return all(getattr(self, name) == value for name, value in shown.items()) and (
            list(self.rule.get("binaries") or ()) == list(chunk.binaries)
        )

    def event_data(self) -> dict[str, Any]:
        """The data of its ``access_request`` event."""
        return {
            "request_id": self.id,
            "host": self.host,
            "port": self.port,
            "binary": self.binary[:MAX_REASON],
            "rule": dict(self.rule),
            "container": self.container,
            "sandbox": self.sandbox_id,
        }


@dataclass(frozen=True)
class AccessRequestPage:
    items: list[AccessRequest]
    cursor: str | None = None


class AccessRequestStore(ABC):
    """The requests, one for each sandbox and chunk (``request_id``).

    * ``create`` is create-only: a request whose id is stored is a
      ``StoreConflict`` (a chunk seen twice makes one record).
    * ``put`` replaces one at ``request.version`` (compare-and-set) and
      returns it at its new version; a lost compare-and-set is a
      ``StoreConflict``.
    * Lists are newest first (``created_at``), paged by an opaque cursor.
    """

    @abstractmethod
    def create(self, request: AccessRequest) -> AccessRequest: ...

    @abstractmethod
    def get(self, request_id: str) -> AccessRequest | None: ...

    @abstractmethod
    def put(self, request: AccessRequest) -> AccessRequest: ...

    @abstractmethod
    def list(
        self,
        *,
        placement: Placement,
        state: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> AccessRequestPage:
        """The requests of the sandboxes at ``placement``: an organisation's
        (each of its workspaces'), a workspace's (and its projects') or a
        project's."""

    @abstractmethod
    def pending(self, session_id: str | None = None) -> Iterator[AccessRequest]:
        """Every pending request (the watchers close those whose sandbox or
        session ended); with ``session_id``, those of one session (its
        close)."""

    @abstractmethod
    def grants(self, sandbox_id: str) -> builtins.list[AccessRequest]:
        """The requests of a sandbox approved with the scope ``sandbox``: its
        grants, oldest first."""


class AccessRequestInbox(ABC):
    """The "Needs you" items of the approvers: one for each pending request,
    for the holders of ``ApproveAccess`` at the session's container, closed
    by the answer or the request's close. Never raises."""

    @abstractmethod
    def open(self, request: AccessRequest) -> None: ...

    @abstractmethod
    def close(self, request: AccessRequest) -> None: ...
