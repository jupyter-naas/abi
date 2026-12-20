"""A person's own logins, in process, with a real IAM: the token checks, the
vendor's check at an add, the order, the usage readings, ``open_login`` and who
may act on a login."""

from __future__ import annotations

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.adapters.agent_session_nats_contract import (
    OPERATIONS,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
    LoginSealerAesGcmAdapter,
    SealingKeyInMemory,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    ACKNOWLEDGEMENT_VERSION,
    CLAUDE_CODE_TOKEN,
    MAX_TOKEN,
    ORGANISATION,
    TOKEN_CHECKS_PER_MINUTE,
    AcknowledgementRequiredError,
    InvalidLoginError,
    LoginNameTakenError,
    LoginNotFoundError,
    LoginNotUsableError,
    Logins,
    LoginsNotOfferedError,
    LoginState,
    LoginToken,
    TokenCheckFailedError,
    TokenRejectedError,
    TooManyTokenChecksError,
    UsageStatus,
)
from naas_abi_core.services.agent_session.LoginService import (
    LOGIN_ADDED,
    LOGIN_REMOVED,
    LOGIN_TOKEN_REPLACED,
)
from naas_abi_core.services.agent_session.tests.login_support import (
    fake_token,
    login_world,
)
from naas_abi_core.services.agent_session.tests.machine_support import as_user
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError


@pytest.fixture
def world(tmp_path):
    return login_world(tmp_path)


def add(world, token, *, acknowledged=ACKNOWLEDGEMENT_VERSION, name="Mine", user=None):
    with as_user(user or world.alice):
        return world.service.logins.add_login(
            CLAUDE_CODE_TOKEN, name, token, acknowledged=acknowledged
        )


# -- an add ----------------------------------------------------------------------


def test_an_add_checks_the_token_seals_it_and_shows_metadata_only(world):
    login = world.add(world.alice)
    assert login.state == LoginState.OK and login.owner == world.alice.id
    assert login.sealed is None  # never leaves the service
    assert login.reading is not None and login.reading.window("five_hour") is not None
    assert login.usage_available is True
    assert world.usage.calls == [CLAUDE_CODE_TOKEN]  # one check
    stored = world.service.logins.store.get_login(login.id)
    assert stored.sealed is not None and stored.key_id == login.key_id
    assert world.token_of(world.alice, login.id).reveal() == fake_token()
    with as_user(world.alice):
        listed = world.service.logins.list_logins()
    assert [x.id for x in listed.logins] == [login.id]
    assert listed.orders[CLAUDE_CODE_TOKEN] == (login.id,)  # no organisation


@pytest.mark.parametrize(
    "token",
    [
        "",
        " " + "a" * 40,
        "a" * 20 + " " + "a" * 20,
        "a" * 40 + "\n",
        "a" * 20 + "\t" + "a" * 20,
        "a" * 20 + "\x00" + "a" * 20,
        "a" * (MAX_TOKEN + 1),
    ],
)
def test_a_token_that_is_empty_has_a_space_or_is_too_long_is_refused(world, token):
    with pytest.raises(InvalidLoginError) as refused:
        add(world, token)
    assert "a" * 20 not in str(refused.value)
    assert world.usage.calls == []  # no vendor call
    assert world.service.logins.store.logins_of(world.alice.id) == []


def test_a_token_of_4096_characters_is_taken(world):
    assert add(world, "a" * MAX_TOKEN).state == LoginState.OK


def test_a_rejected_token_is_not_stored(world):
    world.usage.status = UsageStatus.REJECTED
    with pytest.raises(TokenRejectedError, match="Token rejected"):
        add(world, fake_token())
    assert world.service.logins.store.logins_of(world.alice.id) == []
    assert (
        world.service.logins.store.get_order(world.alice.id, CLAUDE_CODE_TOKEN) is None
    )
    assert world.activity.events == []


def test_no_answer_stores_nothing_and_asks_to_try_again(world):
    world.usage.status = UsageStatus.UNAVAILABLE
    with pytest.raises(TokenCheckFailedError, match="try again"):
        add(world, fake_token())
    assert world.service.logins.store.logins_of(world.alice.id) == []


def test_a_token_with_no_usage_scope_is_stored_without_a_reading(world):
    world.usage.status = UsageStatus.NO_SCOPE
    login = add(world, fake_token())
    assert login.state == LoginState.OK
    assert login.reading is None and login.usage_available is False
    assert world.token_of(world.alice, login.id).reveal() == fake_token()


