"""Enrolled machines of ``agent_session``: values, errors and ports.

A *machine* is a user's own laptop or devbox. Its node (``abi-node``) runs as
the service account ``machine/<name>-<suffix>`` with keys of its own, and
answers the ``node/v1`` contract on its own subtree,
``abi.node.<subject token>``. A machine has one owner. An *enrol code* is a
one-time code (``XXXX-XXXX``, 10 minutes) that enrols the owner's next machine;
only its SHA-256 is stored. This module imports no adapter.
"""

from __future__ import annotations

import builtins
import hashlib
import secrets
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentSessionError,
    LaunchSpec,
)
from naas_abi_core.services.iam.IAMPorts import ResourceNotFoundError

# An enrol code: 8 characters from an alphabet with no look-alike characters
# (no 0/O, 1/I/L, 5/S, 2/Z, 8/B), shown as XXXX-XXXX.
CODE_ALPHABET = "ACDEFGHJKMNPQRTUVWXY34679"
CODE_LENGTH = 8
CODE_SECONDS = 600
MAX_OPEN_CODES = 5
# The longest values a node may send about itself.
MAX_NAME = 100
MAX_FACT = 64


class MachineState(StrEnum):
    ACTIVE = "active"
    REMOVED = "removed"


@dataclass(frozen=True)
class Machine:
    id: str
    owner: str  # principal id
    name: str  # given by the user
    account_id: str  # the service account's principal id
    account_name: str  # machine/<name>-<suffix>
    subject_token: str  # its node's subtree: abi.node.<subject_token>
    os: str
    arch: str
    node_version: str
    created_at: datetime
    state: MachineState = MachineState.ACTIVE
    direct_allowed: bool = False  # the node runs with --allow-direct
    last_seen_at: datetime | None = None
    removed_at: datetime | None = None
    online: bool = False  # not stored: a heartbeat in the last 30 s
    version: int = 0  # the store's compare-and-set version (0: not stored)

    def but(self, **changes: Any) -> Machine:
        return replace(self, **changes)

    @property
    def subject_prefix(self) -> str:
        return f"abi.node.{self.subject_token}"


@dataclass(frozen=True)
class MachinePage:
    items: list[Machine]
    cursor: str | None = None


@dataclass(frozen=True)
class EnrolCode:
    """A new code, in clear: given to its owner once, never stored."""

    code: str
    expires_at: datetime


@dataclass(frozen=True)
class StoredEnrolCode:
    """What is stored of a code: its SHA-256, its owner and its expiry."""

    digest: str
    owner: str
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None = None
    version: int = 0

    def but(self, **changes: Any) -> StoredEnrolCode:
        return replace(self, **changes)

    def open(self, now: datetime) -> bool:
        return self.used_at is None and now < self.expires_at


@dataclass(frozen=True)
class Enrolment:
    """The answer to an enrolment: the key in clear, this one time."""

    key: str
    key_id: str
    machine: Machine


@dataclass(frozen=True)
class NodeFacts:
    """What a node says about itself (its heartbeat)."""

    os: str = ""
    arch: str = ""
    node_version: str = ""
    direct_allowed: bool = False
    gateway_ready: bool = False
    open_sessions: tuple[str, ...] = ()


@dataclass(frozen=True)
class MachineAccount:
    id: str
    name: str


@dataclass(frozen=True)
class MachineKey:
    key_id: str
    value: str


# ---------------------------------------------------------------------------
# Codes
# ---------------------------------------------------------------------------


def new_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return f"{raw[:4]}-{raw[4:]}"


def normalize_code(code: str) -> str | None:
    """The 8 characters of a code as typed (any case, with or without its
    dash and spaces), or None when it cannot be one."""
    raw = "".join(ch for ch in (code or "")[:32] if ch not in " -\t").upper()
    if len(raw) != CODE_LENGTH or any(ch not in CODE_ALPHABET for ch in raw):
        return None
    return raw


