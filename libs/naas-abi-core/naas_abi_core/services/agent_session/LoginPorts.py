"""A person's own logins of ``agent_session``: values, errors and ports.

A *login* is one user's own credential for one agent kind. There is one kind,
``claude_code_token``: a token that the user makes with ``claude setup-token``
on their own computer and pastes one time. The token is stored only sealed
(AES-256-GCM, bound to the login's id, owner and kind) and never leaves the
service: no answer, event, log line or error text holds it. A login has one
owner; only the owner acts on it.

Each owner has one *order* of each kind: their logins, and optionally the entry
``organisation`` (the organisation's key), in the order a session tries them.

This module imports no adapter.
"""

from __future__ import annotations

import builtins
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Any

from naas_abi_core.services.agent_session.AgentSessionPorts import AgentSessionError
from naas_abi_core.services.iam.IAMPorts import ResourceNotFoundError

# The one kind of this version: a token of ``claude setup-token``.
CLAUDE_CODE_TOKEN = "claude_code_token"
KINDS: dict[str, str] = {CLAUDE_CODE_TOKEN: "Claude subscription"}
# The order's entry for the organisation's key (never a login id).
ORGANISATION = "organisation"

MAX_TOKEN = 4096
MAX_LOGIN_NAME = 100
# The logins one owner keeps of one kind.
MAX_LOGINS = 20
# At most one vendor call a minute for each login (``refresh_usage``).
USAGE_REFRESH_SECONDS = 60
# Token checks (an add or a token replaced: one vendor call each) of one owner
# in one minute, in one process.
TOKEN_CHECKS_PER_MINUTE = 5

# The text a user confirms when they add a token, and its version. A new
# version of the text needs a new confirmation at the next add.
ACKNOWLEDGEMENT_VERSION = 1
ACKNOWLEDGEMENT_TEXT = (
    "This token gives access to your own Claude subscription. ABI uses it only "
    "for agent sessions that you start yourself, in sandboxes that only you "
    "use. Your subscription's terms apply to this use. You can remove the "
    "token at any time."
)

# Key-like strings that an error text must never repeat.
_KEY_LIKE = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")


def scrub(text: str, *secrets: str) -> str:
    """``text`` without each of ``secrets`` and without ``sk-ant-`` forms.
    Scrub before a text is cut: a cut can split a secret and hide it from the
    scrub."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return _KEY_LIKE.sub("***", text)


class LoginState(StrEnum):
    OK = "ok"  # usable
    OUT = "out"  # at its usage limit until ``out_until``
    REJECTED = "rejected"  # the vendor refused the token (401 or 403)
    UNREADABLE = "unreadable"  # sealed with another key: paste the token again


class LoginToken:
    """A token in clear, in process only. Its ``repr`` and ``str`` never show
    it: a log line or an error that names it shows ``***``."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "LoginToken(***)"

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        return isinstance(other, LoginToken) and other._value == self._value

    def __hash__(self) -> int:
        return hash(("LoginToken", self._value))


@dataclass(frozen=True)
class UsageWindow:
    """One usage window of the vendor: ``five_hour``, ``seven_day``, ..."""

    name: str
    utilization: float  # percent: 100 or more is the limit
    resets_at: datetime | None = None


@dataclass(frozen=True)
class UsageReading:
    """What the vendor said of a login's use, and when."""

    read_at: datetime
    windows: tuple[UsageWindow, ...] = ()
    # Whether extra usage (paid past the plan) is available; None: not said.
    extra_usage: bool | None = None

    def window(self, name: str) -> UsageWindow | None:
        return next((w for w in self.windows if w.name == name), None)


class UsageStatus(StrEnum):
    OK = "ok"  # HTTP 200: the token works, with a reading
    NO_SCOPE = "no_scope"  # 403 for a missing ``user:profile`` scope: works, no reading
    REJECTED = "rejected"  # 401, or another 403: the token is refused
    UNAVAILABLE = "unavailable"  # no answer, or one that cannot be read


@dataclass(frozen=True)
class UsageResult:
    status: UsageStatus
    reading: UsageReading | None = None


@dataclass(frozen=True)
class Sealed:
    """A sealed token: AES-256-GCM, base64 (URL-safe, no padding)."""

    nonce: str
    ciphertext: str = field(repr=False)


