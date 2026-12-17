"""The provider's domain: users, groups, clients, sign-in codes, sessions, and the
tokens its OIDC endpoints keep.

Synchronous on purpose (authlib is): the HTTP layer calls it from worker
threads. Everything that must change together is one document, changed with
compare-and-set, so replicas of the module and parallel requests agree.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import re
import secrets
import time
import unicodedata
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from uuid import uuid4

from naas_abi_idp import pages
from naas_abi_idp.configuration import (
    GRANT_TYPES,
    ClientConfiguration,
    IdPConfiguration,
    check_redirect_uri,
)
from naas_abi_idp.keys import LEGACY_CODE_KID, KeyRing
from naas_abi_idp.limits import RateLimiter
from naas_abi_idp.models import (
    AUTH_REQUESTS,
    CHALLENGES,
    CLIENTS,
    CODES,
    COLLECTIONS,
    DEVICES,
    GROUPS,
    REFRESH_TOKENS,
    SESSIONS,
    USERS,
    AuthorizationCode,
    Client,
    Group,
    RefreshToken,
    User,
)
from naas_abi_idp.ports import (
    Conflict,
    Doc,
    DocumentStore,
    InvalidArgument,
    InvalidCode,
    Mail,
    Mailer,
    NotFound,
    RateLimited,
    SecretStore,
)
from naas_abi_idp.secrets_hash import (
    code_digest,
    equal,
    hash_client_secret,
    hash_secret,
    is_legacy_client_hash,
    new_token,
    token_id,
    verify_client_secret,
    verify_secret,
)

log = logging.getLogger(__name__)

# A dot-atom local part (RFC 5322 atext, less the quote and the backtick): no
# quoted strings, comments, brackets or colons.
_LOCAL = re.compile(r"^[a-z0-9!#$%&*+/=?^_{|}~-]+(\.[a-z0-9!#$%&*+/=?^_{|}~-]+)*$")
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_TLD = re.compile(r"^(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$")
GROUP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:-]{0,63}$")
# A hash that nothing matches, checked when the user is unknown: the time a
# password sign-in takes does not tell whether the address is registered.
_DUMMY_HASH = hash_secret(secrets.token_urlsafe(16))
_ATTEMPTS = 8
# Live codes kept per address, every sign-in together. Past it, the codes of
# browsers the address does not know go first.
_MAX_LIVE_CODES = 64
# Addresses a browser stays known to (the newest).
_MAX_DEVICE_ADDRESSES = 10


def normalize_email(value: str) -> str:
    """One stored form of an address, or ``InvalidArgument``: a plain addr-spec
    with an ASCII dot-atom local part and a DNS domain, lowercased, the domain
    in its IDNA ASCII form (``xn--``), so a look-alike Unicode domain is never
    shown as the name it imitates. No control, format (zero-width) or space
    characters, comments, quoted strings, domain literals or ``:``."""
    if value is not None and not isinstance(value, str):
        raise InvalidArgument("An email address is a string")
    refused = InvalidArgument("Enter a valid email address")
    email = (value or "").strip()
    if not email or len(email) > 320:
        raise refused
    if any(unicodedata.category(ch)[0] in "CZ" for ch in email):
        raise refused
    local, at, domain = email.rpartition("@")
    local, domain = local.lower(), domain.lower()
    if not at or not local.isascii() or len(local) > 64 or not _LOCAL.match(local):
        raise refused
    try:
        if domain.isascii():
            domain.encode("ascii").decode("idna")  # an xn-- label must decode
        else:
            domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        raise refused from None
    labels = domain.split(".")
    if (
        len(labels) < 2
        or len(domain) > 253
        or not all(_LABEL.match(label) for label in labels)
        or not _TLD.match(labels[-1])
    ):
        raise refused
    email = f"{local}@{domain}"
    if len(email) > 254:
        raise refused
    return email


def client_key(client: str | None) -> str:
    """Who a per-client budget counts: an IP address as is, an IPv6 address by
    its /64 (one subscriber's prefix: a fresh address in it is no fresh client),
    an IPv4-mapped IPv6 address as its IPv4. Anything else (a caller's principal,
    ``principal:<id>``) as is; none is ``-``."""
    if not client:
        return "-"
    try:
        address = ipaddress.ip_address(client)
    except ValueError:
        return client
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        try:
            return str(ipaddress.IPv6Network((address, 64), strict=False))
        except ValueError:
            return str(address)
    return str(address)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


@dataclass(frozen=True)
class Session:
    id: str
    user_id: str
    auth_time: int
    amr: tuple[str, ...]
    expires_at: float


class IdPService:
    def __init__(
        self,
        store: DocumentStore,
        secrets_: SecretStore,
        mailer: Mailer,
        configuration: IdPConfiguration,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.mailer = mailer
        self.configuration = configuration
        self.clock = clock
        self.keys = KeyRing(
            store,
            secrets_,
            rotation_days=configuration.key_rotation_days,
            code_rotation_days=configuration.code_key_rotation_days,
            code_ttl_seconds=configuration.code_ttl_seconds,
            clock=clock,
        )
        self.limits = RateLimiter(store, configuration.rate_limit_window_seconds, clock)
        self._mail_pool = ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="idp-mail"
        )
        self._mail_pending: set[Future[None]] = set()
        for spec in COLLECTIONS:
            store.ensure(spec)

    # =========================================================================
    # Users
    # =========================================================================

    def create_user(
        self,
        email: str,
        *,
        name: str | None = None,
        groups: Iterable[str] = (),
        password: str | None = None,
        disabled: bool = False,
    ) -> User:
        if name is not None and not isinstance(name, str):
            raise InvalidArgument("name is a string")
        email = normalize_email(email)
        group_ids = [self._group(g).id for g in dict.fromkeys(groups)]
        user = User(
            id=_id("u"),
            email=email,
            name=(name or _name_of(email)).strip()[:128],
            created_at=self.clock(),
            disabled=disabled,
            groups=group_ids,
            password_hash=hash_secret(_password(password)) if password else None,
        )
        try:
            created = self.store.create(USERS, user.id, user.to_doc())
        except Conflict:
            raise Conflict(f"{email} is already registered") from None
        assert created is not None
        return user

    def get_user(self, user_id: str) -> User:
        doc = self.store.get(USERS, user_id)
        if doc is None:
            raise NotFound(f"User {user_id} not found")
        return User.from_doc(doc.data)

    def find_user(self, email: str) -> User | None:
        try:
            email = normalize_email(email)
        except InvalidArgument:
            return None
        page = self.store.find(USERS, {"email": email}, limit=1)
        return User.from_doc(page.items[0].data) if page.items else None

    def migrate_emails(self) -> tuple[int, int]:
        """Rewrite stored addresses to the form ``normalize_email`` gives now,
        so a user an older release stored (``bob@exämple.com``) is found as
        ``bob@xn--exmple-cua.com``. A stored address the rules refuse, or whose
        new form another user holds, is left as it is and logged (the user's id
        and a tag of the address, never the address) for an admin to fix.
        Returns ``(rewritten, left)``. Run at start; idempotent."""
        rewritten = left = 0
        after = None
        while True:
            page = self.store.find(USERS, limit=200, after=after)
            for doc in page.items:
                stored = doc.data.get("email", "")
                try:
                    wanted = normalize_email(stored)
                except InvalidArgument:
                    left += 1
                    log.warning(
                        "User %s: stored address %s is not a valid address any "
                        "more; it cannot sign in until an admin changes it",
                        doc.id,
                        _address_tag(str(stored)),
                    )
                    continue
                if wanted == stored:
                    continue
                try:
                    self._update_user(
                        doc.id, lambda u, email=wanted: _set(u, "email", email)
                    )
                    rewritten += 1
                except Conflict:
                    left += 1
                    log.warning(
                        "User %s: stored address %s has the form %s, which another "
                        "user holds; left as it is for an admin to merge",
                        doc.id,
                        _address_tag(str(stored)),
                        _address_tag(wanted),
                    )
            after = page.cursor
            if after is None:
                break
        if rewritten:
            log.info("Rewrote %d stored addresses to their current form", rewritten)
        return rewritten, left

    def list_users(
        self, *, limit: int = 100, after: str | None = None
    ) -> tuple[list[User], str | None]:
        page = self.store.find(USERS, limit=_limit(limit), after=after)
        return [User.from_doc(d.data) for d in page.items], page.cursor

    def update_user(
        self,
        user_id: str,
        *,
        name: str | None = None,
        email: str | None = None,
        password: str | None = None,
    ) -> User:
        for field, value in (("name", name), ("email", email), ("password", password)):
            if value is not None and not isinstance(value, str):
                raise InvalidArgument(f"{field} is a string")
        credentials_changed = False

        def change(user: User) -> User:
            nonlocal credentials_changed
            credentials_changed = False  # the closure may run again on a retry
            if name is not None:
                user.name = name.strip()[:128]
            if email is not None:
                new_email = normalize_email(email)
                if new_email != user.email:
                    credentials_changed = True
                    # The new address is proved by its own code, not the old one's.
                    user.email_verified_at = None
                user.email = new_email
            if password is not None:
                user.password_hash = hash_secret(_password(password))
                credentials_changed = True
            return user

        updated = self._update_user(user_id, change)
        if credentials_changed:
            # A new password or email is how a compromised account is taken
            # back: what was signed in with the old ones must not stay signed in.
            self._end_user_sessions(user_id)
            self._revoke_user_refresh_tokens(user_id)
        return updated

    def set_disabled(self, user_id: str, disabled: bool) -> User:
        """Disabling ends the user's sessions at once; their refresh tokens stop
        working with the next use, and the ten-minute tokens run out."""
        user = self._update_user(user_id, lambda u: _set(u, "disabled", disabled))
        if disabled:
            self._end_user_sessions(user_id)
            self._revoke_user_refresh_tokens(user_id)
        return user

    def delete_user(self, user_id: str) -> None:
        """Delete the user: their sessions end, their refresh tokens are revoked and
        the codes mailed to their address are dropped first, so nothing they signed
        in with, or were about to, outlives the account (codes are kept per
        address: one left would open the account the address gets next). A pending
        authorization request holds no address and opens nothing without a code.
        The address is free again afterwards (a new invitation makes a new user,
        another id)."""
        doc = self.store.get(USERS, user_id)
        if doc is None:
            raise NotFound(f"User {user_id} not found")
        self._end_user_sessions(user_id)
        self._revoke_user_refresh_tokens(user_id)
        self.store.delete(CHALLENGES, _challenge_id(User.from_doc(doc.data).email))
        self.store.delete(USERS, user_id)

    def _update_user(self, user_id: str, change: Callable[[User], User]) -> User:
        for _ in range(_ATTEMPTS):
            doc = self.store.get(USERS, user_id)
            if doc is None:
                raise NotFound(f"User {user_id} not found")
            updated = change(User.from_doc(doc.data))
            try:
                written = self.store.replace(doc, USERS, updated.to_doc())
            except Conflict:
                raise Conflict("That email is already registered") from None
            if written is not None:
                return updated
        raise Conflict("The user is changing: try again")

    # =========================================================================
    # Groups
    # =========================================================================

    def create_group(self, name: str, description: str = "") -> Group:
        if not isinstance(name, str) or not isinstance(description, str):
            raise InvalidArgument("A group's name and description are strings")
        name = name.strip()
        if not GROUP_NAME.match(name):
            raise InvalidArgument(
                "A group name is 1 to 64 letters, digits, space . _ : -"
            )
        group = Group(_id("g"), name, self.clock(), description[:256])
        try:
            self.store.create(GROUPS, group.id, group.to_doc())
        except Conflict:
            raise Conflict(f"Group {name} exists") from None
        return group

    def list_groups(
        self, *, limit: int = 100, after: str | None = None
    ) -> tuple[list[Group], str | None]:
        page = self.store.find(GROUPS, limit=_limit(limit), after=after)
        return [Group.from_doc(d.data) for d in page.items], page.cursor

    def delete_group(self, group: str) -> None:
        found = self._group(group)
        after = None
        while True:
            page = self.store.find(USERS, limit=200, after=after)
            for doc in page.items:
                if found.id in doc.data["groups"]:
                    self._update_user(
                        doc.id,
                        lambda u: _set(
                            u, "groups", [g for g in u.groups if g != found.id]
                        ),
                    )
            after = page.cursor
            if after is None:
                break
        self.store.delete(GROUPS, found.id)

    def add_member(self, group: str, user_id: str) -> User:
        found = self._group(group)
        return self._update_user(
            user_id,
            lambda u: (
                u if found.id in u.groups else _set(u, "groups", [*u.groups, found.id])
            ),
        )

    def remove_member(self, group: str, user_id: str) -> User:
        found = self._group(group)
        return self._update_user(
            user_id, lambda u: _set(u, "groups", [g for g in u.groups if g != found.id])
        )

    def group_names(self, user: User) -> list[str]:
        """The names the groups claim lists: a name stays as long as its group."""
        names = []
        for group_id in user.groups:
            doc = self.store.get(GROUPS, group_id)
            if doc is not None:
                names.append(doc.data["name"])
        return sorted(names)

    def _group(self, ref: str) -> Group:
        """A group by id or by name."""
        doc = self.store.get(GROUPS, ref)
        if doc is None:
            page = self.store.find(GROUPS, {"name": ref}, limit=1)
            doc = page.items[0] if page.items else None
        if doc is None:
            raise NotFound(f"Group {ref} not found")
        return Group.from_doc(doc.data)

    # =========================================================================
    # Clients
    # =========================================================================

    def seed_clients(self, configured: Iterable[ClientConfiguration]) -> None:
        """Make the stored clients named by the configuration match it."""
        for wanted in configured:
            doc = self.store.get(CLIENTS, wanted.client_id)
            if doc is not None and doc.data.get("source") != "config":
                log.warning(
                    "Client %s was created through the admin API: the configuration "
                    "does not replace it",
                    wanted.client_id,
                )
                continue
            existing = Client.from_doc(doc.data) if doc is not None else None
            secret_hash = existing.secret_hash if existing else None
            if wanted.secret is None:
                secret_hash = None
            elif (
                secret_hash is None
                or is_legacy_client_hash(secret_hash)
                or not verify_client_secret(wanted.secret, secret_hash)
            ):
                secret_hash = hash_client_secret(wanted.secret)
            client = Client(
                client_id=wanted.client_id,
                name=wanted.name or wanted.client_id,
                created_at=existing.created_at if existing else self.clock(),
                redirect_uris=list(wanted.redirect_uris),
                grant_types=list(wanted.grant_types),
                scopes=list(wanted.scopes),
                secret_hash=secret_hash,
                # What an admin disabled stays disabled across restarts.
                disabled=existing.disabled if existing else False,
                source="config",
                post_logout_redirect_uris=list(wanted.post_logout_redirect_uris),
            )
            if doc is None:
                self.store.create(CLIENTS, client.client_id, client.to_doc())
            elif doc.data != client.to_doc():
                self.store.replace(doc, CLIENTS, client.to_doc())

    def create_client(
        self,
        name: str,
        *,
        redirect_uris: Iterable[str] = (),
        grant_types: Iterable[str] = ("client_credentials",),
        scopes: Iterable[str] = (),
        confidential: bool = True,
        post_logout_redirect_uris: Iterable[str] = (),
    ) -> tuple[Client, str | None]:
        """A client for a service account (or a relying party). Its secret is
        returned once and never stored in clear."""
        if not isinstance(name, str):
            raise InvalidArgument("name is a string")
        grants = list(dict.fromkeys(grant_types))
        if not grants or set(grants) - set(GRANT_TYPES):
            raise InvalidArgument(f"grant_types are among {', '.join(GRANT_TYPES)}")
        uris = list(redirect_uris)
        if "authorization_code" in grants and not uris:
            raise InvalidArgument("authorization_code needs redirect_uris")
        if "client_credentials" in grants and not confidential:
            raise InvalidArgument("client_credentials needs a confidential client")
        after_logout = list(post_logout_redirect_uris)
        for uri in [*uris, *after_logout]:
            _check_redirect_uri(uri)
        secret = new_token(32) if confidential else None
        client = Client(
            client_id=f"c_{secrets.token_hex(10)}",
            name=(name or "").strip()[:128] or "client",
            created_at=self.clock(),
            redirect_uris=uris,
            grant_types=grants,
            scopes=list(dict.fromkeys(scopes)),
            secret_hash=hash_client_secret(secret) if secret else None,
            post_logout_redirect_uris=after_logout,
        )
        self.store.create(CLIENTS, client.client_id, client.to_doc())
        return client, secret

    def upgrade_client_secret(self, client_id: str, secret: str) -> None:
        """Keep a client's secret under the hash of this release once it was
        shown: an older release kept it with scrypt, which every ``/token`` call
        would pay before anyone is authenticated."""
        for _ in range(_ATTEMPTS):
            doc = self.store.get(CLIENTS, client_id)
            if doc is None:
                return
            client = Client.from_doc(doc.data)
            if not is_legacy_client_hash(client.secret_hash) or not (
                client.secret_hash and verify_client_secret(secret, client.secret_hash)
            ):
                return
            client.secret_hash = hash_client_secret(secret)
            if self.store.replace(doc, CLIENTS, client.to_doc()) is not None:
                return

    # =========================================================================
    # Budgets of the public endpoints
    # =========================================================================

    def start_authorization(self, client_ip: str | None) -> None:
        """Count a sign-in that ``/authorize`` saves for ``client_ip``:
        ``RateLimited`` past ``rate_limit_authorize`` per window."""
        self.limits.consume(
            f"authorize:{client_key(client_ip)}",
            self.configuration.rate_limit_authorize,
        )

    def check_client_authentication(self, client_ip: str | None) -> None:
        """``RateLimited`` once ``client_ip`` failed client authentication
        ``rate_limit_client_auth_failures`` times in the window."""
        self.limits.check(
            f"client-auth:{client_key(client_ip)}",
            self.configuration.rate_limit_client_auth_failures,
        )

    def client_authentication_failed(self, client_ip: str | None) -> None:
        try:
            self.limits.consume(
                f"client-auth:{client_key(client_ip)}",
                self.configuration.rate_limit_client_auth_failures,
            )
        except RateLimited:
            pass

    def lift_limits(self, user_id: str) -> User:
        """An admin's remedy for a flooded address: its own budgets (mails to
        it, password guesses, the slow-down) start again. Per-client budgets
        stay, so whoever flooded it is still bounded."""
        user = self.get_user(user_id)
        for key in ("send", "send-day", "failures", "verify"):
            self.limits.reset(f"{key}:{user.email}")
        return user

    # =========================================================================
    # Known browsers
    # =========================================================================

    def remember_device(self, device: str | None, email: str) -> str:
        """The browser ``device`` (its cookie, or None) signed in as ``email``:
        it is known to the address from now on (``device_days``). Returns the
        cookie to keep: ``device`` itself, or a new one."""
        tag = _challenge_id(normalize_email(email))
        now = self.clock()
        expires = now + self.configuration.device_days * 86400
        if device:
            id = token_id(device)
            for _ in range(_ATTEMPTS):
                doc = self.store.get(DEVICES, id)
                if doc is None or doc.data["expires_at"] <= now:
                    break
                tags = [t for t in doc.data["addresses"] if t != tag] + [tag]
                data = {
                    "addresses": tags[-_MAX_DEVICE_ADDRESSES:],
                    "expires_at": expires,
                }
                if self.store.replace(doc, DEVICES, data) is not None:
                    return device
        cookie = new_token(32)
        self.store.create(
            DEVICES, token_id(cookie), {"addresses": [tag], "expires_at": expires}
        )
        return cookie

    def known_device(self, device: str | None, email: str) -> bool:
        """Whether the browser ``device`` signed in as ``email`` before. Such a
        browser is never refused by the budgets every browser of the address
        shares, so nobody else's requests lock its owner out."""
        if not device:
            return False
        try:
            tag = _challenge_id(normalize_email(email))
        except InvalidArgument:
            return False
        doc = self.store.get(DEVICES, token_id(device))
        return (
            doc is not None
            and doc.data["expires_at"] > self.clock()
            and tag in doc.data["addresses"]
        )

    def get_client(self, client_id: str) -> Client | None:
        doc = self.store.get(CLIENTS, client_id) if client_id else None
        return Client.from_doc(doc.data) if doc is not None else None

    def list_clients(
        self, *, limit: int = 100, after: str | None = None
    ) -> tuple[list[Client], str | None]:
        page = self.store.find(CLIENTS, limit=_limit(limit), after=after)
        return [Client.from_doc(d.data) for d in page.items], page.cursor

    def set_client_disabled(self, client_id: str, disabled: bool) -> Client:
        for _ in range(_ATTEMPTS):
            doc = self.store.get(CLIENTS, client_id)
            if doc is None:
                raise NotFound(f"Client {client_id} not found")
            client = Client.from_doc(doc.data)
            client.disabled = disabled
            if self.store.replace(doc, CLIENTS, client.to_doc()) is not None:
                return client
        raise Conflict("The client is changing: try again")

    # =========================================================================
    # Sign-in codes (and passwords)
    # =========================================================================

    def request_code(
        self,
        email: str,
        client_ip: str | None,
        requester: str | None = None,
        *,
        device: str | None = None,
    ) -> bool:
        """Email a sign-in code to a registered address (or to any address, when
        sign-up is on: the user is made once the code is verified). Whether
        anything was sent is for the caller to log, never to show.

        The answer does not tell registered addresses apart, in content, budget
        or time: the same work is done for every address (a code kept, the same
        counters), and the mail itself leaves in the background
        (``background_mail``), so how long sending takes is not in the answer.

        Raises ``RateLimited`` past the budgets of the client (``client_ip``, by
        ``client_key``) for the address, and of the address. The address's own
        budgets (``rate_limit_email_sends_per_address`` per window and
        ``..._per_day``) bound the mail a mailbox gets from strangers; they never
        refuse ``device``, a browser that signed in as the address before.

        The code belongs to ``requester`` (the pending sign-in that asked for it,
        in the web flow): only that sign-in's guesses reach it.
        """
        email = normalize_email(email)
        config = self.configuration
        client = client_key(client_ip)
        known = self.known_device(device, email)
        self.limits.consume(f"send:{email}:{client}", config.rate_limit_email_sends)
        self.limits.consume(
            f"send-long:{email}:{client}",
            config.rate_limit_email_sends_per_window,
            config.failure_window_seconds,
        )
        self.limits.consume(f"ip-send:{client}", config.rate_limit_ip_sends)
        if not known:
            self.limits.consume(
                f"send:{email}", config.rate_limit_email_sends_per_address
            )
            self.limits.consume(
                f"send-day:{email}",
                config.rate_limit_email_sends_per_address_per_day,
                config.failure_window_seconds,
            )
        user = self.find_user(email)
        kid, key = self.keys.code_key()
        code = f"{secrets.randbelow(10**config.code_length):0{config.code_length}d}"
        digest = code_digest(key, email, code)
        branding = config.branding_for(email)
        mail = Mail(
            to=email,
            subject=pages.code_subject(branding),
            text=pages.code_text(branding, code, config.code_ttl_seconds // 60),
            html=pages.code_html(branding, code, config.code_ttl_seconds // 60),
            from_email=config.from_email,
            from_name=config.from_name or branding.app_name,
        )
        # Kept for every address: what the store sees does not depend on it.
        self._add_code(email, digest, kid, _requester(requester), known)
        if (user is None and not config.signup_enabled) or (
            user is not None and user.disabled
        ):
            return False
        self._deliver(mail, email, digest)
        return True

    def _deliver(self, mail: Mail, email: str, digest: str) -> None:
        """Send the code's mail. A code nobody received guards nothing: when the
        mail fails, the code is dropped (raised in the caller's thread, or logged
        when the mail leaves in the background)."""

        def send() -> None:
            try:
                self.mailer.send(mail)
            except Exception:
                self._drop_code(email, digest)
                raise

        if not self.configuration.background_mail:
            send()
            return

        def background() -> None:
            try:
                send()
            except Exception:
                log.exception("Could not send a sign-in code")

        future = self._mail_pool.submit(background)
        self._mail_pending.add(future)
        future.add_done_callback(self._mail_pending.discard)

    def flush_mail(self, timeout: float = 10.0) -> None:
        """Wait for the mail still leaving (tests, and a clean stop)."""
        wait(list(self._mail_pending), timeout=timeout)

    def verify_code(
        self,
        email: str,
        code: str,
        client_ip: str | None,
        requester: str | None = None,
        *,
        device: str | None = None,
    ) -> User:
        """The user a sign-in code opens. A guess reaches only the codes mailed
        for ``requester`` (the sign-in that asked for them), and each code takes
        ``max_attempts`` guesses before it is void, counted before the guess is
        judged, so parallel guesses spend one budget. The client's own daily
        budget for the address bounds it further; failures from other clients
        never refuse this one, and never slow down ``device``, a browser that
        signed in as the address before.

        Every guess does the same work whether the address is registered or not.
        With sign-up on, an unregistered address becomes a user here, once its
        code proved it. A code sign-in proves the address (``email_verified_at``)."""
        config = self.configuration
        try:
            email = normalize_email(email)
        except InvalidArgument:
            raise InvalidCode() from None
        digits = "".join(ch for ch in (code or "") if ch.isdigit())
        client = client_key(client_ip)
        known = self.known_device(device, email)
        tries = self._count_attempt(email, client, known)
        user = self.find_user(email)
        matched = len(digits) == config.code_length and self._judge_code(
            email, _requester(requester), digits, tries
        )
        if not matched:
            raise InvalidCode()
        if user is None and config.signup_enabled:
            try:
                user = self.create_user(email)
            except Conflict:
                user = self.find_user(email)
        if user is None or user.disabled:
            raise InvalidCode()
        self._signed_in(email, client)
        return self._mark_signed_in(user, email, verified=True)

    def verify_password(
        self,
        email: str,
        password: str,
        client_ip: str | None,
        *,
        device: str | None = None,
    ) -> User:
        config = self.configuration
        if not config.password_login_enabled:
            raise InvalidCode()
        try:
            email = normalize_email(email)
        except InvalidArgument:
            raise InvalidCode() from None
        client = client_key(client_ip)
        known = self.known_device(device, email)
        # A password has no code to void: guesses at it are bounded for the
        # address as a whole (every client together, but a browser that signed
        # in as it before), in each short window, as well as per client.
        if not known:
            self.limits.consume(f"verify:{email}", config.max_attempts)
        self.limits.consume(f"verify:{email}:{client}", config.max_attempts)
        self._count_attempt(email, client, known)
        user = self.find_user(email)
        stored = user.password_hash if user and user.password_hash else _DUMMY_HASH
        ok = verify_secret(password or "", stored)
        if not ok or user is None or user.disabled or user.password_hash is None:
            raise InvalidCode()
        self.limits.reset(f"verify:{email}")
        self.limits.reset(f"verify:{email}:{client}")
        self._signed_in(email, client)
        # A password proves the person, not that the address is theirs.
        return self._mark_signed_in(user, email, verified=False)

    def _count_attempt(self, email: str, client: str, known: bool) -> int:
        """Count a sign-in attempt before it is judged: against this client's
        daily budget for the address (``RateLimited`` past it, for this client
        only), the address's daily total and the client's own budget. Returns
        how many guesses a code takes now: ``max_attempts``, or one once the
        address's total is spent (never for a ``known`` browser, whose attempts
        that total does not count). The same for every address, registered or
        not."""
        config = self.configuration
        window = config.failure_window_seconds
        left = self.limits.consume(
            f"failures:{email}:{client}", config.max_failures, window
        )
        if left == 0:
            log.warning(
                "Sign-in refused for address %s from one client: %d attempts "
                "without a sign-in within %d s",
                _address_tag(email),
                config.max_failures,
                window,
            )
        tries = config.max_attempts
        if not known:
            try:
                if (
                    self.limits.consume(
                        f"failures:{email}",
                        config.max_failures_per_address,
                        window,
                        busy_allows=True,
                    )
                    == 0
                ):
                    log.warning(
                        "Sign-in slowed for address %s: %d attempts without a "
                        "sign-in within %d s; each code now takes one guess",
                        _address_tag(email),
                        config.max_failures_per_address,
                        window,
                    )
            except RateLimited:
                tries = 1
        self.limits.consume(f"verify-ip:{client}", config.rate_limit_ip_attempts)
        return tries

    def _signed_in(self, email: str, client: str) -> None:
        """A sign-in clears the address's budgets and gives the client its try back."""
        self.limits.reset(f"failures:{email}:{client}")
        self.limits.reset(f"failures:{email}")
        self.limits.reset(f"send-long:{email}:{client}")
        self.limits.refund(f"verify-ip:{client}")

    def _mark_signed_in(self, user: User, email: str, *, verified: bool) -> User:
        """Record the sign-in on the user: its time, and with a code, that the
        address it was mailed to is proved."""
        now = self.clock()

        def change(u: User) -> User:
            u.last_login_at = now
            if verified and u.email == email:
                u.email_verified_at = now
            return u

        try:
            return self._update_user(user.id, change)
        except Exception:  # a login time is not worth a failed sign-in
            log.debug("Could not record the sign-in of %s", user.id, exc_info=True)
            return user

    def _add_code(
        self, email: str, digest: str, kid: str, by: str, known: bool
    ) -> None:
        id, now = _challenge_id(email), self.clock()
        config = self.configuration
        for _ in range(_ATTEMPTS):
            doc = self.store.get(CHALLENGES, id)
            live = [c for c in (doc.data["codes"] if doc else []) if c["exp"] > now]
            mine = [c for c in live if c.get("by", "") == by]
            others = [c for c in live if c.get("by", "") != by]
            mine = (
                mine[-(config.max_active_codes - 1) :]
                if config.max_active_codes > 1
                else []
            )
            mine.append(
                {
                    "h": digest,
                    "k": kid,
                    "exp": now + config.code_ttl_seconds,
                    "by": by,
                    "tries": 0,
                    "known": known,
                }
            )
            data = {"email": email, "codes": _bounded(others + mine)}
            written = (
                self.store.replace(doc, CHALLENGES, data)
                if doc is not None
                else self.store.create(CHALLENGES, id, data)
            )
            if written is not None:
                return
        raise Conflict("Sign-in is busy: try again")

    def _drop_code(self, email: str, digest: str) -> None:
        id = _challenge_id(email)
        for _ in range(_ATTEMPTS):
            doc = self.store.get(CHALLENGES, id)
            if doc is None:
                return
            codes = [c for c in doc.data["codes"] if c["h"] != digest]
            if self.store.replace(doc, CHALLENGES, {**doc.data, "codes": codes}):
                return

    def _judge_code(self, email: str, by: str, digits: str, tries: int) -> bool:
        """Spend one guess on each live code of ``by``, then judge it (under the
        key the code names). A code takes ``tries`` guesses; the one that spends
        them voids it. A match spends the whole challenge, so a code opens once
        and every other with it."""
        id = _challenge_id(email)
        digests: dict[str, str | None] = {}

        def digest_under(kid: str) -> str | None:
            if kid not in digests:
                key = self.keys.code_key_by_id(kid)
                digests[kid] = code_digest(key, email, digits) if key else None
            return digests[kid]

        for _ in range(_ATTEMPTS):
            now = self.clock()
            doc = self.store.get(CHALLENGES, id)
            if doc is None:
                return False
            live = [dict(c) for c in doc.data["codes"] if c["exp"] > now]
            matched = False
            for entry in live:  # no early exit: the time says nothing
                if entry.get("by", "") != by:
                    continue
                entry["tries"] = entry.get("tries", 0) + 1
                digest = digest_under(entry.get("k", LEGACY_CODE_KID))
                if (
                    entry["tries"] <= tries
                    and digest is not None
                    and equal(entry["h"], digest)
                ):
                    matched = True
            if matched:
                if self.store.delete(CHALLENGES, id, version=doc.version):
                    return True
                continue
            keep = [c for c in live if c.get("by", "") != by or c["tries"] < tries]
            if (
                self.store.replace(doc, CHALLENGES, {**doc.data, "codes": keep})
                is not None
            ):
                return False
        return False

    # =========================================================================
    # Browser sessions (the provider's own single sign-on)
    # =========================================================================

    def create_session(self, user: User, amr: Iterable[str]) -> tuple[str, Session]:
        cookie = new_token(32)
        now = self.clock()
        session = Session(
            id=token_id(cookie),
            user_id=user.id,
            auth_time=int(now),
            amr=tuple(amr),
            expires_at=now + self.configuration.session_hours * 3600,
        )
        self.store.create(
            SESSIONS,
            session.id,
            {
                "user_id": user.id,
                "auth_time": session.auth_time,
                "amr": list(session.amr),
                "created_at": now,
                "expires_at": session.expires_at,
            },
        )
        self._cap_sessions(user.id, keep=session.id)
        return cookie, session

    def _cap_sessions(self, user_id: str, *, keep: str) -> None:
        """At most ``max_sessions_per_user``: the oldest end first."""
        docs = self._session_docs(user_id)
        excess = len(docs) - self.configuration.max_sessions_per_user
        if excess <= 0:
            return
        docs.sort(
            key=lambda d: (
                d.id == keep,
                d.data.get("created_at", d.data["auth_time"]),
            )
        )
        for doc in docs[:excess]:
            self.store.delete(SESSIONS, doc.id)

    def _session_docs(self, user_id: str) -> list[Doc]:
        found: list[Doc] = []
        after, now = None, self.clock()
        while True:
            page = self.store.find(
                SESSIONS, {"user_id": user_id}, limit=200, after=after
            )
            found.extend(d for d in page.items if d.data["expires_at"] > now)
            after = page.cursor
            if after is None:
                return found

    def list_sessions(self, user_id: str) -> list[dict]:
        """The user's live provider sessions, oldest first: their id (the hash
        of the cookie, never the cookie), sign-in time, methods and expiry."""
        docs = sorted(
            self._session_docs(user_id),
            key=lambda d: d.data.get("created_at", d.data["auth_time"]),
        )
        return [
            {
                "id": d.id,
                "auth_time": d.data["auth_time"],
                "created_at": d.data.get("created_at", d.data["auth_time"]),
                "expires_at": d.data["expires_at"],
                "amr": list(d.data["amr"]),
            }
            for d in docs
        ]

    def end_user_session(self, user_id: str, session_id: str) -> None:
        """End one of the user's sessions (by its id); another user's is left."""
        doc = self.store.get(SESSIONS, session_id) if session_id else None
        if doc is not None and doc.data["user_id"] == user_id:
            self.store.delete(SESSIONS, doc.id)

    def end_user_sessions(self, user_id: str) -> None:
        self._end_user_sessions(user_id)

    def get_session(self, cookie: str | None) -> tuple[Session, User] | None:
        if not cookie:
            return None
        doc = self.store.get(SESSIONS, token_id(cookie))
        if doc is None:
            return None
        if doc.data["expires_at"] <= self.clock():
            self.store.delete(SESSIONS, doc.id)
            return None
        try:
            user = self.get_user(doc.data["user_id"])
        except NotFound:
            return None
        if user.disabled:
            return None
        return (
            Session(
                doc.id,
                user.id,
                int(doc.data["auth_time"]),
                tuple(doc.data["amr"]),
                doc.data["expires_at"],
            ),
            user,
        )

    def end_session(self, cookie: str | None) -> None:
        if cookie:
            self.store.delete(SESSIONS, token_id(cookie))

    def _end_user_sessions(self, user_id: str) -> None:
        after = None
        while True:
            page = self.store.find(
                SESSIONS, {"user_id": user_id}, limit=200, after=after
            )
            for doc in page.items:
                self.store.delete(SESSIONS, doc.id)
            after = page.cursor
            if after is None:
                return

    # =========================================================================
    # Authorization requests, codes and refresh tokens
    # =========================================================================

    def save_auth_request(self, params: dict[str, str]) -> tuple[str, str]:
        """A request waiting for the user to sign in: ``(id, csrf token)``."""
        rid, csrf = new_token(32), new_token(24)
        self.store.create(
            AUTH_REQUESTS,
            token_id(rid),
            {
                "params": params,
                "csrf": csrf,
                "expires_at": self.clock()
                + self.configuration.authorization_request_seconds,
            },
        )
        return rid, csrf

    def get_auth_request(self, rid: str | None) -> tuple[dict[str, str], str] | None:
        if not rid:
            return None
        doc = self.store.get(AUTH_REQUESTS, token_id(rid))
        if doc is None:
            return None
        if doc.data["expires_at"] <= self.clock():
            self.store.delete(AUTH_REQUESTS, doc.id)
            return None
        return dict(doc.data["params"]), doc.data["csrf"]

    def drop_auth_request(self, rid: str | None) -> None:
        if rid:
            self.store.delete(AUTH_REQUESTS, token_id(rid))

    def save_code(self, code: str, record: AuthorizationCode) -> None:
        record.id = token_id(code)
        self.store.create(CODES, record.id, record.to_doc())

    def consume_code(self, code: str) -> AuthorizationCode | None:
        """The authorization code, once. A second use finds it spent: everything
        issued from it is revoked (RFC 6749 §4.1.2) and nothing is returned."""
        id = token_id(code)
        for _ in range(_ATTEMPTS):
            doc = self.store.get(CODES, id)
            if doc is None:
                return None
            record = AuthorizationCode.from_doc(doc.data)
            if record.used:
                self._revoke_code_tokens(id)
                return None
            if record.is_expired(self.clock()):
                return None
            record.used = True
            if self.store.replace(doc, CODES, record.to_doc()) is not None:
                record.used = False
                return record
        return None

    def issue_refresh_token(
        self,
        client_id: str,
        user_id: str,
        scope: str,
        *,
        token: str | None = None,
        family: str | None = None,
        code_id: str | None = None,
        family_created_at: float | None = None,
        auth_time: int | None = None,
        amr: Iterable[str] = (),
    ) -> str:
        """Keep a refresh token (a new one unless ``token`` is given: the OIDC
        server generates the string, then asks to keep it). It lives
        ``refresh_token_days``, and never past ``refresh_token_max_days`` after
        its family began (``family_created_at``, the sign-in): rotations do not
        extend a sign-in for ever."""
        token = token or new_token(32)
        config = self.configuration
        now = self.clock()
        began = now if family_created_at is None else family_created_at
        record = RefreshToken(
            id=token_id(token),
            family=family or _id("f"),
            client_id=client_id,
            user_id=user_id,
            scope=scope,
            created_at=now,
            expires_at=min(
                now + config.refresh_token_days * 86400,
                began + config.refresh_token_max_days * 86400,
            ),
            code_id=code_id,
            family_created_at=began,
            auth_time=auth_time,
            amr=list(amr),
        )
        self.store.create(REFRESH_TOKENS, record.id, record.to_doc())
        return token

    def find_refresh_token(self, token: str) -> RefreshToken | None:
        """A live refresh token. A rotated one that comes back means a copy was
        stolen: its whole family is revoked, and nothing is returned."""
        doc = self.store.get(REFRESH_TOKENS, token_id(token))
        if doc is None:
            return None
        record = RefreshToken.from_doc(doc.data)
        if record.rotated:
            self._revoke_family(record.family)
            return None
        if record.revoked or record.expires_at <= self.clock():
            return None
        return record

    def rotate_refresh_token(
        self, old: RefreshToken, token: str | None = None
    ) -> str | None:
        """Retire ``old`` and keep its successor ``token``, or None when someone
        else got there first (two uses of one token: a replay). Without
        ``token`` (a refresh that asked for no new refresh token) ``old`` is
        retired all the same, and "" is returned: a used refresh token never
        works twice.

        The successor is kept first, then ``old`` is retired (compare-and-set):
        a write that fails leaves ``old`` live, so the client's next refresh with
        it works (#1789: retired first, a failed write of the successor left the
        client a spent token, which its retry presented as a replay, and the
        family was revoked). A successor whose retirement did not happen is
        discarded, so one token never has two."""
        for _ in range(_ATTEMPTS):
            doc = self.store.get(REFRESH_TOKENS, old.id)
            if doc is None:
                return None
            current = RefreshToken.from_doc(doc.data)
            if current.rotated or current.revoked:
                self._revoke_family(current.family)
                return None
            successor = None
            if token is not None:
                successor = self.issue_refresh_token(
                    old.client_id,
                    old.user_id,
                    old.scope,
                    token=token,
                    family=old.family,
                    code_id=old.code_id,
                    # An older release's record has no family start: the cap
                    # runs from its own creation (its last rotation), never later.
                    family_created_at=(
                        old.family_created_at
                        if old.family_created_at is not None
                        else old.created_at
                    ),
                    auth_time=old.auth_time,
                    amr=old.amr,
                )
            current.rotated = True
            try:
                retired = self.store.replace(doc, REFRESH_TOKENS, current.to_doc())
            except Exception:
                if successor is not None:
                    self._discard_refresh_token(successor)
                raise
            if retired is not None:
                return successor if successor is not None else ""
            if successor is not None:
                self._discard_refresh_token(successor)
        return None

    def _discard_refresh_token(self, token: str) -> None:
        """Delete a successor that never became live; a failure leaves it
        unknown to any client (its string was never answered), and it expires."""
        try:
            self.store.delete(REFRESH_TOKENS, token_id(token))
        except Exception:  # noqa: BLE001 - the rotation's own outcome is what counts
            log.warning("A refresh token that never became live was not deleted")

    def revoke_refresh_token(self, record: RefreshToken) -> None:
        """RFC 7009: the token and the grant it belongs to stop working."""
        self._revoke_family(record.family)

    def _revoke_family(self, family: str) -> None:
        self._revoke_where({"family": family})

    def _revoke_code_tokens(self, code_id: str) -> None:
        self._revoke_where({"code_id": code_id})

    def _revoke_user_refresh_tokens(self, user_id: str) -> None:
        self._revoke_where({"user_id": user_id})

    def _revoke_where(self, where: dict[str, str]) -> None:
        after = None
        while True:
            page = self.store.find(REFRESH_TOKENS, where, limit=200, after=after)
            for doc in page.items:
                for _ in range(_ATTEMPTS):
                    current = self.store.get(REFRESH_TOKENS, doc.id)
                    if current is None or current.data["revoked"]:
                        break
                    if self.store.replace(
                        current, REFRESH_TOKENS, {**current.data, "revoked": True}
                    ):
                        break
            after = page.cursor
            if after is None:
                return

    # =========================================================================
    # Housekeeping
    # =========================================================================

    def purge_expired(self) -> int:
        """Delete what has expired: challenges, requests, codes, sessions,
        refresh tokens, known browsers, counters, and the keys nothing needs any
        more (``KeyRing.purge``). Returns how many."""
        now, removed = self.clock(), self.limits.purge() + self.keys.purge()
        for collection, expired in (
            (CHALLENGES, lambda d: all(c["exp"] <= now for c in d["codes"])),
            (AUTH_REQUESTS, lambda d: d["expires_at"] <= now),
            (CODES, lambda d: d["expires_at"] + 3600 <= now),  # spent ones stay a while
            (SESSIONS, lambda d: d["expires_at"] <= now),
            (REFRESH_TOKENS, lambda d: d["expires_at"] <= now),
            (DEVICES, lambda d: d["expires_at"] <= now),
        ):
            after = None
            while True:
                page = self.store.find(collection, limit=200, after=after)
                for doc in page.items:
                    if expired(doc.data):
                        removed += self.store.delete(
                            collection, doc.id, version=doc.version
                        )
                after = page.cursor
                if after is None:
                    break
        return removed


def _address_tag(email: str) -> str:
    """A short, stable tag of an address for the logs: not the address."""
    return hashlib.sha256(email.encode()).hexdigest()[:12]


def _requester(requester: str | None) -> str:
    """A short tag of the pending sign-in a code belongs to (not the token)."""
    return hashlib.sha256((requester or "-").encode()).hexdigest()[:24]


def _challenge_id(email: str) -> str:
    return hashlib.sha256(email.encode()).hexdigest()


def _bounded(codes: list[dict]) -> list[dict]:
    """At most ``_MAX_LIVE_CODES`` codes, oldest first: past it the oldest
    codes of browsers the address does not know go, so a flood of strangers'
    sign-ins never evicts the code of a browser that signed in as it before."""
    excess = len(codes) - _MAX_LIVE_CODES
    if excess <= 0:
        return codes
    strangers = [i for i, c in enumerate(codes) if not c.get("known")][:excess]
    dropped = set(strangers)
    kept = [c for i, c in enumerate(codes) if i not in dropped]
    return kept[-_MAX_LIVE_CODES:]


def _name_of(email: str) -> str:
    local = email.split("@", 1)[0]
    return re.sub(r"[._+-]+", " ", local).strip().title() or email


def _password(value: str | None) -> str:
    if not isinstance(value, str) or len(value) < 10 or len(value) > 256:
        raise InvalidArgument("A password is 10 to 256 characters")
    return value


def _limit(value: int) -> int:
    return max(1, min(int(value), 500))


def _set(obj: User, field: str, value: object) -> User:
    setattr(obj, field, value)
    return obj


def _check_redirect_uri(uri: str) -> None:
    try:
        check_redirect_uri(uri)
    except ValueError as error:
        raise InvalidArgument(str(error)) from None
