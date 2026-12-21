"""A person's own logins: add, list, read, rename, replace the token, remove,
the order, usage readings; and ``open_login`` for the service's own use.

``AgentSessionService.logins``. Every operation is checked with IAM
(``iam_catalog.py``, type ``login``) and refuses anyone but the login's owner.
See ``AGENTS.md``, "Logins".

**Never the token.** The token is a ``LoginToken`` (its ``repr`` shows
``***``) from the call on, and only its sealed form is stored. No answer,
activity entry, log line or error text has it. ``add_login``,
``replace_token`` and ``open_login`` are in process only: no NATS subject
carries a token.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    ANONYMOUS_PRINCIPAL,
    call_subject,
    current_call_context,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Clock,
    StoreConflict,
    SystemClock,
)
from naas_abi_core.services.agent_session.iam_catalog import CATALOG, LOGIN
from naas_abi_core.services.agent_session.LoginPorts import (
    ACKNOWLEDGEMENT_VERSION,
    KINDS,
    MAX_LOGIN_NAME,
    MAX_LOGINS,
    MAX_TOKEN,
    ORGANISATION,
    OUT_UNKNOWN_SECONDS,
    TOKEN_CHECKS_PER_MINUTE,
    USAGE_REFRESH_SECONDS,
    AcknowledgementRequiredError,
    InvalidLoginError,
    LimitSignal,
    Login,
    LoginConflictError,
    LoginLimitError,
    LoginList,
    LoginNameTakenError,
    LoginNotFoundError,
    LoginNotUsableError,
    LoginOrder,
    Logins,
    LoginSealer,
    LoginsNotOfferedError,
    LoginState,
    LoginStore,
    LoginToken,
    LoginUnreadable,
    LoginUsageReader,
    StoredLoginNotFound,
    TokenCheckFailedError,
    TokenRejectedError,
    TooManyTokenChecksError,
    UsageResult,
    UsageStatus,
    full_until,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    LoginCreated,
    LoginDeleted,
    LoginUpdated,
)
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

# How many times a write is tried again when another write of the same login
# or order came first.
WRITE_ATTEMPTS = 5

# The activity log's event types (metadata only: never a token).
LOGIN_ADDED = "agent_session.login.added"
LOGIN_TOKEN_REPLACED = "agent_session.login.token_replaced"
LOGIN_REMOVED = "agent_session.login.removed"
LOGIN_USED = "agent_session.login.used"
LOGIN_OUT = "agent_session.login.out"
LOGIN_MOVED = "agent_session.login.moved"


def checked_token(token: str | LoginToken) -> LoginToken:
    """``token`` as a ``LoginToken``, or ``InvalidLoginError``: not empty, no
    space, line break or control character, at most 4,096 characters. The
    error never repeats the token."""
    value = token.reveal() if isinstance(token, LoginToken) else token
    if not isinstance(value, str) or not value:
        raise InvalidLoginError("A token is required")
    if len(value) > MAX_TOKEN:
        raise InvalidLoginError(f"A token has at most {MAX_TOKEN} characters")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise InvalidLoginError("A token has no space, line break or control character")
    return token if isinstance(token, LoginToken) else LoginToken(value)


def checked_name(name: str) -> str:
    value = (name or "").strip() if isinstance(name, str) else ""
    if not value:
        raise InvalidLoginError("A login has a name")
    if len(value) > MAX_LOGIN_NAME or any(
        ord(ch) < 32 or ord(ch) == 127 for ch in value
    ):
        raise InvalidLoginError(
            f"A login's name has at most {MAX_LOGIN_NAME} printable characters"
        )
    return value


def checked_kind(kind: str) -> str:
    if kind not in KINDS:
        raise InvalidLoginError(
            f"Unknown login kind; one of: {', '.join(sorted(KINDS))}"
        )
    return kind


def with_result(
    login: Login,
    result: UsageResult,
    now: datetime,
    signal: LimitSignal | None = None,
) -> Login:
    """``login`` after one usage reading at ``now``.

    * HTTP 200 keeps the reading; a missing scope keeps none; 401 or 403 makes
      it ``rejected``; no answer keeps the last reading. An answer that works
      makes a ``rejected`` login ``ok`` again.
    * **The limit.** A reading with a window at ``FULL_UTILIZATION`` or more
      makes it ``out`` until that window's reset (``full_until``). The
      vendor's ``rejected`` (``signal``) with a reset still to come also makes
      it ``out`` until that reset, whatever the reading: the vendor refused
      the turn for a limit, also one of a window that the reading does not
      show. Else it was a short throttle, and nothing is marked.
    * With no reading (a token with no ``user:profile`` scope, or no answer),
      the agent's own word decides, when there is one: ``rejected`` makes the
      login ``out`` until the reset it gave (``OUT_UNKNOWN_SECONDS`` when it
      gave none). Else nothing changes.
    * An ``out`` login stays ``out`` until its ``out_until`` (``Login.at``
      then reads it as ``ok``): a later reading with no full window does not
      end it early, because the limit can be one that the reading does not
      show.
    """
    changed = login.but(usage_checked_at=now)
    if result.status == UsageStatus.OK:
        changed = changed.but(reading=result.reading, usage_available=True)
    elif result.status == UsageStatus.NO_SCOPE:
        changed = changed.but(reading=None, usage_available=False)
    elif result.status == UsageStatus.REJECTED:
        return changed.but(state=LoginState.REJECTED)
    if changed.state == LoginState.REJECTED and result.status in (
        UsageStatus.OK,
        UsageStatus.NO_SCOPE,
    ):
        changed = changed.but(state=LoginState.OK)
    if changed.state in (LoginState.REJECTED, LoginState.UNREADABLE):
        return changed
    until: datetime | None = None
    if result.status == UsageStatus.OK:
        until = full_until(result.reading)
        if (
            until is None
            and signal is not None
            and signal.rejected
            and signal.resets_at is not None
            and signal.resets_at > now
        ):
            until = signal.resets_at
    elif signal is not None and signal.rejected:
        until = signal.resets_at or now + timedelta(seconds=OUT_UNKNOWN_SECONDS)
    if until is not None and until > now:
        if changed.state == LoginState.OUT and changed.out_until is not None:
            until = max(until, changed.out_until)
        return changed.but(state=LoginState.OUT, out_until=until)
    if changed.state == LoginState.OUT and (
        changed.out_until is None or changed.out_until <= now
    ):
        return changed.but(state=LoginState.OK, out_until=None)
    return changed


class _TokenChanged(Exception):
    """The stored login has another token than the one a reading used."""


def _token_of(login: Login) -> tuple[Any, ...]:
    """What says which token a login holds (never the token itself)."""
    return (login.sealed, login.key_id, login.token_set_at)


class LoginService(Logins):
    """The logins of ``agent_session``, on the serving engine."""

    def __init__(
        self,
        *,
        store: LoginStore,
        sealer: LoginSealer,
        usage: LoginUsageReader,
        guard: ServiceGuard,
        offered: Callable[[str | None], bool],
        record: Callable[[str, dict[str, Any]], None] = lambda kind, data: None,
        clock: Clock | None = None,
        new_id: Callable[[], str] | None = None,
        emit: Callable[[object], None] = lambda event: None,
    ) -> None:
        """``offered(container)``: whether the feature ``agent_session_logins``
        is offered (None: the platform's offer). ``record(event_type,
        attributes)``: one entry of the caller's activity log. ``emit``: the
        audit event of a login added, changed or removed (never its token)."""
        self.store, self.sealer, self.usage = store, sealer, usage
        self._guard = guard
        self._offered = offered
        self._record = record
        self._emit = emit
        self.clock = clock or SystemClock()
        self._new_id = new_id or (lambda: secrets.token_hex(16))
        # One owner's adds, renames, removals and orders, one at a time.
        self._owner_locks: dict[str, threading.Lock] = {}
        # login id -> the time of its last vendor call (this process).
        self._usage_calls: dict[str, datetime] = {}
        # owner -> the times of their token checks in the last minute (this
        # process): an add and a token replaced each make one vendor call.
        self._token_checks: dict[str, list[datetime]] = {}
        self._lock = threading.Lock()
        # Called with a login id and ``removed`` or ``replaced`` once its token
        # ends: the service stops the agents that run on it (never raises).
        self.on_token_end: Callable[[str, str], object] | None = None
        # Each called with an owner's principal id once their logins may run
        # more than before (a login added, a token replaced, a new order, a
        # usage reading that found room): a work agent refused for want of a
        # login may start again (never raises). In process only.
        self._logins_changed: list[Callable[[str], object]] = []

    # -- who ----------------------------------------------------------------------

    @staticmethod
    def _principal() -> str:
        return call_subject() or ANONYMOUS_PRINCIPAL.id

    def _owner_lock(self, owner: str) -> threading.Lock:
        with self._lock:
            return self._owner_locks.setdefault(owner, threading.Lock())

    def _check(self, action: str, login_id: str) -> Login:
        """The caller's own login, or ``LoginNotFoundError``: a login of
        another user is not found, whoever asks (a platform admin too)."""
        try:
            login = self.store.get_login(login_id)
        except StoredLoginNotFound:
            raise LoginNotFoundError(login_id) from None
        self._guard.require(
            action,
            LOGIN,
            [login.owner, login.id],
            not_found=lambda: LoginNotFoundError(login_id),
        )
        if login.owner != self._principal():
            raise LoginNotFoundError(login_id)
        return login

    def _require_own(self, action: str, owner: str) -> None:
        """``action`` on the caller's own logins as a whole (an add, the order)."""
        self._guard.require(
            action,
            LOGIN,
            [owner, "-"],
            not_found=lambda: LoginNotFoundError("-"),
        )

    # -- what leaves the service -----------------------------------------------------

    def _view(self, login: Login, key_id: str | None) -> Login:
        """Metadata only; ``unreadable`` when it was sealed under another key;
        ``ok`` again once the time it was out until has come."""
        if login.state in (LoginState.OK, LoginState.OUT) and login.key_id != key_id:
            login = login.but(state=LoginState.UNREADABLE)
        return login.at(self.clock.now()).metadata()

    def _key_id(self) -> str | None:
        return self.sealer.key_id()

    @staticmethod
    def _entries(order: LoginOrder | None, ids: set[str]) -> tuple[str, ...]:
        """The order as it can be used: entries of logins that exist."""
        if order is None:
            return ()
        return tuple(e for e in order.entries if e == ORGANISATION or e in ids)

    # -- reads ------------------------------------------------------------------------

    def list_logins(self, *, kind: str | None = None) -> LoginList:
        owner = self._principal()
        if kind is not None:
            checked_kind(kind)
        self._require_own("ListLogins", owner)
        logins = self.store.logins_of(owner, kind=kind)
        logins = self._guard.filter(
            "ListLogins", LOGIN, logins, lambda x: [x.owner, x.id]
        )
        key_id = self._key_id() if logins else None
        orders: dict[str, tuple[str, ...]] = {}
        for each in [kind] if kind is not None else sorted(KINDS):
            ids = {x.id for x in logins if x.kind == each}
            orders[each] = self._entries(self.store.get_order(owner, each), ids)
        return LoginList(logins=[self._view(x, key_id) for x in logins], orders=orders)

    def get_login(self, login_id: str) -> Login:
        login = self._check("GetLogin", login_id)
        return self._view(login, self._key_id())

    # -- add and replace (in process only) -------------------------------------------

    def _count_token_check(self, owner: str) -> None:
        """One more token check of ``owner``, or ``TooManyTokenChecksError``
        with no vendor call: at most ``TOKEN_CHECKS_PER_MINUTE`` in a minute.
        A refused or failed check counts too."""
        now = self.clock.now()
        with self._lock:
            recent = [
                at
                for at in self._token_checks.get(owner, ())
                if (now - at).total_seconds() < 60
            ]
            if len(recent) >= TOKEN_CHECKS_PER_MINUTE:
                self._token_checks[owner] = recent
                raise TooManyTokenChecksError()
            recent.append(now)
            self._token_checks[owner] = recent

    def _read_usage(self, owner: str, kind: str, token: LoginToken) -> UsageResult:
        """The check of a token: one usage reading. A rejected token or no
        answer stores nothing."""
        self._count_token_check(owner)
        result = self.usage.read(kind, token)
        if result.status == UsageStatus.REJECTED:
            raise TokenRejectedError()
        if result.status == UsageStatus.UNAVAILABLE:
            raise TokenCheckFailedError()
        return result

    def _check_name(
        self, owner: str, kind: str, name: str, *, but: str | None = None
    ) -> list[Login]:
        logins = self.store.logins_of(owner, kind=kind)
        key = name.casefold()
        if any(x.name.casefold() == key and x.id != but for x in logins):
            raise LoginNameTakenError(f"You have a login named {name!r} already")
        return logins

    def add_login(
        self,
        kind: str,
        name: str,
        token: str | LoginToken,
        *,
        acknowledged: int | None,
    ) -> Login:
        """Check the token with one usage reading, then seal and store it.
        ``acknowledged``: the version of the text the user confirmed; it must
        be the current one (``ACKNOWLEDGEMENT_VERSION``). The first login of
        a kind makes the order: that login only (``organisation`` is not in it
        until the user puts it there); a later one goes at its end."""
        token = checked_token(token)
        owner = self._principal()
        if current_call_context().user is None:
            raise PermissionDeniedError(
                CATALOG.qualified("CreateLogin"),
                f"agent_session:login/{owner}/-",
                message="Only a person adds their own login",
            )
        self._require_own("CreateLogin", owner)
        if not self._is_offered(None):
            raise LoginsNotOfferedError()
        kind = checked_kind(kind)
        name = checked_name(name)
        if acknowledged != ACKNOWLEDGEMENT_VERSION:
            raise AcknowledgementRequiredError(
                "Confirm the text about your subscription to add a token"
            )
        if len(self._check_name(owner, kind, name)) >= MAX_LOGINS:
            raise LoginLimitError(f"At most {MAX_LOGINS} logins of one kind")
        result = self._read_usage(owner, kind, token)
        now = self.clock.now()
        login_id = self._new_id()
        sealed, key_id = self.sealer.seal(
            token, login_id=login_id, owner=owner, kind=kind
        )
        with self._owner_lock(owner):
            if len(self._check_name(owner, kind, name)) >= MAX_LOGINS:
                raise LoginLimitError(f"At most {MAX_LOGINS} logins of one kind")
            login = self.store.create_login(
                Login(
                    id=login_id,
                    owner=owner,
                    kind=kind,
                    name=name,
                    created_at=now,
                    updated_at=now,
                    token_set_at=now,
                    acknowledged_at=now,
                    acknowledgement_version=ACKNOWLEDGEMENT_VERSION,
                    key_id=key_id,
                    sealed=sealed,
                    reading=result.reading,
                    usage_available=result.status == UsageStatus.OK,
                    usage_checked_at=now,
                )
            )
            self._change_order(owner, kind, lambda entries: (*entries, login_id))
        self._activity(LOGIN_ADDED, login)
        self._audit(LoginCreated, login.owner, login.id, login.kind)
        self._tell_changed(owner)
        return self._view(login, key_id)

    def replace_token(
        self, login_id: str, token: str | LoginToken, *, name: str | None = None
    ) -> Login:
        """A new token for the login, checked as at an add; with ``name``, the
        login is renamed in the same write. A refused name, a rejected token
        or no answer changes nothing: the name is checked before the token."""
        token = checked_token(token)
        login = self._check("UpdateLogin", login_id)
        if name is not None:
            name = checked_name(name)
            self._check_name(login.owner, login.kind, name, but=login.id)
        result = self._read_usage(login.owner, login.kind, token)
        sealed, key_id = self.sealer.seal(
            token, login_id=login.id, owner=login.owner, kind=login.kind
        )
        now = self.clock.now()

        def change(current: Login) -> Login:
            return current.but(
                name=current.name if name is None else name,
                sealed=sealed,
                key_id=key_id,
                state=LoginState.OK,
                out_until=None,
                reading=result.reading,
                usage_available=result.status == UsageStatus.OK,
                usage_checked_at=now,
                token_set_at=now,
                updated_at=now,
            )

        # A rename in the same write: both changed.
        changed = "token" if name is None or name == login.name else "token,name"
        if name is None:
            login = self._write(login, change)
        else:
            with self._owner_lock(login.owner):
                # Again under the owner's lock: a rename may have come first.
                self._check_name(login.owner, login.kind, name, but=login.id)
                login = self._write(login, change)
        self._activity(LOGIN_TOKEN_REPLACED, login)
        self._audit(LoginUpdated, login.owner, login.id, login.kind, changed)
        self._token_ended(login.id, "replaced")
        self._tell_changed(login.owner)
        return self._view(login, key_id)

    # -- other writes ------------------------------------------------------------------

    def rename_login(self, login_id: str, name: str) -> Login:
        login = self._check("UpdateLogin", login_id)
        name = checked_name(name)
        with self._owner_lock(login.owner):
            self._check_name(login.owner, login.kind, name, but=login.id)
            now = self.clock.now()
            login = self._write(login, lambda x: x.but(name=name, updated_at=now))
        self._audit(LoginUpdated, login.owner, login.id, login.kind, "name")
        return self._view(login, self._key_id())

    def remove_login(self, login_id: str) -> None:
        """Delete the login and its sealed token, and take it out of the order."""
        login = self._check("DeleteLogin", login_id)
        with self._owner_lock(login.owner):
            for _ in range(WRITE_ATTEMPTS):
                try:
                    self.store.delete_login(login)
                    break
                except StoreConflict:
                    try:
                        login = self.store.get_login(login_id)
                    except StoredLoginNotFound:
                        break
            else:
                raise LoginConflictError(
                    f"Login {login_id} changed while it was removed: remove it again"
                )
            self._change_order(
                login.owner,
                login.kind,
                lambda entries: tuple(e for e in entries if e != login_id),
            )
        with self._lock:
            self._usage_calls.pop(login_id, None)
        self._activity(LOGIN_REMOVED, login)
        self._audit(LoginDeleted, login.owner, login.id, login.kind)
        self._token_ended(login.id, "removed")

    def set_order(self, kind: str, entries: list[str]) -> LoginOrder:
        owner = self._principal()
        kind = checked_kind(kind)
        self._require_own("UpdateLogin", owner)
        wanted = tuple(entries)
        if len(set(wanted)) != len(wanted):
            raise InvalidLoginError("The order names each entry once")
        with self._owner_lock(owner):
            ids = {x.id for x in self.store.logins_of(owner, kind=kind)}
            named = {e for e in wanted if e != ORGANISATION}
            if named != ids:
                raise InvalidLoginError(
                    "The order names each of your logins of this kind once, "
                    f"and {ORGANISATION!r} at most once"
                )
            order = self._change_order(owner, kind, lambda _entries: wanted)
        self._audit(LoginUpdated, owner, None, kind, "order")
        self._tell_changed(owner)
        return order

    def _change_order(
        self,
        owner: str,
        kind: str,
        change: Callable[[tuple[str, ...]], tuple[str, ...]],
    ) -> LoginOrder:
        for _ in range(WRITE_ATTEMPTS):
            current = self.store.get_order(owner, kind) or LoginOrder(owner, kind)
            try:
                return self.store.put_order(
                    current.but(entries=change(current.entries))
                )
            except StoreConflict:
                continue
        raise LoginConflictError("The order changed while it was written: try again")

    def _write(self, login: Login, change: Callable[[Login], Login]) -> Login:
        """``change`` applied to the stored login, again on a lost race."""
        for _ in range(WRITE_ATTEMPTS):
            try:
                return self.store.put_login(change(login))
            except StoreConflict:
                try:
                    login = self.store.get_login(login.id)
                except StoredLoginNotFound:
                    raise LoginNotFoundError(login.id) from None
        raise LoginConflictError(
            f"Login {login.id} changed while it was written: try again"
        )

    # -- usage --------------------------------------------------------------------------

    def refresh_usage(self, login_id: str) -> Login:
        """Read the login's usage again: at most one vendor call a minute for
        each login (else the stored reading, with its age). HTTP 401 or 403
        makes it ``rejected``; no answer keeps the last reading."""
        login = self._check("UpdateLogin", login_id)
        key_id = self._key_id()
        now = self.clock.now()
        if login.state == LoginState.UNREADABLE or login.key_id != key_id:
            return self._view(login, key_id)
        if (
            login.usage_checked_at is not None
            and (now - login.usage_checked_at).total_seconds() < USAGE_REFRESH_SECONDS
        ):
            return self._view(login, key_id)
        with self._lock:
            last = self._usage_calls.get(login.id)
            if (
                last is not None
                and (now - last).total_seconds() < USAGE_REFRESH_SECONDS
            ):
                return self._view(login, key_id)
            self._usage_calls[login.id] = now
        try:
            token = self._open(login)
        except LoginNotUsableError:
            try:
                return self._view(self.store.get_login(login.id), key_id)
            except StoredLoginNotFound:
                raise LoginNotFoundError(login.id) from None
        result = self.usage.read(login.kind, token)
        del token
        before = login
        try:
            login = self.store.put_login(with_result(login, result, now))
        except StoreConflict:
            # Another write came first (a rename, a new token): keep it.
            try:
                login = self.store.get_login(login.id)
            except StoredLoginNotFound:
                raise LoginNotFoundError(login.id) from None
        self._out_entry(before, login, now)
        if login.usage_available and not before.usage_available:
            self._tell_changed(login.owner)
        return self._view(login, key_id)

    # -- the usage limit (in process only: the runner's) ---------------------------------

    def limit_reached(
        self, login_id: str, *, session_owner: str, signal: LimitSignal | None
    ) -> Login | None:
        """A turn of a session of ``session_owner`` on this login ended at a
        rate limit: read its usage at once (one vendor call, whatever the
        last one's age) and mark it ``out`` when it is at its limit
        (``with_result``). The login as it is now (metadata), or None when it
        is gone or not the owner's. A short throttle marks nothing."""
        return self._read_for_session(
            login_id, session_owner=session_owner, signal=signal, every=0
        )

    def watch_usage(self, login_id: str, *, session_owner: str) -> Login | None:
        """The reading of a login while its owner has a live session on it
        (the runner's, every ``USAGE_WATCH_SECONDS``): one at 100 % or more
        marks it ``out`` before an error comes. No vendor call when one was
        made in the last minute (the owner's page, a limit). The login as it
        is now (metadata), or None when it is gone or not the owner's."""
        return self._read_for_session(
            login_id,
            session_owner=session_owner,
            signal=None,
            every=USAGE_REFRESH_SECONDS,
        )

    def _read_for_session(
        self,
        login_id: str,
        *,
        session_owner: str,
        signal: LimitSignal | None,
        every: float,
    ) -> Login | None:
        try:
            login = self.store.get_login(login_id)
        except StoredLoginNotFound:
            return None
        if not session_owner or login.owner != session_owner:
            return None
        key_id = self._key_id()
        now = self.clock.now()
        if login.state == LoginState.UNREADABLE or login.key_id != key_id:
            return self._view(login, key_id)
        with self._lock:
            last = self._usage_calls.get(login.id)
            checked = max(
                (x for x in (last, login.usage_checked_at) if x is not None),
                default=None,
            )
            if checked is not None and (now - checked).total_seconds() < every:
                return self._view(login, key_id)
            self._usage_calls[login.id] = now
        try:
            token = self._open(login)
        except LoginNotUsableError:
            try:
                return self._view(self.store.get_login(login.id), key_id)
            except StoredLoginNotFound:
                return None
        result = self.usage.read(login.kind, token)
        del token
        before = login
        read_with = _token_of(login)

        def change(current: Login) -> Login:
            if _token_of(current) != read_with:
                # A new token came while the old one was read: the reading is
                # the old token's, and never marks the new one.
                raise _TokenChanged
            return with_result(current, result, now, signal)

        try:
            login = self._write(login, change)
        except _TokenChanged:
            try:
                return self._view(self.store.get_login(login.id), key_id)
            except StoredLoginNotFound:
                return None
        except (LoginNotFoundError, LoginConflictError):
            return None
        self._out_entry(before, login, now)
        return self._view(login, key_id)

    def _out_entry(self, before: Login, after: Login, now: datetime) -> None:
        """The activity entry of a login that went out (or whose reset moved):
        the login and until when (metadata only)."""
        if not after.is_out(now):
            return
        if before.is_out(now) and before.out_until == after.out_until:
            return
        try:
            self._record(
                LOGIN_OUT,
                {
                    "login_id": after.id,
                    "kind": after.kind,
                    "out_until": None
                    if after.out_until is None
                    else after.out_until.isoformat(),
                },
            )
        except Exception as exc:  # noqa: BLE001 - the log never breaks the call
            logger.warning(
                f"agent_session: a login's activity entry failed ({type(exc).__name__})"
            )

    def record_moved(
        self,
        session_id: str,
        workspace_id: str,
        *,
        kind: str,
        from_login: str | None,
        to_login: str,
    ) -> None:
        """The activity entry of a session that moved to another login of its
        owner (its login was out): the session, both logins, the workspace."""
        try:
            self._record(
                LOGIN_MOVED,
                {
                    "session_id": session_id,
                    "workspace_id": workspace_id,
                    "kind": kind,
                    "from_login_id": from_login,
                    "to_login_id": to_login,
                },
            )
        except Exception as exc:  # noqa: BLE001 - the log never breaks the move
            logger.warning(
                f"agent_session: a login's activity entry failed ({type(exc).__name__})"
            )

    # -- the token, for the service's own use (in process only) -------------------------

    def _open(self, login: Login) -> LoginToken:
        if login.sealed is None:
            raise LoginNotUsableError(f"Login {login.id} holds no token")
        try:
            return self.sealer.open(
                login.sealed,
                key_id=login.key_id,
                login_id=login.id,
                owner=login.owner,
                kind=login.kind,
            )
        except LoginUnreadable:
            try:
                self.store.put_login(login.but(state=LoginState.UNREADABLE))
            except (StoreConflict, StoredLoginNotFound):
                pass  # another write came first: the next read sees it again
            raise LoginNotUsableError(
                f"Login {login.id} is unreadable: paste its token again"
            ) from None

    def open_login(self, login_id: str, *, session_owner: str) -> LoginToken:
        """The login's token, for a session of ``session_owner`` to use. In
        process only: on no port that a remote caller reaches. Only when
        ``session_owner`` is the login's owner (else ``LoginNotFoundError``)
        and the login is ``ok`` (else ``LoginNotUsableError``)."""
        try:
            login = self.store.get_login(login_id)
        except StoredLoginNotFound:
            raise LoginNotFoundError(login_id) from None
        if not session_owner or login.owner != session_owner:
            raise LoginNotFoundError(login_id)
        state = login.at(self.clock.now()).state
        if state != LoginState.OK:
            raise LoginNotUsableError(f"Login {login_id} is {state.value}")
        return self._open(login)

    def login_for_session(self, login_id: str, *, session_owner: str) -> Login:
        """The login's metadata, for a session of ``session_owner``: in process
        only. A login of anyone else is not found (``LoginNotFoundError``), as
        one that does not exist."""
        try:
            login = self.store.get_login(login_id)
        except StoredLoginNotFound:
            raise LoginNotFoundError(login_id) from None
        if not session_owner or login.owner != session_owner:
            raise LoginNotFoundError(login_id)
        return self._view(login, self._key_id())

    def order_for_session(self, kind: str, *, session_owner: str) -> list[Login | str]:
        """The order of ``session_owner``'s logins of ``kind`` as a session
        tries them: each entry's login (metadata), or ``organisation``. In
        process only. Empty: the owner has no login of that kind."""
        logins = {x.id: x for x in self.store.logins_of(session_owner, kind=kind)}
        if not logins:
            return []
        key_id = self._key_id()
        order = self._entries(self.store.get_order(session_owner, kind), set(logins))
        named = set(order)
        # A login that the order misses (a write lost between the two) goes last.
        entries = [*order, *(x for x in logins if x not in named)]
        return [
            ORGANISATION if e == ORGANISATION else self._view(logins[e], key_id)
            for e in entries
        ]

    def record_used(self, login: Login, *, session_id: str, workspace_id: str) -> None:
        """The activity entry of a login a session's agent starts on: the
        session, the login and the workspace (metadata only)."""
        try:
            self._record(
                LOGIN_USED,
                {
                    "login_id": login.id,
                    "kind": login.kind,
                    "session_id": session_id,
                    "workspace_id": workspace_id,
                },
            )
        except Exception as exc:  # noqa: BLE001 - the log never breaks the start
            logger.warning(
                f"agent_session: a login's activity entry failed ({type(exc).__name__})"
            )

    def on_logins_changed(self, listener: Callable[[str], object]) -> None:
        """``listener`` is called with an owner's principal id once their
        logins may run more than before: a login added, a token replaced, a
        new order, a usage reading that found room again. In process only."""
        self._logins_changed.append(listener)

    def _tell_changed(self, owner: str) -> None:
        for listener in list(self._logins_changed):
            try:
                listener(owner)
            except Exception as exc:  # noqa: BLE001 - the write is done
                logger.warning(
                    "agent_session: a listener of login changes failed "
                    f"({type(exc).__name__})"
                )

    def _token_ended(self, login_id: str, reason: str) -> None:
        hook = self.on_token_end
        if hook is None:
            return
        try:
            hook(login_id, reason)
        except Exception as exc:  # noqa: BLE001 - the remove or replace is done
            logger.warning(
                f"agent_session: the sessions on login {login_id} were not "
                f"stopped ({type(exc).__name__})"
            )

    # -- helpers ------------------------------------------------------------------------

    def _is_offered(self, container: str | None) -> bool:
        try:
            return bool(self._offered(container))
        except Exception as exc:  # noqa: BLE001 - not offered when unreadable
            logger.warning(
                f"agent_session: the logins' offer could not be read ({type(exc).__name__})"
            )
            return False

    def _audit(
        self,
        event: type[LoginCreated | LoginUpdated | LoginDeleted],
        owner: str,
        login_id: str | None,
        kind: str,
        change: str | None = None,
    ) -> None:
        """The audit event of a login added, changed or removed: ids, its kind
        and what changed; never its token or its name. Never raises."""
        try:
            self._emit(
                event(user=owner, login_id=login_id, login_kind=kind, change=change)
            )
        except Exception as exc:  # noqa: BLE001 - the audit never breaks the call
            logger.warning(
                f"agent_session: a login's audit event failed ({type(exc).__name__})"
            )

    def _activity(self, event_type: str, login: Login) -> None:
        """One entry of the caller's activity log: metadata only."""
        try:
            self._record(
                event_type,
                {"login_id": login.id, "kind": login.kind, "name": login.name},
            )
        except Exception as exc:  # noqa: BLE001 - the log never breaks the call
            logger.warning(
                f"agent_session: a login's activity entry failed ({type(exc).__name__})"
            )