def code_digest(code: str) -> str | None:
    """The stored id of a code: the SHA-256 of its 8 characters."""
    raw = normalize_code(code)
    return None if raw is None else hashlib.sha256(raw.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class MachineNotFoundError(ResourceNotFoundError):
    """The machine does not exist, or the caller cannot see it (404)."""

    code = "NOT_FOUND"
    status = 404

    def __init__(self, machine_id: str = "") -> None:
        super().__init__(
            f"agent_session:machine/{machine_id}",
            message=machine_not_found_message(machine_id),
        )
        self.machine_id = machine_id


def machine_not_found_message(machine_id: str) -> str:
    """The message of ``MachineNotFoundError``: over NATS, it tells a missing
    machine from another ``NOT_FOUND`` of the same call."""
    return f"Machine {machine_id} not found"


class EnrolRefusedError(AgentSessionError):
    """A code that is wrong, used or expired: always the same answer."""

    code = "ENROL_REFUSED"
    status = 400
    MESSAGE = "The enrol code is not valid: make a new one in Nexus"

    def __init__(self, message: str = MESSAGE) -> None:
        super().__init__(self.MESSAGE)


class EnrolCodeLimitError(AgentSessionError):
    code = "ENROL_CODE_LIMIT"
    status = 409


class MachineRemovedError(AgentSessionError):
    """An operation that needs an active machine, on a removed one."""

    code = "MACHINE_REMOVED"
    status = 409


class MachineOfflineError(AgentSessionError):
    """A session on a machine whose node sent no heartbeat for 30 s."""

    code = "MACHINE_OFFLINE"
    status = 409


class DirectModeOffError(AgentSessionError):
    """A session that runs directly as its owner, whose direct mode is now
    off (the organisation, or the machine's node): its agent does not start
    again. The mode of a session never changes: start a new session."""

    code = "DIRECT_MODE_OFF"
    status = 409


class MachineBusyError(AgentSessionError):
    """A removal whose write kept losing to other writes: its account is
    already cut off; remove it again to mark it removed."""

    code = "MACHINE_BUSY"
    status = 409


MACHINE_ERRORS_BY_CODE: dict[str, type[AgentSessionError]] = {
    cls.code: cls
    for cls in (
        EnrolRefusedError,
        EnrolCodeLimitError,
        MachineRemovedError,
        MachineOfflineError,
        DirectModeOffError,
        MachineBusyError,
    )
}


class StoredMachineNotFound(KeyError):
    pass


class StoredCodeNotFound(KeyError):
    pass


# ---------------------------------------------------------------------------
# The primary port: what callers use, in process or over NATS
# ---------------------------------------------------------------------------


class Machines(ABC):
    """Enrol, list, read and remove machines (``AgentSessions.machines``)."""

    @abstractmethod
    def create_enrol_code(self) -> EnrolCode:
        """A one-time code for the caller's next machine."""

    @abstractmethod
    def enrol(
        self, code: str, *, name: str, os: str, arch: str, node_version: str
    ) -> Enrolment:
        """Use ``code`` up; make the machine, its account and one key.
        First-party callers only (Nexus's enrol route)."""

    @abstractmethod
    def list(
        self,
        *,
        cursor: str | None = None,
        limit: int = 50,
        include_removed: bool = False,
    ) -> MachinePage:
        """The caller's own machines, newest first."""

    @abstractmethod
    def list_all(
        self,
        *,
        cursor: str | None = None,
        limit: int = 50,
        include_removed: bool = False,
    ) -> MachinePage:
        """Every user's machines (platform admin), newest first."""

    @abstractmethod
    def get(self, machine_id: str) -> Machine: ...

    @abstractmethod
    def remove(self, machine_id: str) -> Machine:
        """Revoke every key of its account, cut its node off, state ``removed``.
        Can be done again."""


# ---------------------------------------------------------------------------
# Secondary ports
# ---------------------------------------------------------------------------


class MachineStore(ABC):
    """Machines and enrol codes. Writes are compare-and-set on ``version``."""

    @abstractmethod
    def create_code(self, code: StoredEnrolCode) -> StoredEnrolCode:
        """Create-only (``StoreConflict`` when the digest exists)."""

    @abstractmethod
    def get_code(self, digest: str) -> StoredEnrolCode:
        """``StoredCodeNotFound``."""

    @abstractmethod
    def put_code(self, code: StoredEnrolCode) -> StoredEnrolCode:
        """Compare-and-set on ``code.version`` (``StoreConflict``)."""

    @abstractmethod
    def codes_of(self, owner: str) -> builtins.list[StoredEnrolCode]: ...

    @abstractmethod
    def delete_code(self, code: StoredEnrolCode) -> None:
        """Delete at its version; a lost race deletes nothing."""

    @abstractmethod
    def create_machine(self, machine: Machine) -> Machine: ...

    @abstractmethod
    def put_machine(self, machine: Machine) -> Machine:
        """Compare-and-set on ``machine.version`` (``StoreConflict``)."""

    @abstractmethod
    def get_machine(self, machine_id: str) -> Machine:
        """``StoredMachineNotFound``."""

    @abstractmethod
    def find_by_token(self, subject_token: str) -> Machine | None: ...

    @abstractmethod
    def list_machines(
        self,
        *,
        owner: str | None = None,
        state: MachineState | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> MachinePage: ...

    def iterate_machines(self, *, owner: str | None = None) -> Iterator[Machine]:
        cursor: str | None = None
        while True:
            page = self.list_machines(owner=owner, cursor=cursor, limit=500)
            yield from page.items
            if not page.cursor:
                return
            cursor = page.cursor


class DirectModeSwitch(ABC):
    """The organisation's switch "run directly as the user" on enrolled
    machines: off unless an admin turns it on. It is one of the three parts
    of direct mode, with the node's ``--allow-direct`` and the start call's
    request."""

    @abstractmethod
    def allows_direct(self, *, workspace_id: str, container: str | None) -> bool:
        """Whether the organisation of this workspace (its IAM container)
        allows direct mode on its people's machines."""


class MachineNetworkPolicy(ABC):
    """The network policy of a session's sandbox on a machine: the node's
    ``OpenRequest.network_policy`` (UTF-8 JSON; empty bytes: no egress)."""

    @abstractmethod
    def for_session(self, spec: LaunchSpec) -> bytes: ...


class MachineAccounts(ABC):
    """The machines' service accounts and keys, made as the engine's own
    principal (the user who enrols gets no wider grant)."""

    @abstractmethod
    def create_account(self, name: str, owner_id: str) -> MachineAccount:
        """The account ``machine/<name>`` with ``owner_id``; ``ValueError``
        when the name is taken."""

    @abstractmethod
    def create_key(self, account_id: str) -> MachineKey: ...

    @abstractmethod
    def remove_account(self, account_id: str) -> None:
        """Revoke every key of the account and suspend it: the warden cuts its
        connections off. Can be done again."""
