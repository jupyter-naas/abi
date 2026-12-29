"""The credential of a session: the organisation's key or its owner's own
login, in process, with a real IAM. Each owner rule alone refuses before
anything reaches the sandbox; a call that is not the owner's in person runs on
the organisation's key; a removed or replaced token stops the agents on it at
once; the token is in no event, document, activity entry, log line or error.

The tokens are made at run time (``fake_token``): none sits in the source."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import timedelta
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    use_call_context,
)
from naas_abi_core.engine.nats_auth import AGENT_SESSION_AUDIENCE
from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
    CredentialDeliveryInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.session_codec import (
    session_to_data,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    Profile,
    Session,
    SessionState,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    ORGANISATION,
    CredentialNotAvailableError,
    CredentialRefused,
    LoginNotFoundError,
    LoginNotInPersonError,
    LoginsNotOfferedError,
    LoginState,
)
from naas_abi_core.services.agent_session.LoginService import LOGIN_USED
from naas_abi_core.services.agent_session.ProfilePorts import (
    LoginSource,
    SecretSlot,
)
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.agent_session.SessionCredentials import (
    AGENTS_LOGIN,
    AGENTS_NO_LOGIN,
    ASK_FOR_THE_KEY,
    CONNECT_LOGIN,
    LOGIN_GONE,
    NO_KEY,
    NOT_OFFERED,
    AskedBy,
    asked_by,
    current_asked,
    follows,
    in_person,
)
from naas_abi_core.services.agent_session.tests.login_support import (
    LoginWorld,
    captured_logs,
    fake_token,
    login_world,
)
from naas_abi_core.services.agent_session.tests.machine_support import for_user
from naas_abi_core.services.agent_session.tests.nats_support import Served
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    events,
    of_kind,
    program_of,
    spec_of,
    wait_for,
)
from naas_abi_core.services.iam.agent_accounts import (
    coordinator_account_name,
    master_account_name,
)
from naas_abi_core.services.iam.IAMPorts import PrincipalRecord
from naas_abi_core.services.iam.names import anywhere
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, statement

ORG_KEY = "ORGANISATION_KEY"
KEY_ENV = "FAKE_API_KEY"
LOGIN_ENV = "FAKE_OAUTH_TOKEN"
SOURCE = LoginSource(kind=CLAUDE_CODE_TOKEN, env=LOGIN_ENV, provider="fake-login")
# A program whose one slot is the organisation's key, or its owner's login.
ON_KEY_OR_LOGIN = Profile(
    id="key-or-login",
    command=FAKE.command,
    mode="default",
    name="Key or login",
    secrets=((KEY_ENV, "fake-key", ORG_KEY),),
)
# The same program with no key: it runs on a login only.
LOGIN_ONLY = Profile(
    id="login-only", command=FAKE.command, mode="default", name="Login only"
)
# A program that takes no login: always the organisation's key.
KEY_ONLY = Profile(
    id="key-only",
    command=FAKE.command,
    mode="default",
    name="Key only",
    secrets=((KEY_ENV, "fake-key", ORG_KEY),),
)
ORG_VALUE = "org-" + "value"


def _catalog() -> ProfileCatalog:
    slot = SecretSlot(
        name="model_key", env=KEY_ENV, provider="fake-key", logins=(SOURCE,)
    )
    program = program_of(ON_KEY_OR_LOGIN, secrets=(slot,))
    return ProfileCatalog(
        programs=[program, program_of(KEY_ONLY)],
        builtins=[
            (
                ON_KEY_OR_LOGIN.id,
                spec_of(ON_KEY_OR_LOGIN, secrets={"model_key": ORG_KEY}),
            ),
            (
                LOGIN_ONLY.id,
                spec_of(LOGIN_ONLY, program=ON_KEY_OR_LOGIN.id, secrets={}),
            ),
            (KEY_ONLY.id, spec_of(KEY_ONLY)),
        ],
    )


class Rig:
    """Alice and Bob in workspace ws-1, each with the right to run sessions;
    the in-memory credential delivery records what each sandbox holds."""

    def __init__(self, world: LoginWorld, delivery: CredentialDeliveryInMemoryAdapter):
        self.world, self.delivery = world, delivery
        self.service = world.service
        world.iam._register_catalog(NEXUS)
        self.ws = world.h.register("ws-1")
        for user in (world.alice, world.bob):
            world.h.grant(
                user.id,
                statement(
                    "Allow",
                    ["agent_session:*"],
                    [
                        *anywhere(f"agent_session:session/{user.id}/*"),
                        *anywhere("agent_session:profile/*"),
                    ],
                ),
            )
        self.accounts: dict[str, str] = {}
        self.service.start_runner("engine-1")

    def account(self, name: str) -> str:
        """The id of service account ``name`` (made if new), with the right to
        run sessions for anyone: what a coordinator's or a schedule's host
        has."""
        if name not in self.accounts:
            iam = self.world.iam
            found = iam.store.find_service_account(name)
            record = found or self.world.h.service_account(name)
            self.world.h.grant(
                record.id,
                statement(
                    "Allow",
                    ["agent_session:*"],
                    [
                        *anywhere("agent_session:session/*"),
                        *anywhere("agent_session:profile/*"),
                    ],
                ),
            )
            self.accounts[name] = record.id
        return self.accounts[name]

    def for_service(self, name: str, user: PrincipalRecord) -> CallContext:
        """Service account ``name`` acting for ``user``."""
        return CallContext(
            principal=Principal(
                id=self.account(name), kind="service_account", name=name
            ),
            on_behalf_of=Principal(id=user.id, kind="user"),
        )

    @contextmanager
    def as_(
        self, user: PrincipalRecord, context: CallContext | None = None
    ) -> Iterator[None]:
        """Nexus's ``api`` for ``user`` in the workspace, or ``context`` there."""
        with use_call_context(replace(context or for_user(user), container=self.ws)):
            yield

    def start(
        self,
        user: PrincipalRecord | None = None,
        *,
        context: CallContext | None = None,
        **options: Any,
    ):
        options.setdefault("profile_id", ON_KEY_OR_LOGIN.id)
        with self.as_(user or self.world.alice, context):
            return self.service.start(workspace_id="ws-1", **options)

    def started(self, user: PrincipalRecord | None = None, **options: Any) -> Session:
        """A session that reached ``idle`` (its agent is up)."""
        session = self.start(user, **options)
        return self.wait(session.id, SessionState.IDLE)

    def wait(self, session_id: str, *states: SessionState) -> Session:
        return wait_for(  # type: ignore[return-value]  # never None: it waits
            lambda: (
                stored
                if (stored := self.service.store.get_session(session_id)).state
                in states
                else None
            ),
            what=f"state {', '.join(s.value for s in states)}",
        )

    def held(self, session_id: str) -> dict[str, str]:
        return dict(self.delivery.held.get(session_id, {}))

    def errors(self, session_id: str) -> list[dict[str, Any]]:
        return [e.data for e in of_kind(self.service, session_id, EventKind.ERROR)]