@dataclass(frozen=True)
class Login:
    id: str
    owner: str  # principal id, from the call
    kind: str
    name: str  # unique for one owner and kind, case ignored
    created_at: datetime
    updated_at: datetime
    token_set_at: datetime
    acknowledged_at: datetime
    acknowledgement_version: int
    key_id: str  # the sealing key's id: 8 hex digits of its SHA-256
    state: LoginState = LoginState.OK
    sealed: Sealed | None = field(default=None, repr=False)
    out_until: datetime | None = None
    reading: UsageReading | None = None
    # False when the token cannot read its usage (no ``user:profile`` scope).
    usage_available: bool = True
    # The last vendor call for its usage (one a minute at most).
    usage_checked_at: datetime | None = None
    version: int = 0  # the store's compare-and-set version (0: not stored)

    def but(self, **changes: Any) -> Login:
        return replace(self, **changes)

    def metadata(self) -> Login:
        """The login as it leaves the service: never its sealed token."""
        return replace(self, sealed=None)

    @property
    def kind_label(self) -> str:
        return KINDS.get(self.kind, self.kind)


@dataclass(frozen=True)
class LoginOrder:
    """One owner's order of one kind: login ids and ``organisation``."""

    owner: str
    kind: str
    entries: tuple[str, ...] = ()
    version: int = 0

    def but(self, **changes: Any) -> LoginOrder:
        return replace(self, **changes)


@dataclass(frozen=True)
class LoginList:
    """The caller's logins (metadata only), oldest first, and their orders."""

    logins: list[Login]
    orders: dict[str, tuple[str, ...]]


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class LoginNotFoundError(ResourceNotFoundError):
    """The login does not exist, or it is not the caller's (404)."""

    code = "NOT_FOUND"
    status = 404

    def __init__(self, login_id: str = "") -> None:
        super().__init__(
            f"agent_session:login/{login_id}",
            message=login_not_found_message(login_id),
        )
        self.login_id = login_id


def login_not_found_message(login_id: str) -> str:
    return f"Login {login_id} not found"


class InvalidLoginError(AgentSessionError):
    """A request the service cannot take: a kind, a name, a token, an order.
    Its message never repeats a token."""

    code = "INVALID_LOGIN"
    status = 422


class LoginNameTakenError(AgentSessionError):
    code = "LOGIN_NAME_TAKEN"
    status = 409


class LoginLimitError(AgentSessionError):
    code = "LOGIN_LIMIT"
    status = 409


class AcknowledgementRequiredError(AgentSessionError):
    """``add_login`` without the confirmation of the current text."""

    code = "ACKNOWLEDGEMENT_REQUIRED"
    status = 422


class LoginsNotOfferedError(AgentSessionError):
    """The platform does not offer the feature ``agent_session_logins``."""

    code = "LOGINS_NOT_OFFERED"
    status = 403

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or "Your own logins are not offered on this platform")


class TokenRejectedError(AgentSessionError):
    """The vendor refused the token: nothing is stored."""

    code = "TOKEN_REJECTED"
    status = 422

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or "Token rejected")


class TokenCheckFailedError(AgentSessionError):
    """The vendor did not answer the check: nothing is stored."""

    code = "TOKEN_CHECK_FAILED"
    status = 503

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or "Could not check the token, try again")


class TooManyTokenChecksError(AgentSessionError):
    """Too many token checks of one owner in a minute: no vendor call."""

    code = "TOO_MANY_CHECKS"
    status = 429

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            message or "Too many token checks: wait a minute, then try again"
        )


class LoginKeyNotReadyError(AgentSessionError):
    """The sealing key is being made by another process: nothing is stored."""

    code = "LOGIN_KEY_NOT_READY"
    status = 503

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or "Logins are being set up, try again")


class LoginConflictError(AgentSessionError):
    """A write that kept losing to other writes of the same login."""

    code = "LOGIN_CONFLICT"
    status = 409


class LoginNotUsableError(AgentSessionError):
    """``open_login`` on a login that is not ``ok`` (out, rejected, unreadable)."""

    code = "LOGIN_NOT_USABLE"
    status = 409


class LoginNotInPersonError(AgentSessionError):
    """A login named for a session that its owner does not start or resume in
    person: a service account that acts for them (a coordinator, a schedule,
    Master), a module, or an agent's session key."""

    code = "LOGIN_NOT_IN_PERSON"
    status = 403

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            message
            or "A login is used only in a session that its owner starts or "
            "resumes in person"
        )


class CredentialNotAvailableError(AgentSessionError):
    """A credential that the session cannot run on: the organisation's key of
    a profile that has none, a login of a kind the profile does not take, a
    login for a session on an enrolled machine, or an engine that gives no
    agent a login."""

    code = "CREDENTIAL_NOT_AVAILABLE"
    status = 409