@pytest.mark.parametrize("acknowledged", [None, 0, ACKNOWLEDGEMENT_VERSION + 1])
def test_an_add_needs_the_current_text_confirmed(world, acknowledged):
    with pytest.raises(AcknowledgementRequiredError):
        add(world, fake_token(), acknowledged=acknowledged)
    assert world.usage.calls == []


def test_an_add_needs_the_platform_offer(world):
    world.offers.logins = False
    with pytest.raises(LoginsNotOfferedError):
        add(world, fake_token())
    assert ("logins", None) in world.offers.asked  # the platform's offer
    assert world.usage.calls == []


def test_only_a_person_adds_a_login(world):
    with as_service_account("api"), pytest.raises(PermissionDeniedError):
        world.service.logins.add_login(
            CLAUDE_CODE_TOKEN,
            "Mine",
            fake_token(),
            acknowledged=ACKNOWLEDGEMENT_VERSION,
        )


def test_a_name_is_unique_for_an_owner_case_ignored(world):
    first = world.add(world.alice, "Work")
    with pytest.raises(LoginNameTakenError):
        world.add(world.alice, "WORK")
    world.add(world.bob, "Work")  # another owner's names are theirs
    second = world.add(world.alice, "Home")
    with as_user(world.alice):
        with pytest.raises(LoginNameTakenError):
            world.service.logins.rename_login(second.id, "work")
        assert world.service.logins.rename_login(first.id, "WORK").name == "WORK"
        with pytest.raises(InvalidLoginError):
            world.service.logins.rename_login(first.id, "  ")


def test_an_unknown_kind_is_refused(world):
    with as_user(world.alice), pytest.raises(InvalidLoginError):
        world.service.logins.add_login(
            "another_kind", "Mine", fake_token(), acknowledged=ACKNOWLEDGEMENT_VERSION
        )


# -- the order ----------------------------------------------------------------------


def test_the_order_holds_each_login_once_and_organisation_at_most_once(world):
    one = world.add(world.alice, "One")
    two = world.add(world.alice, "Two")
    bobs = world.add(world.bob, "Bob's")
    logins = world.service.logins
    with as_user(world.alice):
        assert logins.list_logins().orders[CLAUDE_CODE_TOKEN] == (one.id, two.id)
        order = logins.set_order(CLAUDE_CODE_TOKEN, [two.id, ORGANISATION, one.id])
        assert order.entries == (two.id, ORGANISATION, one.id)
        for wrong in (
            [two.id],  # a login left out
            [two.id, one.id, "nope"],  # not a login
            [two.id, one.id, bobs.id],  # another owner's
            [two.id, one.id, one.id],
            [two.id, one.id, ORGANISATION, ORGANISATION],
        ):
            with pytest.raises(InvalidLoginError):
                logins.set_order(CLAUDE_CODE_TOKEN, wrong)
        logins.remove_login(two.id)
        assert logins.list_logins().orders[CLAUDE_CODE_TOKEN] == (ORGANISATION, one.id)
        three = world.add(world.alice, "Three")
        assert logins.list_logins().orders[CLAUDE_CODE_TOKEN] == (
            ORGANISATION,
            one.id,
            three.id,
        )


# -- replace, remove ---------------------------------------------------------------


def test_a_new_token_is_checked_and_sealed_again(world):
    login = world.add(world.alice)
    before = world.service.logins.store.get_login(login.id)
    world.clock.advance(10)
    with as_user(world.alice):
        replaced = world.service.logins.replace_token(login.id, fake_token("y"))
    after = world.service.logins.store.get_login(login.id)
    assert after.sealed.nonce != before.sealed.nonce
    assert replaced.token_set_at > login.token_set_at
    assert world.token_of(world.alice, login.id).reveal() == fake_token("y")
    world.usage.status = UsageStatus.REJECTED
    with as_user(world.alice), pytest.raises(TokenRejectedError):
        world.service.logins.replace_token(login.id, fake_token("z"))
    assert world.token_of(world.alice, login.id).reveal() == fake_token("y")
    kinds = [e.event_type for e in world.activity.events]
    assert kinds == [LOGIN_ADDED, LOGIN_TOKEN_REPLACED]