@pytest.fixture
def rig(tmp_path):
    delivery = CredentialDeliveryInMemoryAdapter({ORG_KEY: ORG_VALUE})
    world = login_world(
        tmp_path,
        profiles=_catalog(),
        credentials=delivery,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    rig = Rig(world, delivery)
    try:
        yield rig
    finally:
        rig.service.stop_runner()


# Calls for Alice that are not hers in person: a coordinator's or a schedule's
# (the work service, the engine), Master's, a module's delegation, a token
# narrowed to a scope (an agent's session key).
SERVICES = ("work", "engine", "master")


def _for_service(name: str) -> Callable[[Rig, PrincipalRecord], CallContext]:
    return lambda rig, user: rig.for_service(name, user)


def _module_delegation(rig: Rig, user: PrincipalRecord) -> CallContext:
    return replace(for_user(user), audience="abi:delegated:agent", delegated_token="t")


def _scoped_key(rig: Rig, user: PrincipalRecord) -> CallContext:
    return replace(
        for_user(user),
        audience="abi:delegated:agent-session",
        scope=(
            {"effect": "Allow", "actions": ["agent_session:*"], "resources": ["*"]},
        ),
    )


NOT_IN_PERSON: dict[str, Callable[[Rig, PrincipalRecord], CallContext]] = {
    **{name: _for_service(name) for name in SERVICES},
    "module delegation": _module_delegation,
    "scoped key": _scoped_key,
}


# -- the choice ------------------------------------------------------------------


def test_a_session_on_its_owners_login_holds_the_login_and_no_key(rig):
    token = fake_token("a")
    login = rig.world.add(rig.world.alice, "Work", token)
    session = rig.started(credential=login.id)
    assert session.credential == login.id
    assert rig.delivery.launched_logins == [
        (session.id, login.id, LOGIN_ENV, "fake-login", KEY_ENV)
    ]
    # The sandbox holds the login's placeholder only: no organisation key.
    assert rig.held(session.id) == {LOGIN_ENV: f"login:{login.id}"}
    assert KEY_ENV not in rig.held(session.id)
    assert rig.delivery.login_tokens[session.id].reveal() == token
    used = [e for e in rig.world.activity.events if e.event_type == LOGIN_USED]
    assert [e.attributes for e in used] == [
        {
            "login_id": login.id,
            "kind": CLAUDE_CODE_TOKEN,
            "session_id": session.id,
            "workspace_id": "ws-1",
        }
    ]
    assert used[0].actor_id == rig.world.alice.id


def test_a_session_records_the_keys_its_launches_gave_never_one_a_login_replaced(rig):
    """The secret scan of a run's work reads the key names its sandbox got: on its
    owner's login, not the organisation's key the login replaces; once a launch
    on the key gave it (a resume on ``organisation``), it is recorded for good."""
    login = rig.world.add(rig.world.alice)
    session = rig.started(credential=login.id)
    assert rig.service.store.get_session(session.id).keys_given == ()

    _stop(rig, session.id)
    with rig.as_(rig.world.alice):
        rig.service.resume(session.id, credential=ORGANISATION)
    rig.wait(session.id, SessionState.IDLE)
    assert rig.service.store.get_session(session.id).keys_given == (ORG_KEY,)

    _stop(rig, session.id)
    with rig.as_(rig.world.alice):
        rig.service.resume(session.id, credential=login.id)
    rig.wait(session.id, SessionState.IDLE)
    assert rig.service.store.get_session(session.id).keys_given == (ORG_KEY,)


def test_a_key_its_owner_may_not_use_is_never_recorded_and_its_start_is_refused(rig):
    """A profile slot names a key the session's owner may not ``Use``: it is
    checked before the record, so the record never holds it, and the delivery
    refuses the start before it gives anything. The secret scan of the work,
    which the work service makes on its own authority, never scans for it."""
    rig.delivery.unusable = {ORG_KEY}
    session = rig.start(credential=ORGANISATION)
    rig.wait(session.id, SessionState.FAILED)

    assert rig.service.store.get_session(session.id).keys_given == ()
    assert rig.held(session.id) == {}


def test_a_restart_between_the_record_and_the_delivery_keeps_the_key(rig):
    """The record is written before the delivery: a stop in the middle (here a
    delivery that breaks once asked) leaves the key in the record, as it may
    have been sent."""
    rig.delivery.broken = True
    session = rig.start(credential=ORGANISATION)
    rig.wait(session.id, SessionState.FAILED)

    assert rig.service.store.get_session(session.id).keys_given == (ORG_KEY,)


def test_a_session_stored_before_the_keys_were_recorded_keeps_every_key_it_may_have_got(
    rig,
):
    """A session stored before ``keys_given`` (None) may have run on the
    organisation's key at a launch before: launched again on its owner's login,
    it records every filled slot its owner may use, so the scan of its work
    still checks that key (and never one they may not use)."""
    login = rig.world.add(rig.world.alice)
    session = rig.started(credential=ORGANISATION)
    _stop(rig, session.id)
    store = rig.service.store
    store.put_session(store.get_session(session.id).but(keys_given=None))

    with rig.as_(rig.world.alice):
        rig.service.resume(session.id, credential=login.id)
    rig.wait(session.id, SessionState.IDLE)
    assert rig.held(session.id) == {LOGIN_ENV: f"login:{login.id}"}
    assert store.get_session(session.id).keys_given == (ORG_KEY,)

    fresh = rig.started(credential=login.id)
    assert store.get_session(fresh.id).keys_given == ()


def test_with_no_choice_the_first_entry_of_the_order_with_room_runs_it(rig):
    first = rig.world.add(rig.world.alice, "First")
    second = rig.world.add(rig.world.alice, "Second")
    logins = rig.service.logins
    with rig.as_(rig.world.alice):
        logins.set_order(CLAUDE_CODE_TOKEN, [second.id, first.id])
    assert rig.started().credential == second.id
    # The second is out until later: the next with room.
    stored = logins.store.get_login(second.id)
    logins.store.put_login(
        stored.but(
            state=LoginState.OUT,
            out_until=rig.world.clock.now() + timedelta(hours=1),
        )
    )
    assert rig.started().credential == first.id
    with rig.as_(rig.world.alice):
        logins.set_order(CLAUDE_CODE_TOKEN, [ORGANISATION, first.id, second.id])
    session = rig.started()
    assert session.credential == ORGANISATION
    assert rig.held(session.id) == {KEY_ENV: f"secret:{ORG_KEY}"}


def test_a_person_with_no_login_runs_on_the_organisations_key(rig):
    session = rig.started()
    assert session.credential == ORGANISATION
    assert rig.held(session.id) == {KEY_ENV: f"secret:{ORG_KEY}"}
    assert rig.delivery.launched_logins == []


def test_organisation_is_an_explicit_choice_too(rig):
    rig.world.add(rig.world.alice)
    session = rig.started(credential=ORGANISATION)
    assert session.credential == ORGANISATION
    assert rig.delivery.launched_logins == []


def test_a_profile_that_takes_no_login_never_uses_one(rig):
    rig.world.add(rig.world.alice)
    session = rig.started(profile_id=KEY_ONLY.id)
    assert session.credential == ORGANISATION
    assert rig.delivery.launched_logins == []
    login = rig.world.add(rig.world.alice, "Other")
    with pytest.raises(CredentialNotAvailableError):
        rig.start(profile_id=KEY_ONLY.id, credential=login.id)


def test_a_profile_with_no_key_cannot_be_asked_for_the_organisations(rig):
    with pytest.raises(CredentialNotAvailableError):
        rig.start(profile_id=LOGIN_ONLY.id, credential=ORGANISATION)


def test_a_login_at_its_limit_gives_a_usage_limit_error_and_a_wait(rig):
    """A start with no credential that has room waits (it does not fail):
    ``stopped``, with the reset as the time it continues."""
    login = rig.world.add(rig.world.alice)
    resets = rig.world.clock.now() + timedelta(hours=2)
    store = rig.service.logins.store
    store.put_login(
        store.get_login(login.id).but(state=LoginState.OUT, out_until=resets)
    )
    session = rig.start(profile_id=LOGIN_ONLY.id)
    stored = rig.wait(session.id, SessionState.STOPPED)
    [error] = rig.errors(session.id)
    assert error["code"] == "usage_limit"
    assert error["resets_at"] == resets.isoformat()
    assert error["continues_at"] == resets.isoformat()
    assert stored.usage_wait is not None and stored.usage_wait.until == resets
    assert rig.delivery.launched == []
    assert rig.delivery.launched_logins == []


def test_a_recorded_login_runs_the_session_again_at_a_resume(rig):
    login = rig.world.add(rig.world.alice)
    session = rig.started(credential=login.id)
    with rig.as_(rig.world.alice):
        rig.service.close(session.id)
    session = rig.started(credential=login.id)
    _stop(rig, session.id)
    with rig.as_(rig.world.alice):
        rig.service.resume(session.id)
    rig.wait(session.id, SessionState.IDLE)
    assert [x[1] for x in rig.delivery.launched_logins] == [login.id] * 3
    # A resume may name another credential.
    _stop(rig, session.id)
    with rig.as_(rig.world.alice):
        rig.service.resume(session.id, credential=ORGANISATION)
    resumed = rig.wait(session.id, SessionState.IDLE)
    assert resumed.credential == ORGANISATION
    assert rig.held(session.id) == {KEY_ENV: f"secret:{ORG_KEY}"}


def test_a_recorded_login_that_is_out_moves_to_the_next_login_at_a_resume(rig):
    """A resume with no credential on a recorded login that is out: the next
    login of the owner's order that has room, never the organisation's key,
    also when it comes first in the order."""
    first = rig.world.add(rig.world.alice, "First")
    second = rig.world.add(rig.world.alice, "Second")
    logins = rig.service.logins
    with rig.as_(rig.world.alice):
        logins.set_order(CLAUDE_CODE_TOKEN, [first.id, second.id])
    session = rig.started()
    assert session.credential == first.id
    _stop(rig, session.id)
    resets = rig.world.clock.now() + timedelta(hours=2)
    logins.store.put_login(
        logins.store.get_login(first.id).but(state=LoginState.OUT, out_until=resets)
    )
    with rig.as_(rig.world.alice):
        logins.set_order(CLAUDE_CODE_TOKEN, [ORGANISATION, first.id, second.id])
        rig.service.resume(session.id)
    resumed = rig.wait(session.id, SessionState.IDLE)
    assert resumed.credential == second.id
    assert [x[1] for x in rig.delivery.launched_logins] == [first.id, second.id]
    assert rig.delivery.launched == []


def test_a_login_whose_out_time_has_come_has_room_again(rig):
    login = rig.world.add(rig.world.alice)
    session = rig.started(credential=login.id)
    _stop(rig, session.id)
    logins = rig.service.logins
    logins.store.put_login(
        logins.store.get_login(login.id).but(
            state=LoginState.OUT,
            out_until=rig.world.clock.now() + timedelta(minutes=5),
        )
    )
    rig.world.clock.advance(301)
    with rig.as_(rig.world.alice):
        assert rig.service.logins.get_login(login.id).state == LoginState.OK
        rig.service.resume(session.id)
    assert rig.wait(session.id, SessionState.IDLE).credential == login.id


def test_a_recorded_login_that_was_removed_gives_the_orders_first_with_room(rig):
    first = rig.world.add(rig.world.alice, "First")
    second = rig.world.add(rig.world.alice, "Second")
    logins = rig.service.logins
    with rig.as_(rig.world.alice):
        logins.set_order(CLAUDE_CODE_TOKEN, [first.id, second.id])
    session = rig.started()
    assert session.credential == first.id
    _stop(rig, session.id)
    with rig.as_(rig.world.alice):
        logins.remove_login(first.id)
        rig.service.resume(session.id)
    resumed = rig.wait(session.id, SessionState.IDLE)
    assert resumed.credential == second.id


def _stop(rig: Rig, session_id: str) -> None:
    """The idle agents stop; the session is ``stopped``."""
    rig.world.clock.advance(61)
    rig.service.runner.check_idle()
    rig.wait(session_id, SessionState.STOPPED)


# -- the owner rules, each alone ---------------------------------------------------


def test_another_users_login_is_not_found_and_reaches_no_sandbox(rig):
    bobs = rig.world.add(rig.world.bob, "Bob's")
    with pytest.raises(LoginNotFoundError) as refused:
        rig.start(credential=bobs.id)
    assert str(refused.value) == f"Login {bobs.id} not found"
    # The same answer as for a login that does not exist.
    with pytest.raises(LoginNotFoundError) as missing:
        rig.start(credential="no-such-login")
    assert str(missing.value) == "Login no-such-login not found"
    _nothing_reached_a_sandbox(rig)


def test_a_session_whose_owner_is_not_the_logins_owner_never_runs_on_it(rig):
    """A session document that names another person's login (written by
    hand): its resume never opens that login."""
    bobs = rig.world.add(rig.world.bob, "Bob's")
    session = rig.started(credential=ORGANISATION)
    _stop(rig, session.id)
    store = rig.service.store
    stored = store.get_session(session.id)
    store.put_session(stored.but(credential=bobs.id))
    with rig.as_(rig.world.alice):
        rig.service.resume(session.id)
    resumed = rig.wait(session.id, SessionState.IDLE)
    assert resumed.credential == ORGANISATION
    assert all(x[1] != bobs.id for x in rig.delivery.launched_logins)
    # Bob's login cannot be opened for Alice's session either.
    with pytest.raises(LoginNotFoundError):
        rig.service.logins.open_login(bobs.id, session_owner=rig.world.alice.id)


@pytest.mark.parametrize("caller", sorted(NOT_IN_PERSON))
def test_a_call_that_is_not_the_owners_in_person_cannot_name_a_login(rig, caller):
    login = rig.world.add(rig.world.alice)
    context = NOT_IN_PERSON[caller](rig, rig.world.alice)
    with pytest.raises(LoginNotInPersonError):
        rig.start(context=context, credential=login.id)
    _nothing_reached_a_sandbox(rig)


def test_nexus_for_its_signed_in_person_is_the_person_in_person(rig):
    """``api`` for Alice (a signed-in route) is Alice in person; ``api`` for
    no one, or another service for her, is not."""
    login = rig.world.add(rig.world.alice)
    session = rig.started(credential=login.id)
    assert session.credential == login.id


def test_a_workspace_that_does_not_offer_own_logins_refuses_one(rig):
    login = rig.world.add(rig.world.alice)
    rig.world.offers.logins = False
    with pytest.raises(LoginsNotOfferedError):
        rig.start(credential=login.id)
    _nothing_reached_a_sandbox(rig)
    # With no choice: the organisation's key.
    session = rig.started()
    assert session.credential == ORGANISATION
    assert rig.delivery.launched_logins == []


def test_a_login_in_a_workspace_that_does_not_offer_it_and_no_key_fails(rig):
    rig.world.add(rig.world.alice)
    rig.world.offers.logins = False
    session = rig.start(profile_id=LOGIN_ONLY.id)
    rig.wait(session.id, SessionState.FAILED, SessionState.STOPPED)
    assert [e["code"] for e in rig.errors(session.id)] == ["login_not_offered"]
    _nothing_reached_a_sandbox(rig)


def _nothing_reached_a_sandbox(rig: Rig) -> None:
    assert rig.delivery.launched_logins == []
    assert rig.delivery.login_tokens == {}
    assert all(
        not any(v.startswith("login:") for v in held.values())
        for held in rig.delivery.held.values()
    )


# -- coordinators, schedules, Master: the organisation's key -----------------------


@pytest.mark.parametrize("caller", SERVICES)
def test_a_session_started_for_its_owner_by_a_service_runs_on_the_key(rig, caller):
    rig.world.add(rig.world.alice)  # first in her order
    session = rig.start(context=rig.for_service(caller, rig.world.alice))
    session = rig.wait(session.id, SessionState.IDLE)
    assert session.credential == ORGANISATION
    assert rig.held(session.id) == {KEY_ENV: f"secret:{ORG_KEY}"}
    _nothing_reached_a_sandbox(rig)


@pytest.mark.parametrize("caller", SERVICES)
def test_a_service_with_a_login_only_profile_gets_an_error_event(rig, caller):
    rig.world.add(rig.world.alice)
    session = rig.start(
        context=rig.for_service(caller, rig.world.alice), profile_id=LOGIN_ONLY.id
    )
    rig.wait(session.id, SessionState.FAILED, SessionState.STOPPED)
    assert [e["code"] for e in rig.errors(session.id)] == ["login_not_in_person"]
    _nothing_reached_a_sandbox(rig)


def test_a_resume_by_a_service_runs_a_login_session_on_the_key(rig):
    login = rig.world.add(rig.world.alice)
    session = rig.started(credential=login.id)
    _stop(rig, session.id)
    with rig.as_(rig.world.alice, rig.for_service("work", rig.world.alice)):
        rig.service.resume(session.id)
    resumed = rig.wait(session.id, SessionState.IDLE)
    assert resumed.credential == ORGANISATION
    assert rig.held(session.id) == {KEY_ENV: f"secret:{ORG_KEY}"}
    assert [x[0] for x in rig.delivery.launched_logins] == [
        session.id
    ]  # the first only


# -- a start that waited: asked for in person, made later by the engine ------------


def _asks(rig: Rig, context: CallContext | None = None) -> AskedBy | None:
    """What is kept of who asks for a start: Alice in person, or ``context``."""
    with rig.as_(rig.world.alice, context):
        return rig.service.who_asks(rig.ws)


def _begins(rig: Rig, asked: AskedBy | None, **options: Any) -> Session:
    """The engine makes for Alice the start that ``asked`` asked for."""
    assert asked is not None
    with asked_by(asked):
        session = rig.start(
            context=rig.for_service("engine", rig.world.alice), **options
        )
    return rig.wait(session.id, SessionState.IDLE, SessionState.FAILED)


def test_a_start_that_waited_runs_on_the_login_of_who_asked_for_it(rig):
    login = rig.world.add(rig.world.alice)
    asked = _asks(rig)
    assert asked == AskedBy(rig.world.alice.id, (CLAUDE_CODE_TOKEN,))

    session = _begins(rig, asked)

    assert session.credential == login.id
    assert rig.held(session.id) == {LOGIN_ENV: f"login:{login.id}"}
    assert rig.delivery.launched == []  # never the organisation's key


def test_a_start_that_waited_stays_on_its_login_at_a_key_renewal(rig):
    login = rig.world.add(rig.world.alice)
    session = _begins(rig, _asks(rig))
    runner = rig.service.runner
    live = runner._lives[session.id]

    assert runner._call(runner._restart_for_key(live)) is True
    wait_for(lambda: len(rig.delivery.launched_logins) == 2, what="the restart")

    assert rig.wait(session.id, SessionState.IDLE).credential == login.id
    assert rig.delivery.launched == []


def test_a_resume_that_waited_runs_on_its_sessions_login(rig):
    login = rig.world.add(rig.world.alice)
    session = rig.started()
    _stop(rig, session.id)
    asked = _asks(rig)
    assert asked is not None

    engine = rig.for_service("engine", rig.world.alice)
    with rig.as_(rig.world.alice, engine), asked_by(asked):
        rig.service.resume(session.id)

    assert rig.wait(session.id, SessionState.IDLE).credential == login.id
    assert rig.delivery.launched == []


def test_a_login_that_is_gone_when_its_start_begins_gives_no_other_key(rig):
    login = rig.world.add(rig.world.alice)
    asked = _asks(rig)
    with rig.as_(rig.world.alice):
        rig.service.logins.remove_login(login.id)

    session = _begins(rig, asked)

    assert session.state == SessionState.FAILED
    [error] = rig.errors(session.id)
    assert (error["code"], error["message"]) == ("no_credential", LOGIN_GONE)
    assert rig.delivery.launched == [] and rig.held(session.id) == {}


def test_logins_no_longer_offered_when_its_start_begins_give_no_other_key(rig):
    rig.world.add(rig.world.alice)
    asked = _asks(rig)
    rig.world.offers.logins = False

    session = _begins(rig, asked)

    assert session.state == SessionState.FAILED
    [error] = rig.errors(session.id)
    assert (error["code"], error["message"]) == ("login_not_offered", NOT_OFFERED)
    assert rig.delivery.launched == [] and rig.held(session.id) == {}


def test_who_had_no_login_then_runs_on_the_key_as_their_own_start_does(rig):
    asked = _asks(rig)
    assert asked == AskedBy(rig.world.alice.id)
    assert _begins(rig, asked).credential == ORGANISATION


def test_who_asked_where_logins_are_not_offered_runs_on_the_key(rig):
    rig.world.add(rig.world.alice)
    rig.world.offers.logins = False
    asked = _asks(rig)
    assert asked == AskedBy(rig.world.alice.id)
    assert _begins(rig, asked).credential == ORGANISATION


def test_a_program_that_takes_no_login_runs_on_the_key_after_a_wait_too(rig):
    rig.world.add(rig.world.alice)
    session = _begins(rig, _asks(rig), profile_id=KEY_ONLY.id)
    assert session.credential == ORGANISATION


@pytest.mark.parametrize("caller", sorted(NOT_IN_PERSON))
def test_a_call_that_is_not_in_person_asks_for_no_login(rig, caller):
    rig.world.add(rig.world.alice)
    assert _asks(rig, NOT_IN_PERSON[caller](rig, rig.world.alice)) is None


def test_logins_that_cannot_be_read_all_count(rig, monkeypatch):
    def down(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("down")

    monkeypatch.setattr(rig.service.logins, "order_for_session", down)
    asked = _asks(rig)
    monkeypatch.undo()

    assert asked == AskedBy(rig.world.alice.id, (CLAUDE_CODE_TOKEN,))
    session = _begins(rig, asked)  # she has none: no other key takes its place
    assert rig.errors(session.id)[0]["message"] == LOGIN_GONE


def test_a_work_agents_start_that_waited_keeps_its_rule(rig):
    """A coordinator's call: its person's own login, never the organisation's
    key, at the start that waited and at each later one."""
    login = rig.world.add(rig.world.alice)
    asked = _asks(rig, _agent(rig, rig.world.alice))
    assert asked is not None and asked.account is not None and not asked.logins

    session = _begins(rig, asked)

    assert session.credential == login.id
    assert (session.started_by, session.started_by_name) == (
        asked.account,
        asked.account_name,
    )
    _stop(rig, session.id)
    with rig.as_(rig.world.alice, rig.for_service("engine", rig.world.alice)):
        rig.service.resume(session.id)
    assert rig.wait(session.id, SessionState.IDLE).credential == login.id
    assert rig.delivery.launched == []


def test_a_work_agents_resume_that_waited_keeps_its_rule(rig):
    session = rig.started()  # Alice's own, with no login: on the key
    assert session.credential == ORGANISATION
    _stop(rig, session.id)
    login = rig.world.add(rig.world.alice)
    asked = _asks(rig, _agent(rig, rig.world.alice))
    assert asked is not None

    engine = rig.for_service("engine", rig.world.alice)
    with rig.as_(rig.world.alice, engine), asked_by(asked):
        rig.service.resume(session.id)

    assert rig.wait(session.id, SessionState.IDLE).credential == login.id


def test_a_work_agents_start_that_waited_with_no_login_is_refused(rig):
    session = _begins(rig, _asks(rig, _agent(rig, rig.world.alice)))
    assert session.state == SessionState.FAILED
    assert rig.errors(session.id)[0]["message"].startswith(AGENTS_LOGIN)
    assert rig.delivery.launched == []


def test_what_one_person_asked_for_opens_no_login_of_another(rig):
    """The word is for its person's own sessions only."""
    rig.world.add(rig.world.bob)
    with asked_by(AskedBy(rig.world.alice.id, (CLAUDE_CODE_TOKEN,))):
        session = rig.start(
            rig.world.bob, context=rig.for_service("engine", rig.world.bob)
        )
    session = rig.wait(session.id, SessionState.IDLE)
    assert session.credential == ORGANISATION
    _nothing_reached_a_sandbox(rig)


# -- what follows from the call of a session's agent -------------------------------


def _by_key(user: PrincipalRecord) -> CallContext:
    """A call with the session key of one of ``user``'s sessions, once its scope
    was checked (the work service's own calls after a tool of the agent)."""
    return replace(for_user(user), audience=AGENT_SESSION_AUDIENCE)


def _next(rig: Rig, session: Session, **options: Any) -> Session:
    """The start that the call of ``session``'s agent causes."""
    call = _by_key(rig.world.alice)
    with rig.as_(rig.world.alice, call):
        asked = rig.service.agent_asks(session.id)
    with rig.as_(rig.world.alice, call), follows(asked):
        started = rig.start(context=call, **options)
    return rig.wait(started.id, SessionState.IDLE, SessionState.FAILED)


def _order(rig: Rig, *entries: str) -> None:
    with rig.as_(rig.world.alice):
        rig.service.logins.set_order(CLAUDE_CODE_TOKEN, list(entries))


def _is(rig: Rig, login_id: str, state: LoginState, **fields: Any) -> None:
    store = rig.service.logins.store
    store.put_login(store.get_login(login_id).but(state=state, **fields))


def test_what_follows_from_an_agents_call_runs_on_the_login_of_its_session(rig):
    """On that login, not on the first of the order; and so on, call after call."""
    first = rig.world.add(rig.world.alice, "First")
    used = rig.world.add(rig.world.alice, "Used")
    _order(rig, ORGANISATION, first.id, used.id)
    session = rig.started(credential=used.id)

    second = _next(rig, session)
    third = _next(rig, second)

    assert [s.credential for s in (second, third)] == [used.id, used.id]
    assert {s.owner for s in (second, third)} == {rig.world.alice.id}
    assert rig.delivery.launched == []


def test_what_follows_from_the_call_of_an_agent_on_the_key_runs_on_the_key(rig):
    session = rig.started()
    rig.world.add(rig.world.alice)  # her own start would run on it

    assert _next(rig, session).credential == ORGANISATION
    assert rig.delivery.launched_logins == []


def test_an_agents_call_whose_login_is_gone_starts_on_no_other_key(rig):
    login = rig.world.add(rig.world.alice)
    session = rig.started()
    with rig.as_(rig.world.alice):
        rig.service.logins.remove_login(login.id)

    refused = _next(rig, session)

    [error] = rig.errors(refused.id)
    assert (error["code"], error["message"]) == ("no_credential", LOGIN_GONE)
    assert rig.delivery.launched == [] and rig.held(refused.id) == {}


def test_an_agents_call_whose_login_is_gone_runs_on_another_login_of_the_person(rig):
    """Never on the organisation's key, not even when their order names it first."""
    login = rig.world.add(rig.world.alice, "Used")
    other = rig.world.add(rig.world.alice, "Other")
    session = rig.started(credential=login.id)
    with rig.as_(rig.world.alice):
        rig.service.logins.remove_login(login.id)
    _order(rig, ORGANISATION, other.id)

    assert _next(rig, session).credential == other.id
    assert rig.delivery.launched == []


@pytest.mark.parametrize(
    "state, code, says",
    [
        (LoginState.OUT, "usage_limit", "Usage limit"),
        (LoginState.REJECTED, "no_credential", "paste a token again in"),
    ],
)
def test_an_agents_call_whose_login_has_no_room_starts_on_no_other_key(
    rig, state, code, says
):
    login = rig.world.add(rig.world.alice)
    session = rig.started()
    _order(rig, login.id, ORGANISATION)
    until = rig.service.clock.now() + timedelta(hours=2)
    _is(rig, login.id, state, **({"out_until": until} if code == "usage_limit" else {}))

    call = _by_key(rig.world.alice)
    with rig.as_(rig.world.alice, call):
        asked = rig.service.agent_asks(session.id)
        with follows(asked):
            started = rig.start(context=call)
    wait_for(lambda: rig.errors(started.id), what="its refusal")

    [error] = rig.errors(started.id)
    assert error["code"] == code and says in error["message"]
    assert rig.delivery.launched == [] and rig.held(started.id) == {}


def test_an_agents_call_where_logins_are_not_offered_any_more_starts_on_no_key(rig):
    rig.world.add(rig.world.alice)
    session = rig.started()
    rig.world.offers.logins = False

    refused = _next(rig, session)

    [error] = rig.errors(refused.id)
    assert (error["code"], error["message"]) == ("login_not_offered", NOT_OFFERED)
    assert rig.delivery.launched == []


def test_what_follows_from_a_work_agents_session_keeps_the_rule_of_its_account(rig):
    login = rig.world.add(rig.world.alice)
    session = rig.start(context=_agent(rig, rig.world.alice))
    session = rig.wait(session.id, SessionState.IDLE)

    after = _next(rig, session)

    assert (after.credential, after.started_by) == (login.id, session.started_by)
    assert after.started_by is not None


def test_only_the_owner_of_the_session_asks_and_only_with_a_session_key(rig):
    """An agent, a module or a request names no other person: the session's own
    record and the verified call have to agree."""
    login = rig.world.add(rig.world.alice)
    session = rig.started()

    def asks(context: CallContext) -> AskedBy | None:
        with use_call_context(replace(context, container=rig.ws)):
            return rig.service.agent_asks(session.id)

    alice, bob = rig.world.alice, rig.world.bob
    assert asks(_by_key(alice)) == AskedBy(
        alice.id, (CLAUDE_CODE_TOKEN,), login=login.id
    )
    assert asks(_by_key(bob)) is None
    assert asks(for_user(alice)) is None
    for caller in NOT_IN_PERSON.values():
        context = caller(rig, alice)
        if context.audience != AGENT_SESSION_AUDIENCE:
            assert asks(context) is None
    with rig.as_(alice, _by_key(alice)):
        assert rig.service.agent_asks("session-unknown") is None


def test_what_an_agent_asked_for_is_for_its_person_and_its_own_call_only(rig):
    alice, bob = rig.world.alice, rig.world.bob
    asked = AskedBy(alice.id, (CLAUDE_CODE_TOKEN,), login="a-login")
    with rig.as_(alice, _by_key(alice)), follows(asked):
        assert current_asked() == asked
        with rig.as_(alice, rig.for_service("engine", alice)):  # a landing's step
            assert current_asked() == asked
        with rig.as_(bob):
            assert current_asked() is None
        with rig.as_(alice, _agent(rig, alice)):  # a coordinator that it wakes
            assert current_asked() is None
        with follows(None):
            assert current_asked() is None
    with rig.as_(alice, _by_key(alice)):
        assert current_asked() is None


def test_a_session_key_alone_opens_no_login(rig):
    """The call of an agent is not its person's own call, whatever they have."""
    rig.world.add(rig.world.alice)
    session = rig.start(context=_by_key(rig.world.alice))
    assert rig.wait(session.id, SessionState.IDLE).credential == ORGANISATION


# -- no key at all -----------------------------------------------------------------


def test_with_no_key_at_all_the_person_is_told_to_connect_a_login(rig):
    rig.delivery.unusable.add(ORG_KEY)
    session = rig.start()
    rig.wait(session.id, SessionState.FAILED)
    [error] = rig.errors(session.id)
    assert (error["code"], error["message"]) == (
        "no_credential",
        NO_KEY + CONNECT_LOGIN,
    )
    assert "Account › Logins" in error["message"]
    assert KEY_ENV not in rig.held(session.id)


def test_a_profile_with_no_key_tells_a_person_with_no_login_to_connect_one(rig):
    session = rig.start(profile_id=LOGIN_ONLY.id)
    rig.wait(session.id, SessionState.FAILED)
    assert rig.errors(session.id)[0]["message"] == NO_KEY + CONNECT_LOGIN


def test_where_a_login_cannot_help_the_person_is_told_to_ask_for_the_key(rig):
    rig.delivery.unusable.add(ORG_KEY)
    rig.world.offers.logins = False
    session = rig.start()
    rig.wait(session.id, SessionState.FAILED)
    assert rig.errors(session.id)[0]["message"] == NO_KEY + ASK_FOR_THE_KEY


def test_a_program_that_takes_no_login_names_the_secret_it_misses(rig):
    rig.delivery.unusable.add(ORG_KEY)
    session = rig.start(profile_id=KEY_ONLY.id)
    rig.wait(session.id, SessionState.FAILED)
    [error] = rig.errors(session.id)
    assert error["code"] == "start_failed" and ORG_KEY in error["message"]


# -- a work agent for its person: their own login ----------------------------------


def _agent(rig: Rig, user: PrincipalRecord, form: str = "coordinator") -> CallContext:
    """A work agent's account acting for user: their project coordinator,
    or their Master. Only the work service makes such an account (with its own
    policy, tested with the work service): here the call carries its name (as
    its delegation does), on an account that may run sessions. A session it
    starts records the account and that name (started_by, started_by_name)."""
    name = (
        coordinator_account_name("org-1", user.id, "project:3")
        if form == "coordinator"
        else master_account_name("org-1", user.id)
    )
    context = rig.for_service(f"agent-{form}", user)
    return replace(context, principal=replace(context.principal, name=name))


@pytest.mark.parametrize("form", ["coordinator", "master"])
def test_a_work_agent_runs_on_its_persons_own_login(rig, form):
    """Each person's agents use that person's own login, so each person's use of
    the model shows on their own key: never the organisation's, even first in
    their order."""
    login = rig.world.add(rig.world.alice)
    with rig.as_(rig.world.alice):
        rig.service.logins.set_order(CLAUDE_CODE_TOKEN, [ORGANISATION, login.id])
    session = rig.start(context=_agent(rig, rig.world.alice, form))
    session = rig.wait(session.id, SessionState.IDLE)
    assert session.credential == login.id
    assert rig.held(session.id) == {LOGIN_ENV: f"login:{login.id}"}


def test_a_work_agent_whose_person_has_no_login_is_refused_saying_why(rig):
    session = rig.start(context=_agent(rig, rig.world.alice))
    rig.wait(session.id, SessionState.FAILED, SessionState.STOPPED)
    [error] = rig.errors(session.id)
    assert error["code"] == "no_credential"
    assert AGENTS_LOGIN in error["message"]
    _nothing_reached_a_sandbox(rig)
    assert KEY_ENV not in rig.held(session.id)


def test_a_work_agent_where_logins_are_not_offered_is_refused(rig):
    rig.world.add(rig.world.alice)
    rig.world.offers.logins = False
    session = rig.start(context=_agent(rig, rig.world.alice))
    rig.wait(session.id, SessionState.FAILED, SessionState.STOPPED)
    assert [e["code"] for e in rig.errors(session.id)] == ["login_not_offered"]
    _nothing_reached_a_sandbox(rig)


def test_a_work_agents_session_on_the_key_moves_to_its_persons_login(rig):
    """A session recorded on the organisation's key (started before this rule)
    resumes on its person's own login."""
    session = rig.started(credential=ORGANISATION)
    _stop(rig, session.id)
    login = rig.world.add(rig.world.alice)
    with rig.as_(rig.world.alice, _agent(rig, rig.world.alice)):
        rig.service.resume(session.id)
    resumed = rig.wait(session.id, SessionState.IDLE)
    assert resumed.credential == login.id


def _resume_refused(rig: Rig, session_id: str, **options: Any) -> str:
    """The resume ends refused (at once, or when its agent starts): the reason,
    the error it records. The session was stopped before: its state alone does
    not tell the refusal has come, a new error does."""
    before = len(rig.errors(session_id))
    try:
        rig.service.resume(session_id, **options)
    except CredentialRefused as refused:
        return str(refused)
    deadline = time.monotonic() + 30
    while len(rig.errors(session_id)) == before:
        assert time.monotonic() < deadline, "the resume was not refused"
        time.sleep(0.05)
    rig.wait(session_id, SessionState.FAILED, SessionState.STOPPED)
    return rig.errors(session_id)[-1]["message"]


def test_a_work_agent_s_refusal_says_what_is_true_of_its_person_s_logins(rig):
    """It never says that the person has no login when they have one: asked to
    run on the organisation's key, it says so; a login that cannot run it is
    named, with its state; only with none of the kind does it say there is none."""
    login = rig.world.add(rig.world.alice, "Work")
    session = rig.start(context=_agent(rig, rig.world.alice))
    rig.wait(session.id, SessionState.IDLE)
    _stop(rig, session.id)
    with rig.as_(rig.world.alice):
        asked = _resume_refused(rig, session.id, credential=ORGANISATION)
    assert "asked to run on the organisation's key" in asked
    assert "no login" not in asked

    logins = rig.service.logins
    logins.store.put_login(
        logins.store.get_login(login.id).but(state=LoginState.REJECTED)
    )
    with rig.as_(rig.world.alice):
        unusable = _resume_refused(rig, session.id)
    assert "'Work' is rejected" in unusable and "no login" not in unusable

    with rig.as_(rig.world.alice):
        logins.remove_login(login.id)
        none = _resume_refused(rig, session.id)
    assert "You have no login of the kind its program takes" in none
    assert CLAUDE_CODE_TOKEN in none


def test_a_work_agents_session_resumed_by_its_owner_in_person_keeps_the_rule(rig):
    """The rule is the session's (its started_by), not the caller's: its owner
    may not resume it in person on the organisation's key, and with no login of
    theirs, no caller resumes it."""
    login = rig.world.add(rig.world.alice)
    session = rig.start(context=_agent(rig, rig.world.alice))
    session = rig.wait(session.id, SessionState.IDLE)
    assert session.started_by is not None and session.credential == login.id
    _stop(rig, session.id)
    with rig.as_(rig.world.alice):
        why = _resume_refused(rig, session.id, credential=ORGANISATION)
    assert AGENTS_LOGIN in why
    assert KEY_ENV not in rig.held(session.id)
    with rig.as_(rig.world.alice):
        rig.service.logins.remove_login(login.id)
    for context in (None, _agent(rig, rig.world.alice)):
        with rig.as_(rig.world.alice, context):
            why = _resume_refused(rig, session.id)
        assert AGENTS_LOGIN in why
        assert KEY_ENV not in rig.held(session.id)


def _no_login(why: str) -> bool:
    """The refusal of a work agent whose program takes no personal login: it names
    the profile and its program."""
    said = AGENTS_NO_LOGIN.format(profile=KEY_ONLY.name, program=KEY_ONLY.id)
    return why == said or said in why


def test_a_work_agent_whose_program_takes_no_login_is_refused_and_never_on_the_key(rig):
    """A coordinator's or a Master's program takes no personal login: its start is
    refused, saying why, and it never runs on the organisation's key, even with a
    login of its person's (of another program). A person's own session of that
    program still runs on the key."""
    rig.world.add(rig.world.alice)
    session = rig.start(context=_agent(rig, rig.world.alice), profile_id=KEY_ONLY.id)
    rig.wait(session.id, SessionState.FAILED, SessionState.STOPPED)
    [error] = rig.errors(session.id)
    assert error["code"] == "no_credential"
    assert _no_login(error["message"]), error["message"]
    assert KEY_ENV not in rig.held(session.id)
    _nothing_reached_a_sandbox(rig)

    own = rig.started(profile_id=KEY_ONLY.id)
    assert own.credential == ORGANISATION
    assert rig.held(own.id) == {KEY_ENV: f"secret:{ORG_KEY}"}


def test_a_work_agents_session_whose_program_takes_no_login_is_never_resumed_on_the_key(
    rig,
):
    """The rule is the session's: a session of that program that a work agent's
    account started (before this rule: on the key) is never resumed on the key, by
    its owner in person or by the account; and a person's own session of it that a
    work agent's account resumes is refused too."""
    agent = _agent(rig, rig.world.alice)
    before = rig.started(profile_id=KEY_ONLY.id)
    _stop(rig, before.id)
    stored = rig.service.store.get_session(before.id)
    rig.service.store.put_session(
        replace(
            stored,
            started_by=agent.principal.id,
            started_by_name=agent.principal.name,
        )
    )
    for context in (None, agent):
        with rig.as_(rig.world.alice, context):
            assert _no_login(_resume_refused(rig, before.id))
    own = rig.started(profile_id=KEY_ONLY.id)
    _stop(rig, own.id)
    with rig.as_(rig.world.alice, agent):
        assert _no_login(_resume_refused(rig, own.id))


def test_a_work_agents_session_whose_program_takes_no_login_is_not_moved_to_the_key(
    rig,
):
    """The runner's own start of the agent (a recovery, a move: ``moving``) follows
    the session's rule too: refused, never the organisation's key."""
    session = rig.start(context=_agent(rig, rig.world.alice), profile_id=KEY_ONLY.id)
    session = rig.wait(session.id, SessionState.FAILED, SessionState.STOPPED)
    for moving in (False, True):
        with pytest.raises(CredentialRefused) as refused:
            rig.service.session_credentials.choose(
                session,
                KEY_ONLY,
                None,
                rig.for_service("engine", rig.world.alice),
                moving=moving,
            )
        assert _no_login(str(refused.value))


def _iam_elsewhere(monkeypatch: pytest.MonkeyPatch) -> None:
    """IAM as a client in another process gives it: no record to name an id by
    (no resolve_principal). A call's own name stays."""
    from naas_abi_core.services.agent_session import AgentSessionService as module

    monkeypatch.setattr(module, "principal_name", lambda principal, iam: principal.name)


def test_with_iam_elsewhere_a_work_agents_session_keeps_the_rule(rig, monkeypatch):
    """The start records the account's name, which its delegation carries: an
    IAM that cannot name the id later (another process, an account deleted)
    still gives the rule at a resume by its owner in person."""
    _iam_elsewhere(monkeypatch)
    login = rig.world.add(rig.world.alice)
    session = rig.start(context=_agent(rig, rig.world.alice))
    session = rig.wait(session.id, SessionState.IDLE)
    assert session.credential == login.id
    assert session.started_by_name == coordinator_account_name(
        "org-1", rig.world.alice.id, "project:3"
    )
    _stop(rig, session.id)
    with rig.as_(rig.world.alice):
        why = _resume_refused(rig, session.id, credential=ORGANISATION)
    assert AGENTS_LOGIN in why
    assert KEY_ENV not in rig.held(session.id)


def test_a_session_whose_account_was_not_named_at_its_start_fails_closed(
    rig, monkeypatch
):
    """An account acting for a person that neither its call nor IAM names: its
    session counts as a work agent's, so it runs on its person's own login, or
    is refused (never the organisation's key)."""
    _iam_elsewhere(monkeypatch)
    unnamed = rig.for_service("agent-unnamed", rig.world.alice)
    unnamed = replace(unnamed, principal=replace(unnamed.principal, name=None))
    try:
        session = rig.start(context=unnamed, credential=ORGANISATION)
    except CredentialRefused as refused:
        assert AGENTS_LOGIN in str(refused)
        return
    failed = rig.wait(session.id, SessionState.FAILED, SessionState.STOPPED)
    assert failed.started_by is not None and failed.started_by_name is None
    assert AGENTS_LOGIN in rig.errors(session.id)[-1]["message"]
    assert KEY_ENV not in rig.held(session.id)


# -- a removed or replaced token stops its agents ----------------------------------


@pytest.mark.parametrize("how", ["removed", "replaced"])
def test_a_removed_or_replaced_token_stops_its_sessions_at_once(rig, how):
    login = rig.world.add(rig.world.alice)
    on_login = rig.started(credential=login.id)
    on_key = rig.started(credential=ORGANISATION)
    with rig.as_(rig.world.alice):
        if how == "removed":
            rig.service.logins.remove_login(login.id)
        else:
            rig.service.logins.replace_token(login.id, fake_token("r"))
    stopped = rig.wait(on_login.id, SessionState.STOPPED)
    errors = rig.errors(stopped.id)
    assert [e["code"] for e in errors] == ["login_removed"]
    assert errors[0]["reason"] == how
    assert on_login.id in rig.delivery.revoked
    assert rig.held(on_login.id) == {}
    # The session on the key goes on.
    assert rig.service.store.get_session(on_key.id).state == SessionState.IDLE
    assert rig.held(on_key.id) == {KEY_ENV: f"secret:{ORG_KEY}"}
    # Its owner resumes it on another credential.
    with rig.as_(rig.world.alice):
        rig.service.resume(on_login.id, credential=ORGANISATION)
    assert rig.wait(on_login.id, SessionState.IDLE).credential == (ORGANISATION)


def test_a_prompt_after_the_offer_of_logins_ends_stops_the_agent(rig):
    login = rig.world.add(rig.world.alice)
    session = rig.started(credential=login.id)
    rig.world.offers.logins = False
    with rig.as_(rig.world.alice):
        rig.service.prompt(session.id, "hello")
    rig.wait(session.id, SessionState.STOPPED)
    assert [e["code"] for e in rig.errors(session.id)] == ["login_not_offered"]
    assert rig.held(session.id) == {}
    assert of_kind(rig.service, session.id, EventKind.TURN_START) == []


# -- the token search --------------------------------------------------------------


def test_the_token_is_in_no_event_document_activity_entry_log_or_error(rig):
    token = fake_token("q")
    with captured_logs() as lines:
        login = rig.world.add(rig.world.alice, "Searched", token)
        session = rig.started(credential=login.id)
        bobs_try: list[str] = []
        try:
            rig.start(rig.world.bob, credential=login.id)
        except Exception as exc:  # noqa: BLE001 - its text is searched
            bobs_try.append(f"{type(exc).__name__}: {exc}")
        with rig.as_(rig.world.alice):
            rig.service.logins.replace_token(login.id, fake_token("z"))
        rig.wait(session.id, SessionState.STOPPED)
    texts = {
        "events": json.dumps(
            [asdict(e) for e in events(rig.service, session.id)], default=str
        ),
        "session": json.dumps(
            session_to_data(rig.service.store.get_session(session.id)), default=str
        ),
        "activity": repr(rig.world.activity.events),
        "audit": json.dumps([repr(e) for e in rig.world.events.emitted]),
        "logs": "\n".join(lines),
        "errors": "\n".join(bobs_try),
        "delivery": repr(rig.delivery.launched_logins)
        + repr(rig.delivery.held)
        + repr(rig.delivery.login_tokens),
    }
    found = sorted(name for name, text in texts.items() if token in text)
    assert found == []
    assert bobs_try and "not found" in bobs_try[0]


def test_a_session_on_a_login_shows_its_id_never_a_value(rig):
    token = fake_token("v")
    login = rig.world.add(rig.world.alice, "Shown", token)
    session = rig.started(credential=login.id)
    with rig.as_(rig.world.alice):
        shown = rig.service.get(session.id)
    assert shown.credential == login.id
    assert (token in repr(shown)) is False


def test_the_choice_waits_for_nothing_in_a_running_session(rig):
    """Two starts at once on one login: both run on it."""
    login = rig.world.add(rig.world.alice)
    first = rig.start(credential=login.id)
    second = rig.start(credential=login.id)
    for session in (first, second):
        rig.wait(session.id, SessionState.IDLE)
    wait_for(lambda: len(rig.delivery.launched_logins) == 2, what="two launches")


# -- over NATS ---------------------------------------------------------------------


@pytest.fixture
def served(rig) -> Iterator[Served]:
    with nats_server() as url:
        served = Served(rig.service, url)
        try:
            yield served
        finally:
            served.stop()


def test_over_nats_a_start_and_a_resume_name_the_credential(rig, served):
    login = rig.world.add(rig.world.alice)
    client = served.client("api")
    with rig.as_(rig.world.alice):
        session = client.start(
            workspace_id="ws-1", profile_id=ON_KEY_OR_LOGIN.id, credential=login.id
        )
    assert session.credential is None  # chosen when the agent starts
    started = rig.wait(session.id, SessionState.IDLE)
    assert started.credential == login.id
    with rig.as_(rig.world.alice):
        assert client.get(session.id).credential == login.id
    _stop(rig, session.id)
    with rig.as_(rig.world.alice):
        client.resume(session.id, credential=ORGANISATION)
    assert rig.wait(session.id, SessionState.IDLE).credential == ORGANISATION


def test_over_nats_another_users_login_is_not_found(rig, served):
    alices = rig.world.add(rig.world.alice)
    client = served.client("api")
    with rig.as_(rig.world.bob), pytest.raises(LoginNotFoundError) as refused:
        client.start(
            workspace_id="ws-1", profile_id=ON_KEY_OR_LOGIN.id, credential=alices.id
        )
    assert str(refused.value) == f"Login {alices.id} not found"
    bobs_session = rig.started(rig.world.bob, credential=ORGANISATION)
    _stop(rig, bobs_session.id)
    with rig.as_(rig.world.bob), pytest.raises(LoginNotFoundError):
        client.resume(bobs_session.id, credential=alices.id)
    _nothing_reached_a_sandbox(rig)


def test_over_nats_the_refusals_keep_their_codes(rig, served):
    login = rig.world.add(rig.world.alice)
    client = served.client("api")
    rig.world.offers.logins = False
    with rig.as_(rig.world.alice):
        with pytest.raises(LoginsNotOfferedError):
            client.start(
                workspace_id="ws-1", profile_id=ON_KEY_OR_LOGIN.id, credential=login.id
            )
        with pytest.raises(CredentialNotAvailableError):
            client.start(
                workspace_id="ws-1", profile_id=LOGIN_ONLY.id, credential=ORGANISATION
            )
    _nothing_reached_a_sandbox(rig)


def test_over_nats_a_modules_delegation_cannot_name_a_login(rig, served):
    """The engine's delegation for Alice (a module host's, a schedule's) is
    not Alice in person; Nexus's (``api``) is."""
    login = rig.world.add(rig.world.alice)
    rig.account("engine")
    client = served.client("engine")
    with rig.as_(rig.world.alice), pytest.raises(LoginNotInPersonError):
        client.start(
            workspace_id="ws-1", profile_id=ON_KEY_OR_LOGIN.id, credential=login.id
        )
    _nothing_reached_a_sandbox(rig)


# -- in person ---------------------------------------------------------------------


def _ctx(**fields: Any) -> CallContext:
    return CallContext(**fields)


ALICE = Principal(id="u-alice", kind="user")
API = Principal(id="sa-api", kind="service_account", name="api")
ENGINE = Principal(id="sa-engine", kind="service_account", name="engine")


@pytest.mark.parametrize(
    ("context", "expected"),
    [
        (_ctx(principal=ALICE), True),  # her own session token
        (_ctx(principal=API, on_behalf_of=ALICE), True),  # Nexus in process
        (
            _ctx(principal=API, on_behalf_of=ALICE, audience="abi:delegated:agent"),
            True,  # Nexus over NATS
        ),
        (_ctx(principal=ENGINE, on_behalf_of=ALICE), False),
        (
            _ctx(principal=ENGINE, on_behalf_of=ALICE, audience="abi:delegated:agent"),
            False,  # a module host's delegation
        ),
        (
            _ctx(principal=API, on_behalf_of=ALICE, audience="abi:delegated:api-key"),
            False,  # her personal API key: a script
        ),
        (
            _ctx(principal=ALICE, audience="abi:delegated:api-key"),
            False,
        ),
        (
            _ctx(principal=API, on_behalf_of=ALICE, audience="abi:delegated:coding"),
            False,  # a coding agent's key
        ),
        (_ctx(principal=API, on_behalf_of=ALICE, scope=()), False),  # narrowed
        (_ctx(principal=API, on_behalf_of=ALICE, delegated_token="t"), False),
        (_ctx(principal=API), False),  # api for no one
        (_ctx(principal=API, on_behalf_of=Principal(id="u-bob", kind="user")), False),
    ],
)
def test_in_person(context, expected):
    assert in_person(context, "u-alice") is expected
