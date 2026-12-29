"""The credential of a session's agent: the organisation's key, or one of its
owner's own logins. See ``AGENTS.md``, "The credential of a session".

* ``check_choice``: a start's or a resume's explicit ``credential``, in the
  caller's call, before anything is written (a refusal is an error of the
  call: a login of another user is not found).
* ``choose``: at each start of the agent (on the runner's thread, with the
  call context of the start, resume or prompt): the explicit choice, else the
  session's own credential, else the first entry of the owner's order that
  has room. A recorded login that is out moves the session to the next login
  of the order that has room, never to the organisation's key. A refusal is
  ``CredentialRefused``: the session's ``error`` event.
* ``choose(..., moving=True)``: ABI moves the session itself (its login is
  out, or its wait is over): only its owner's own logins, never the
  organisation's key (see ``AGENTS.md``, "The usage limit").

**The rules of a login.** A session's agent runs on a login only when all of
these hold: the session's owner is the login's owner; the call is the owner's
own, in person (``in_person``); the session's workspace offers
``agent_session_logins``; the login is ``ok``; the profile's program takes
that kind of login; the engine's ``CredentialDelivery`` gives logins
(``takes_logins``). Any other session runs on the organisation's key.

**A start that waited.** The engine makes it later, once a place is free, for
who asked for it. The code that kept it says who that was around its call
(``asked_by``, from ``who_asks``), and the rules are those of the call they
made: the owner in person, or a work agent's account (below). It never runs on
the organisation's key in place of a login that is gone since.

**What follows from a call of a session's agent.** An agent calls ABI with its
session key: that is never its owner in person. When its session runs on a
login of its owner, that owner asks for the starts that follow from the call
(``agent_asks``, ``follows``): they run on that login, or on the next one of
the owner that has room, never on the organisation's key in its place. The
session's own record says whose login it is: no request names a person or a
login. What follows from the call of an agent on the organisation's key is
asked for by nobody in person: it runs on that key.

**A work agent's session.** A coordinator, a thread's agent or a Master
starts for its person, through its own account acting on behalf of that
person (``agent_account``, ``on_behalf_of``): it runs on that person's own
login, never on the organisation's key, so each person's use of the model
shows on their own key. The session records that account (``started_by``),
so every start, resume or recovery of it follows this rule, whoever calls
(its owner in person too). With no login of the person that can run it (none,
none with room, logins not offered, an engine that gives no login), it is
refused, saying why (``AGENTS_LOGIN``). One whose program takes no personal
login at all is refused too (``AGENTS_NO_LOGIN``): no exception runs it on the
organisation's key.

This module imports no adapter.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    current_call_context,
    vouched_by_first_party,
)
from naas_abi_core.engine.nats_auth import AGENT_SESSION_AUDIENCE
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Clock,
    Profile,
    Session,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    KINDS,
    ORGANISATION,
    CredentialNotAvailableError,
    CredentialRefused,
    LimitSignal,
    Login,
    LoginNotFoundError,
    LoginNotInPersonError,
    LoginNotUsableError,
    LoginsNotOfferedError,
    LoginState,
    LoginToken,
)
from naas_abi_core.services.agent_session.LoginService import LoginService
from naas_abi_core.services.agent_session.ProfilePorts import LoginLaunch

# The service account of Nexus: its calls for a signed-in person are that
# person's own (a session cookie, or the person's own key).
NEXUS_ACCOUNT = "api"
# The audiences of tokens that act for a person without being that person
# (an agent's session key, a module's delegation).
DELEGATED_AUDIENCE = "abi:delegated:"
# The delegation a first party sends the kernel for the user it serves.
NEXUS_DELEGATION = "abi:delegated:agent"
# The longest credential a request may name (a login id or ``organisation``).
MAX_CREDENTIAL = 128

NOT_OFFERED = "Your own logins are not offered in this workspace"
# Why a work agent (a coordinator, a thread's agent, a Master) did not start.
AGENTS_LOGIN = (
    "A coordinator or a Master runs on its person's own login, never on the "
    "organisation's key."
)
# Why it does not run now, after ``AGENTS_LOGIN``: each says what is true of
# the person's logins, never that they have none when they have one.
AGENTS_KEY_ASKED = (
    "It was asked to run on the organisation's key: choose one of your logins, "
    "or none to run on the first of your order that has room."
)
AGENTS_NO_LOGIN_OF_KIND = (
    "You have no login of the kind its program takes ({kinds}): add one in "
    "Account › Logins."
)
AGENTS_LOGINS_UNUSABLE = (
    "Your logins of the kind its program takes cannot run it: {logins}. Paste "
    "the token again in Account › Logins."
)
AGENTS_NO_LOGIN = (
    "A coordinator or a Master runs on its person's own login, never on the "
    "organisation's key, and the program of profile {profile} ({program}) "
    "takes no personal login: choose a profile whose program takes one."
)
NO_ORGANISATION_KEY = (
    "This profile has no organisation key: choose one of your own logins"
)
# Why an agent has no key at all, and what its person does about it.
NO_KEY = "This agent has no key to run on: the organisation's key is not available. "
CONNECT_LOGIN = "Connect a login in Account › Logins, then start the agent again."
ASK_FOR_THE_KEY = (
    "Ask an administrator to set it: your own logins cannot run agents here."
)
# Why a start that waited, or one that an agent asked for, does not run
# (``AskedBy.logins``).
LOGIN_GONE = (
    "This start was asked for with a login of your own, and you have none now: "
    "add one in Account › Logins, or start it again to run it without one"
)


@dataclass(frozen=True)
class AskedBy:
    """Who asked for a start that the call at hand does not ask for in person:
    one that could not be made at once, or one that an agent's call caused.
    ``owner`` in person, or the work agent's ``account`` acting for them.
    ``logins``: the kinds of login that the owner had for it, when they asked
    in person. ``login``: the login that the session of the calling agent runs
    on (``SessionCredentials.agent_asks``): the start runs on it too."""

    owner: str
    logins: tuple[str, ...] = ()
    account: str | None = None
    account_name: str | None = None
    login: str | None = None


# In process only, as ``as_service_account``: no request carries it.
_asked: ContextVar[AskedBy | None] = ContextVar("agent_session_asked_by", default=None)
_follows: ContextVar[tuple[AskedBy, Principal] | None] = ContextVar(
    "agent_session_follows", default=None
)


@contextmanager
def asked_by(asked: AskedBy) -> Iterator[None]:
    """The start or the resume of the block was asked for by ``asked``, as
    ``SessionCredentials.who_asks`` read it then. For the code that kept that
    start since, around that one call."""
    token = _asked.set(asked)
    try:
        yield
    finally:
        _asked.reset(token)


@contextmanager
def follows(asked: AskedBy | None) -> Iterator[None]:
    """The starts and resumes that the block causes, at once or in the tasks it
    begins, are asked for by ``asked`` (``SessionCredentials.agent_asks``).
    Only those made for that person by the block's own actor, or by a first
    party for them (a landing's steps): a coordinator that the block wakes acts
    through its own account."""
    actor = current_call_context().principal
    token = _follows.set(None if asked is None else (asked, actor))
    try:
        yield
    finally:
        _follows.reset(token)


def asked_before() -> AskedBy | None:
    """Who asked for the one start or resume of ``asked_by``'s block."""
    return _asked.get()


def current_asked() -> AskedBy | None:
    """Who asks for a start or a resume made now (``asked_by``, else
    ``follows``); None: the call itself."""
    if (asked := _asked.get()) is not None:
        return asked
    if (following := _follows.get()) is None:
        return None
    asked, actor = following
    context = current_call_context()
    person, principal = context.user, context.principal
    if person is None or person.id != asked.owner:
        return None
    same = (principal.kind, principal.id) == (actor.kind, actor.id)
    return asked if same or vouched_by_first_party(context) else None


def in_person(context: CallContext, owner: str) -> bool:
    """Whether the call is ``owner``'s own, in person: the person's own
    session credential, or Nexus (``api``) for its signed-in person, in
    process or over NATS (``api``'s delegation, ``abi:delegated:agent``).
    Never a service account that acts for them (a coordinator, a schedule,
    Master, the work service, the engine), a module's delegation, a personal
    API key or a coding agent's key (their audiences), or a token narrowed to
    a scope (an agent's session key)."""
    user = context.user
    if user is None or not owner or user.id != owner:
        return False
    if context.scope is not None or context.delegated_token:
        return False
    principal = context.principal
    nexus = principal.kind == "service_account" and (
        (principal.name or principal.id) == NEXUS_ACCOUNT
    )
    audience = context.audience or ""
    if audience.startswith(DELEGATED_AUDIENCE):
        # Only Nexus's own delegation for its person (Nexus calling the
        # serving engine over NATS); a module's has its own actor.
        return audience == NEXUS_DELEGATION and nexus
    if principal.kind == "user":
        return principal.id == owner
    return nexus


def login_kinds(profile: Profile) -> tuple[str, ...]:
    """The kinds of login the profile's program takes, in its order."""
    return tuple(dict.fromkeys(kind for kind, _env, _p, _r in profile.logins))


def organisation_key(profile: Profile) -> bool:
    """Whether the profile runs on the organisation's key: it fills each slot
    that a login can replace (a profile that takes no login always does)."""
    filled = {env for env, _provider, _key in profile.secrets}
    return all(replaces in filled for _k, _e, _p, replaces in profile.logins)


@dataclass(frozen=True)
class Credential:
    """What a session's agent starts on: ``ref`` is ``organisation`` or a login
    id; ``login`` is that login's metadata (never its token)."""

    ref: str
    login: Login | None = None

    @property
    def is_login(self) -> bool:
        return self.login is not None


ORGANISATION_KEY = Credential(ORGANISATION)


def has_room(login: Login, now: datetime) -> bool:
    """A login a session may start on: ``ok``, or ``out`` until a time that
    has come."""
    return login.at(now).state == LoginState.OK


class SessionCredentials:
    """The choice of a session's credential, and its login's token."""

    def __init__(
        self,
        *,
        logins: LoginService,
        logins_offered: Callable[[str | None], bool],
        takes_logins: Callable[[], bool],
        clock: Clock,
        agent_account: Callable[[Any], bool] = lambda principal: False,
        account_name: Callable[[Any], str | None] = lambda principal: principal.name,
    ) -> None:
        """``logins_offered(container)``: whether the workspace of the
        container offers ``agent_session_logins``; ``takes_logins()``: whether
        the engine's credential delivery gives an agent a login;
        ``agent_account(principal)``: whether the call's principal is a work
        agent's account (``iam.agent_accounts``); ``account_name(principal)``:
        its name."""
        self.logins = logins
        self._offered = logins_offered
        self._takes_logins = takes_logins
        self._agent_account = agent_account
        self._account_name = account_name
        self.clock = clock

    def _agents_session(
        self, session: Session, context: CallContext, asked: AskedBy | None
    ) -> bool:
        """Whether the session is a work agent's (a coordinator, a thread's
        agent, a Master) for its owner: a work agent's account started it
        (``started_by``, recorded at its start), or this call is that account
        acting on behalf of the owner (the start itself), or it asked for this
        one (``asked``: a start that waited). Decided by the
        session, not by who calls: its owner's resume in person, a recovery or
        any other caller gets the same rule. Such a session runs on its
        person's own login, never on the organisation's key, so each person's
        use shows on their own key.

        The account is named as its start named it (``started_by_name``): IAM
        may not name an id later (in another process, or once the account is
        deleted). A session whose account was not named at its start counts
        as a work agent's: the rule fails closed."""
        if session.started_by:
            if session.started_by_name is None:
                return True
            if self._agent_account(
                Principal(
                    id=session.started_by,
                    kind="service_account",
                    name=session.started_by_name,
                )
            ):
                return True
        if asked is not None and asked.account is not None:
            return True
        person = context.on_behalf_of
        return (
            person is not None
            and bool(session.owner)
            and person.id == session.owner
            and self._agent_account(context.principal)
        )

    def offered(self, container: str | None) -> bool:
        """Whether the workspace of ``container`` offers own logins."""
        return bool(self._offered(container))

    def who_asks(self, container: str | None, context: CallContext) -> AskedBy | None:
        """Who makes this call, for a start in ``container`` that is made for
        them later (``asked_by``); None for a call that is neither a person's
        own nor a work agent's, and follows from no agent's call on a login
        (``follows``). Logins that cannot be read all count, so that no other
        key takes their place in silence."""
        if (asked := current_asked()) is not None:
            return asked
        person, principal = context.user, context.principal
        if person is None:
            return None
        if context.on_behalf_of is not None and self._agent_account(principal):
            return AskedBy(person.id, (), principal.id, self._account_name(principal))
        if not in_person(context, person.id):
            return None
        if not self._offered(container) or not self._takes_logins():
            return AskedBy(person.id)
        return AskedBy(person.id, self._kinds_of(person.id))

    def _kinds_of(self, owner: str) -> tuple[str, ...]:
        """The kinds of login ``owner`` has; all of them when not readable."""
        try:
            return tuple(
                kind
                for kind in KINDS
                if self.logins.order_for_session(kind, session_owner=owner)
            )
        except Exception as exc:  # noqa: BLE001 - not read: each kind counts
            logger.warning(
                f"agent_session: a person's logins were not read ({type(exc).__name__})"
            )
            return tuple(KINDS)

    def agent_asks(self, session: Session, context: CallContext) -> AskedBy | None:
        """Who asks for what follows from this call of ``session``'s agent
        (``follows``): its owner, as its start had it (in person, or through a
        work agent's account), on the login that the session runs on. None for
        a session on the organisation's key, for a call that was not made with
        a session key, and for one of anyone but the session's owner."""
        person, login = context.user, session.credential
        if person is None or not session.owner or person.id != session.owner:
            return None
        if context.audience != AGENT_SESSION_AUDIENCE:
            return None
        if login is None or login == ORGANISATION:
            return None
        # The kinds its login may be of too: it can be gone already.
        profile = session.profile
        kinds = (login_kinds(profile) if profile is not None else ()) or tuple(KINDS)
        return AskedBy(
            session.owner,
            tuple(dict.fromkeys((*kinds, *self._kinds_of(session.owner)))),
            session.started_by,
            session.started_by_name,
            login,
        )

    # -- at a start or a resume, in the caller's call ---------------------------------

    @staticmethod
    def checked(credential: str | None) -> str | None:
        """A request's ``credential``: None, ``organisation`` or a login id."""
        if credential is None or credential == "":
            return None
        if (
            not isinstance(credential, str)
            or len(credential) > MAX_CREDENTIAL
            or not credential.isprintable()
            or any(ch.isspace() for ch in credential)
        ):
            # Never repeated: a token pasted in its place stays out of the text.
            raise CredentialNotAvailableError(
                "A credential is 'organisation' or the id of one of your logins"
            )
        return credential

    def check_choice(
        self,
        credential: str | None,
        *,
        profile: Profile,
        owner: str,
        container: str | None,
        machine_id: str | None,
        context: CallContext,
    ) -> None:
        """Refuse an explicit choice that cannot run, before anything is
        written: a login of anyone but ``owner`` is not found first, whatever
        else is wrong."""
        if credential is None:
            return
        if credential == ORGANISATION:
            if not organisation_key(profile):
                raise CredentialNotAvailableError(NO_ORGANISATION_KEY)
            return
        login = self.logins.login_for_session(credential, session_owner=owner)
        if machine_id:
            raise CredentialNotAvailableError(
                "A session on an enrolled machine runs on its node's credentials, "
                "not on a login"
            )
        if login.kind not in login_kinds(profile):
            raise CredentialNotAvailableError(
                "This profile does not run on a login of this kind"
            )
        if not in_person(context, owner):
            raise LoginNotInPersonError()
        if not self._offered(container):
            raise LoginsNotOfferedError(NOT_OFFERED)
        if not self._takes_logins():
            raise CredentialNotAvailableError(
                "This engine runs no session on a person's own login"
            )

    # -- at each start of the agent ----------------------------------------------------

    def choose(
        self,
        session: Session,
        profile: Profile,
        choice: str | None,
        context: CallContext,
        *,
        moving: bool = False,
        asked: AskedBy | None = None,
    ) -> Credential | None:
        """The credential of this start of the agent; None for a session on an
        enrolled machine. ``choice``: the start's or the resume's explicit
        one. Refused (``CredentialRefused``) when none can run.

        ``moving``: the runner moves the session itself, to another login of
        its owner (its login is out) or back to one (its wait is over). Only
        the owner's own logins, in their order, never the organisation's key;
        the offer and the engine's delivery are checked again. The call is
        not asked to be in person: the runner moves only a session that ran
        on its owner's login, which its owner started or resumed in person (or
        a work agent of theirs, for them), and nothing outside the runner sets
        ``moving``. A work agent's session (``_agents_session``), whoever starts
        or resumes it: its person's own login, never the organisation's key
        (``_agents_login``).

        ``asked``: who asked for this start, which waited or which an agent's
        call caused. Its owner in person: it is in person, and with a login
        then and none that can run now, it is refused, never moved to the
        organisation's key. With ``asked.login``, a session that ran on nothing
        yet starts on that login as on its own."""
        if session.machine_id:
            return None
        if asked is not None and asked.owner != session.owner:
            asked = None
        kinds = login_kinds(profile)
        if not kinds:
            # Its program takes no login: the organisation's key, never for a
            # work agent's session (a start, a resume, a recovery or a move).
            if self._agents_session(session, context, asked):
                raise CredentialRefused(
                    "no_credential",
                    AGENTS_NO_LOGIN.format(
                        profile=profile.name or profile.id,
                        program=profile.program or profile.id,
                    ),
                )
            return ORGANISATION_KEY
        org = organisation_key(profile)
        if not moving and self._agents_session(session, context, asked):
            return self._agents_login(
                session, kinds, choice, self._recorded(session, asked)
            )
        refusal = self._login_refusal(
            session, context, moving=moving, asked=asked is not None
        )
        had_login = asked is not None and not set(kinds).isdisjoint(asked.logins)
        if moving:
            if refusal is not None:
                raise refusal
            if choice is not None and choice != ORGANISATION:
                return self._named(session, choice, kinds, None)
            return self._next_login(session, kinds)
        if choice == ORGANISATION:
            return self._organisation(org)
        if choice is not None:
            return self._named(session, choice, kinds, refusal)
        recorded = self._recorded(session, asked)
        if recorded == ORGANISATION and org:
            return ORGANISATION_KEY
        if recorded is not None and recorded != ORGANISATION and refusal is None:
            # The session's own login, while it is its owner's and has room.
            try:
                login = self.logins.login_for_session(
                    recorded, session_owner=session.owner
                )
            except LoginNotFoundError:
                login = None
            if login is not None and login.kind in kinds:
                if has_room(login, self.clock.now()):
                    return Credential(login.id, login)
                if login.state == LoginState.OUT:
                    # Out: the next login of the order with room, never the
                    # organisation's key by itself.
                    return self._next_login(session, kinds)
        if refusal is not None:
            # A schedule, a call not in person, a workspace that does not
            # offer logins: the organisation's key, as for a person with none.
            if org and not had_login:
                return ORGANISATION_KEY
            raise refusal
        if had_login and asked is not None and asked.login is not None:
            # An agent's call: its login is gone or cannot run. Another login of
            # its owner, never the organisation's key, not even from the order.
            if not self._has_login(session, kinds):
                raise CredentialRefused("no_credential", LOGIN_GONE)
            return self._next_login(session, kinds)
        return self._first_with_room(session, kinds, org, had_login)

    @staticmethod
    def _recorded(session: Session, asked: AskedBy | None) -> str | None:
        """What the session runs on: its own record, else, at its first start,
        the login of the agent whose call asked for it."""
        if session.credential is None and asked is not None:
            return asked.login
        return session.credential

    def _has_login(self, session: Session, kinds: tuple[str, ...]) -> bool:
        return any(
            isinstance(entry, Login)
            for kind in kinds
            for entry in self.logins.order_for_session(
                kind, session_owner=session.owner
            )
        )

    def no_key(self, session: Session) -> CredentialRefused:
        """The refusal of an agent on the organisation's key when that key is
        not available: it says what its person can do."""
        own = self._offered(session.container) and self._takes_logins()
        return CredentialRefused(
            "no_credential", NO_KEY + (CONNECT_LOGIN if own else ASK_FOR_THE_KEY)
        )

    def _login_refusal(
        self,
        session: Session,
        context: CallContext,
        *,
        moving: bool = False,
        asked: bool = False,
    ) -> CredentialRefused | None:
        """Why this start of the agent cannot use a login, or None."""
        if not (moving or asked or in_person(context, session.owner)):
            return CredentialRefused(
                "login_not_in_person",
                "This profile runs on its owner's own login, and a login is used "
                "only when its owner starts or resumes the session in person",
            )
        if not self._offered(session.container):
            return CredentialRefused("login_not_offered", NOT_OFFERED)
        if not self._takes_logins():
            return CredentialRefused(
                "no_credential", "This engine runs no session on a person's own login"
            )
        return None

    def _agents_login(
        self,
        session: Session,
        kinds: tuple[str, ...],
        choice: str | None,
        recorded: str | None,
    ) -> Credential:
        """A work agent's start for its person: the session's own login while
        it has room, else the first of the person's order with room. Never the
        organisation's key: with no login that can run it, it is refused,
        saying why (``AGENTS_LOGIN``)."""
        if choice == ORGANISATION:
            raise CredentialRefused(
                "no_credential", f"{AGENTS_LOGIN} {AGENTS_KEY_ASKED}"
            )
        if not self._offered(session.container):
            raise CredentialRefused(
                "login_not_offered", f"{AGENTS_LOGIN} {NOT_OFFERED}"
            )
        if not self._takes_logins():
            raise CredentialRefused(
                "no_credential",
                f"{AGENTS_LOGIN} This engine runs no session on a person's own login.",
            )
        if choice is not None:
            return self._named(session, choice, kinds, None)
        if recorded is not None and recorded != ORGANISATION:
            try:
                login = self.logins.login_for_session(
                    recorded, session_owner=session.owner
                )
            except LoginNotFoundError:
                login = None
            if (
                login is not None
                and login.kind in kinds
                and has_room(login, self.clock.now())
            ):
                return Credential(login.id, login)
        now = self.clock.now()
        out: list[Login] = []
        unusable: list[Login] = []
        for kind in kinds:
            for entry in self.logins.order_for_session(
                kind, session_owner=session.owner
            ):
                if entry == ORGANISATION:
                    continue
                assert isinstance(entry, Login)
                if has_room(entry, now):
                    return Credential(entry.id, entry)
                if entry.state == LoginState.OUT:
                    out.append(entry)
                else:
                    unusable.append(entry)
        if out:
            raise self._usage_limit(out)
        if unusable:
            why = AGENTS_LOGINS_UNUSABLE.format(
                logins=", ".join(
                    f"{login.name!r} is {login.state.value}" for login in unusable
                )
            )
        else:
            why = AGENTS_NO_LOGIN_OF_KIND.format(kinds=", ".join(kinds))
        raise CredentialRefused("no_credential", f"{AGENTS_LOGIN} {why}")

    @staticmethod
    def _organisation(org: bool) -> Credential:
        if not org:
            raise CredentialRefused("no_credential", NO_ORGANISATION_KEY)
        return ORGANISATION_KEY

    def _named(
        self,
        session: Session,
        login_id: str,
        kinds: tuple[str, ...],
        refusal: CredentialRefused | None,
    ) -> Credential:
        try:
            login = self.logins.login_for_session(login_id, session_owner=session.owner)
        except LoginNotFoundError:
            raise CredentialRefused(
                "login_not_usable", f"Login {login_id} not found"
            ) from None
        if refusal is not None:
            raise refusal
        if login.kind not in kinds:
            raise CredentialRefused(
                "login_not_usable", "This profile does not run on a login of this kind"
            )
        if has_room(login, self.clock.now()):
            return Credential(login.id, login)
        if login.state == LoginState.OUT:
            raise self._usage_limit([login])
        raise CredentialRefused(
            "login_not_usable", f"Login {login.name!r} is {login.state.value}"
        )

    def _first_with_room(
        self, session: Session, kinds: tuple[str, ...], org: bool, had_login: bool
    ) -> Credential:
        """The first entry of the owner's order that has room (of each kind the
        profile takes, in its order). A person with no login of those kinds
        runs on the organisation's key, but not when they had one as they asked
        for a start that waited (``had_login``)."""
        now = self.clock.now()
        out: list[Login] = []
        seen_any = False
        for kind in kinds:
            entries = self.logins.order_for_session(kind, session_owner=session.owner)
            seen_any = seen_any or bool(entries)
            for entry in entries:
                if entry == ORGANISATION:
                    if org:
                        return ORGANISATION_KEY
                    continue
                assert isinstance(entry, Login)
                if has_room(entry, now):
                    return Credential(entry.id, entry)
                if entry.state == LoginState.OUT:
                    out.append(entry)
        if not seen_any:
            if had_login:
                raise CredentialRefused("no_credential", LOGIN_GONE)
            if not org:
                raise self.no_key(session)
            return ORGANISATION_KEY
        if out:
            raise self._usage_limit(out)
        raise CredentialRefused(
            "no_credential",
            "None of your logins can run this session: paste a token again in "
            "Account › Logins, or put the organisation key in your order",
        )

    def _next_login(self, session: Session, kinds: tuple[str, ...]) -> Credential:
        """The first login of the owner's order (of each kind the profile
        takes) that has room; ``organisation`` is passed over. None with room:
        ``usage_limit`` with the earliest reset of the logins that are out,
        else ``no_credential``."""
        now = self.clock.now()
        out: list[Login] = []
        for kind in kinds:
            for entry in self.logins.order_for_session(
                kind, session_owner=session.owner
            ):
                if entry == ORGANISATION:
                    continue
                assert isinstance(entry, Login)
                if has_room(entry, now):
                    return Credential(entry.id, entry)
                if entry.state == LoginState.OUT:
                    out.append(entry)
        if out:
            raise self._usage_limit(out)
        raise CredentialRefused(
            "no_credential",
            "None of your logins can run this session: paste a token again in "
            "Account › Logins, or resume it on another credential",
        )

    @staticmethod
    def _usage_limit(out: list[Login]) -> CredentialRefused:
        resets = [x.out_until for x in out if x.out_until is not None]
        earliest = min(resets) if resets else None
        when = f" until {earliest.isoformat()}" if earliest is not None else ""
        return CredentialRefused(
            "usage_limit", f"Usage limit{when}", resets_at=earliest
        )

    # -- the token ------------------------------------------------------------------

    def launch(
        self, credential: Credential, session: Session, profile: Profile
    ) -> LoginLaunch:
        """The login's grant for ``CredentialDelivery.launch_login``: its token
        is opened here, for the session's owner only (``open_login``)."""
        login = credential.login
        assert login is not None
        source = next((s for s in profile.logins if s[0] == login.kind), None)
        if source is None:
            raise CredentialRefused(
                "login_not_usable", "This profile does not run on a login of this kind"
            )
        kind, env, provider, replaces = source
        try:
            token: LoginToken = self.logins.open_login(
                login.id, session_owner=session.owner
            )
        except LoginNotFoundError:
            raise CredentialRefused(
                "login_not_usable", f"Login {login.id} not found"
            ) from None
        except LoginNotUsableError as exc:
            raise CredentialRefused("login_not_usable", str(exc)) from None
        return LoginLaunch(
            login_id=login.id,
            kind=kind,
            owner=login.owner,
            env=env,
            provider=provider,
            replaces=replaces,
            token=token,
        )

    # -- the usage limit ----------------------------------------------------------------

    def limit_reached(
        self, credential: Credential, session: Session, signal: LimitSignal | None
    ) -> Login | None:
        """A turn on ``credential``'s login ended at a rate limit: the login
        now (``out`` when it is at its limit), read at once."""
        if credential.login is None:
            return None
        return self.logins.limit_reached(
            credential.login.id, session_owner=session.owner, signal=signal
        )

    def watch(self, login_id: str, owner: str) -> Login | None:
        """The 5-minute reading of a login in use by a live session of its
        owner: the login now."""
        return self.logins.watch_usage(login_id, session_owner=owner)

    def is_out(self, login: Login | None) -> bool:
        return login is not None and login.is_out(self.clock.now())

    def moved(
        self, session: Session, credential: Credential, from_login: str | None
    ) -> None:
        if credential.login is None:
            return
        self.logins.record_moved(
            session.id,
            session.workspace_id,
            kind=credential.login.kind,
            from_login=from_login,
            to_login=credential.login.id,
        )

    def used(self, credential: Credential, session: Session) -> None:
        if credential.login is not None:
            self.logins.record_used(
                credential.login,
                session_id=session.id,
                workspace_id=session.workspace_id,
            )