def test_a_new_token_and_a_name_taken_change_nothing(world):
    """A rename with a new token is one write: a name taken is refused
    before the vendor's check, and the token stays."""
    world.add(world.alice, "Work")
    login = world.add(world.alice, "Home")
    calls = len(world.usage.calls)
    with as_user(world.alice), pytest.raises(LoginNameTakenError):
        world.service.logins.replace_token(login.id, fake_token("y"), name="work")
    assert len(world.usage.calls) == calls
    stored = world.service.logins.store.get_login(login.id)
    assert stored.name == "Home"
    assert world.token_of(world.alice, login.id).reveal() == fake_token()
    assert LOGIN_TOKEN_REPLACED not in [e.event_type for e in world.activity.events]
    with as_user(world.alice):
        both = world.service.logins.replace_token(
            login.id, fake_token("y"), name="Laptop"
        )
    assert both.name == "Laptop"
    assert world.token_of(world.alice, login.id).reveal() == fake_token("y")


def test_token_checks_are_limited_for_each_owner(world):
    """Each add or token replaced is one vendor call: at most
    ``TOKEN_CHECKS_PER_MINUTE`` of one owner in a minute; one more is refused
    with no vendor call. A refused check counts too; another owner is not
    limited by them; a minute later the owner may check again."""
    login = world.add(world.alice, "First")
    world.usage.status = UsageStatus.REJECTED
    with as_user(world.alice), pytest.raises(TokenRejectedError):
        world.service.logins.replace_token(login.id, fake_token("r"))
    world.usage.status = UsageStatus.OK
    for i in range(TOKEN_CHECKS_PER_MINUTE - 2):
        world.add(world.alice, f"Login {i}")
    calls = len(world.usage.calls)
    with pytest.raises(TooManyTokenChecksError) as refused:
        add(world, fake_token("x"), name="One more")
    assert refused.value.status == 429
    assert refused.value.code == "TOO_MANY_CHECKS"
    with as_user(world.alice), pytest.raises(TooManyTokenChecksError):
        world.service.logins.replace_token(login.id, fake_token("y"))
    assert len(world.usage.calls) == calls
    assert [
        x.name
        for x in world.service.logins.store.logins_of(world.alice.id)
        if x.name == "One more"
    ] == []
    world.add(world.bob, "Bob's")
    world.clock.advance(60)
    world.add(world.alice, "A minute later")


def test_a_removal_deletes_the_sealed_token(world):
    login = world.add(world.alice)
    with as_user(world.alice):
        world.service.logins.remove_login(login.id)
        with pytest.raises(LoginNotFoundError):
            world.service.logins.get_login(login.id)
    with pytest.raises(LoginNotFoundError):
        world.token_of(world.alice, login.id)
    assert world.service.logins.store.logins_of(world.alice.id) == []


def test_the_activity_log_has_add_replace_and_remove_with_metadata_only(world):
    login = world.add(world.alice, "Work")
    with as_user(world.alice):
        world.service.logins.replace_token(login.id, fake_token("y"))
        world.service.logins.remove_login(login.id)
    entries = world.activity.events
    assert [e.event_type for e in entries] == [
        LOGIN_ADDED,
        LOGIN_TOKEN_REPLACED,
        LOGIN_REMOVED,
    ]
    for entry in entries:
        assert entry.actor_id == world.alice.id
        assert entry.attributes == {
            "login_id": login.id,
            "kind": CLAUDE_CODE_TOKEN,
            "name": "Work",
        }


def test_its_listeners_hear_whose_logins_may_run_more(world):
    """An add, a new token and a new order tell the listeners whose logins may run
    more than before (the work service starts again a coordinator refused for want
    of a login); a rename or a removal tells nothing. A listener that fails breaks
    no write."""
    heard: list[str] = []

    def broken(owner: str) -> None:
        raise RuntimeError("a listener that fails")

    world.service.on_logins_changed(broken)
    world.service.on_logins_changed(heard.append)
    login = world.add(world.alice, "Work")
    assert heard == [world.alice.id]
    logins = world.service.logins
    with as_user(world.alice):
        logins.replace_token(login.id, fake_token("y"))
        logins.set_order(CLAUDE_CODE_TOKEN, [ORGANISATION, login.id])
        logins.rename_login(login.id, "Renamed")
        logins.remove_login(login.id)
    assert heard == [world.alice.id] * 3


# -- usage readings -----------------------------------------------------------------


def test_usage_is_read_at_most_once_a_minute(world):
    login = world.add(world.alice)
    logins = world.service.logins
    with as_user(world.alice):
        logins.refresh_usage(login.id)
        assert len(world.usage.calls) == 1  # the add's check is the last reading
        world.clock.advance(59)
        logins.refresh_usage(login.id)
        assert len(world.usage.calls) == 1
        world.clock.advance(2)
        refreshed = logins.refresh_usage(login.id)
        assert len(world.usage.calls) == 2
        assert refreshed.usage_checked_at == world.clock.now()
        logins.refresh_usage(login.id)
        assert len(world.usage.calls) == 2