class CredentialRefused(AgentSessionError):
    """No credential for this start of the agent: the session's ``error``
    event has ``event_code`` (``usage_limit``, ``no_credential``,
    ``login_not_usable``, ``login_not_offered``, ``login_not_in_person``) and,
    for ``usage_limit``, the earliest reset (``resets_at``)."""

    code = "CREDENTIAL_REFUSED"
    status = 409

    def __init__(
        self, event_code: str, message: str, *, resets_at: datetime | None = None
    ) -> None:
        super().__init__(message)
        self.event_code = event_code
        self.resets_at = resets_at

    def event_data(self) -> dict[str, Any]:
        data: dict[str, Any] = {"code": self.event_code, "message": str(self)}
        if self.event_code == "usage_limit":
            data["resets_at"] = (
                None if self.resets_at is None else self.resets_at.isoformat()
            )
        return data


LOGIN_ERRORS_BY_CODE: dict[str, type[AgentSessionError]] = {
    cls.code: cls
    for cls in (
        InvalidLoginError,
        LoginNameTakenError,
        LoginLimitError,
        AcknowledgementRequiredError,
        LoginsNotOfferedError,
        TokenRejectedError,
        TokenCheckFailedError,
        TooManyTokenChecksError,
        LoginKeyNotReadyError,
        LoginConflictError,
        LoginNotUsableError,
        LoginNotInPersonError,
        CredentialNotAvailableError,
    )
}


class StoredLoginNotFound(KeyError):
    pass


class LoginUnreadable(Exception):
    """A sealed token that does not open: another key, or another login,
    owner or kind than the one it was sealed for."""


# ---------------------------------------------------------------------------
# The primary port: what callers use, in process or over NATS
# ---------------------------------------------------------------------------


class Logins(ABC):
    """The caller's own logins (``AgentSessions.logins``). No operation of
    this port gives a token, and no NATS subject carries one: adding a login
    and replacing its token are in process only (``LoginService``)."""

    @abstractmethod
    def list_logins(self, *, kind: str | None = None) -> LoginList: ...

    @abstractmethod
    def get_login(self, login_id: str) -> Login:
        """Metadata only."""

    @abstractmethod
    def rename_login(self, login_id: str, name: str) -> Login: ...

    @abstractmethod
    def remove_login(self, login_id: str) -> None: ...

    @abstractmethod
    def set_order(self, kind: str, entries: builtins.list[str]) -> LoginOrder:
        """Each of the caller's logins of ``kind`` once, and ``organisation``
        at most once, in the order a session tries them."""

    @abstractmethod
    def refresh_usage(self, login_id: str) -> Login:
        """Read the login's usage again (one vendor call a minute at most)."""


# ---------------------------------------------------------------------------
# Secondary ports
# ---------------------------------------------------------------------------


class LoginStore(ABC):
    """Logins and orders. Writes are compare-and-set on ``version``."""

    @abstractmethod
    def create_login(self, login: Login) -> Login:
        """Create-only (``StoreConflict`` when the id exists)."""

    @abstractmethod
    def put_login(self, login: Login) -> Login:
        """Compare-and-set on ``login.version`` (``StoreConflict``)."""

    @abstractmethod
    def get_login(self, login_id: str) -> Login:
        """``StoredLoginNotFound``."""

    @abstractmethod
    def logins_of(self, owner: str, *, kind: str | None = None) -> builtins.list[Login]:
        """The owner's logins, oldest first."""

    @abstractmethod
    def delete_login(self, login: Login) -> None:
        """Delete at its version (``StoreConflict`` when it changed); a login
        that is gone already: nothing."""

    @abstractmethod
    def get_order(self, owner: str, kind: str) -> LoginOrder | None: ...

    @abstractmethod
    def put_order(self, order: LoginOrder) -> LoginOrder:
        """Create at version 0, else compare-and-set (``StoreConflict``)."""


class LoginSealer(ABC):
    """Seals a token for one login, owner and kind, and opens it again."""

    @abstractmethod
    def seal(
        self, token: LoginToken, *, login_id: str, owner: str, kind: str
    ) -> tuple[Sealed, str]:
        """The sealed token, with a new nonce each time, and the key's id.
        Makes the key at its first use."""

    @abstractmethod
    def open(
        self, sealed: Sealed, *, key_id: str, login_id: str, owner: str, kind: str
    ) -> LoginToken:
        """``LoginUnreadable`` when it does not open (another key, login,
        owner or kind)."""

    @abstractmethod
    def key_id(self) -> str | None:
        """The current key's id, or None when no key is made yet (never
        makes one)."""


class LoginUsageReader(ABC):
    """Reads a login's usage from its vendor, with its token. Never logs,
    raises or returns the token."""

    @abstractmethod
    def read(self, kind: str, token: LoginToken) -> UsageResult: ...