def test_a_reading_that_is_refused_marks_the_login_rejected(world):
    login = world.add(world.alice)
    world.clock.advance(61)
    world.usage.status = UsageStatus.REJECTED
    with as_user(world.alice):
        assert world.service.logins.refresh_usage(login.id).state == LoginState.REJECTED
    with pytest.raises(LoginNotUsableError):
        world.token_of(world.alice, login.id)
    world.clock.advance(61)
    world.usage.status = UsageStatus.OK
    with as_user(world.alice):
        assert world.service.logins.refresh_usage(login.id).state == LoginState.OK


def test_no_answer_keeps_the_last_reading_with_its_age(world):
    login = world.add(world.alice)
    world.clock.advance(61)
    world.usage.status = UsageStatus.UNAVAILABLE
    with as_user(world.alice):
        kept = world.service.logins.refresh_usage(login.id)
    assert kept.state == LoginState.OK
    assert kept.reading == login.reading  # read_at says how old it is


# -- open_login ---------------------------------------------------------------------


def test_open_login_gives_the_token_to_its_owners_session_only(world):
    login = world.add(world.alice)
    assert world.token_of(world.alice, login.id).reveal() == fake_token()
    for other in (world.bob.id, world.admin.id, "", "engine"):
        with pytest.raises(LoginNotFoundError):
            world.service.logins.open_login(login.id, session_owner=other)
    with pytest.raises(LoginNotFoundError):
        world.service.logins.open_login("nope", session_owner=world.alice.id)


def test_open_login_refuses_a_login_that_is_not_ok(world):
    login = world.add(world.alice)
    store = world.service.logins.store
    for state in (LoginState.OUT, LoginState.REJECTED, LoginState.UNREADABLE):
        current = store.get_login(login.id)
        store.put_login(current.but(state=state))
        with pytest.raises(LoginNotUsableError):
            world.token_of(world.alice, login.id)


def test_a_login_sealed_with_another_key_is_unreadable(world):
    login = world.add(world.alice)
    world.service.logins.sealer = LoginSealerAesGcmAdapter(SealingKeyInMemory())
    world.service.logins.sealer.seal(
        LoginToken(fake_token("k")),
        login_id="x",
        owner="x",
        kind=CLAUDE_CODE_TOKEN,
    )  # the new key exists
    with as_user(world.alice):
        assert world.service.logins.get_login(login.id).state == LoginState.UNREADABLE
    with pytest.raises(LoginNotUsableError):
        world.token_of(world.alice, login.id)
    # Its owner pastes the token again: readable.
    with as_user(world.alice):
        assert (
            world.service.logins.replace_token(login.id, fake_token()).state
            == LoginState.OK
        )
    assert world.token_of(world.alice, login.id).reveal() == fake_token()


# -- who may act ----------------------------------------------------------------------


def test_another_user_or_the_platform_admin_finds_no_login(world):
    login = world.add(world.alice)
    logins = world.service.logins
    for other in (world.bob, world.admin):
        with as_user(other):
            assert logins.list_logins().logins == []
            for call in (
                lambda: logins.get_login(login.id),
                lambda: logins.rename_login(login.id, "Taken"),
                lambda: logins.replace_token(login.id, fake_token("b")),
                lambda: logins.refresh_usage(login.id),
                lambda: logins.remove_login(login.id),
            ):
                with pytest.raises(LoginNotFoundError):
                    call()
            with pytest.raises(InvalidLoginError):
                logins.set_order(CLAUDE_CODE_TOKEN, [login.id])
    assert world.token_of(world.alice, login.id).reveal() == fake_token()
    with as_user(world.alice):
        assert world.service.logins.get_login(login.id).name == "Mine"


def test_no_action_gives_the_token():
    """The port that remote callers reach has no operation that takes or
    gives a token, and no NATS subject is one of those."""
    assert set(Logins.__abstractmethods__) == {
        "list_logins",
        "get_login",
        "rename_login",
        "remove_login",
        "set_order",
        "refresh_usage",
    }
    for in_process in ("add_login", "replace_token", "open_login"):
        assert in_process not in OPERATIONS
    assert not any("token" in op or "open" in op for op in OPERATIONS if "login" in op)
