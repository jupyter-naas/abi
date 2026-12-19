"""Token exchange: narrow, engine-signed tokens, each with its own
audience, derived from an identity that was already verified."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.engine import nats_auth
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.nats_auth import (
    AGENT_AUDIENCE,
    AGENT_SESSION_AUDIENCE,
    API_KEY_AUDIENCE,
    APP_AUDIENCE,
    CODING_AUDIENCE,
    PREVIEW_AUDIENCE,
    RELYING_APP_AUDIENCE,
    SESSION_AUDIENCE,
    InvalidServiceTokenError,
)
from naas_abi_core.engine.nats_identity import token_context
from naas_abi_core.services.iam.IAMPorts import (
    TOKEN_TYPE_ACCESS_TOKEN,
    TOKEN_TYPE_API_KEY,
    TOKEN_TYPE_ID_TOKEN,
    TOKEN_TYPE_JWT,
    TOKEN_TYPE_SESSION,
    IAMConflictError,
    KeyRefusedError,
    PermissionDeniedError,
    TokenExchange,
)
from naas_abi_core.services.iam.tests.iam_harness import graph, statement

QUERY = "triple_store:Query"
INSERT = "triple_store:Insert"
MODULE = "abi:discovery:module/acme/people"
ALL_DELEGATED = nats_auth.DELEGATED_AUDIENCES


def _verify(iam, token, *audiences):
    return iam.verifier(audiences or (AGENT_AUDIENCE,)).verify(token)


def _exchange(iam, **fields):
    """As ``api``: the only account that exchanges for any audience."""
    with as_service_account("api"):
        return iam.exchange_token(TokenExchange(**fields))


def _vouched(iam, user_id, audience, **fields):
    return _exchange(
        iam,
        subject_token=user_id,
        subject_token_type=TOKEN_TYPE_SESSION,
        audience=audience,
        **fields,
    )


@pytest.fixture
def bob(h):
    record = h.user("bob")
    h.grant(record.id, statement("Allow", [QUERY], [graph("*")]))
    return record


@pytest.fixture
def people(h):
    """The module account of acme/people, allowed to insert and query."""
    account = h.service_account("module/acme/people")
    h.grant(account.id, statement("Allow", [QUERY, INSERT], [graph("*")]))
    return account


# -- who may exchange, and from what --------------------------------------------------


def test_api_vouches_for_a_session_user_and_gets_an_agent_token_acting_as_itself(
    h, iam, bob
):
    issued = _vouched(iam, bob.id, AGENT_AUDIENCE)
    claims = _verify(iam, issued.token)
    assert claims.subject == bob.id and claims.kind == "user"
    assert claims.audience == AGENT_AUDIENCE
    assert claims.actor == iam.store.find_service_account("api").id
    assert claims.actor_name == "api"
    assert 0 < claims.lifetime <= 600
    assert claims.since == claims.issued_at


def test_the_exchange_needs_the_requesters_own_iam_action(h, iam, bob, people):
    # A module holds no iam:ExchangeToken; acting for bob changes nothing.
    with h.as_(people), pytest.raises(PermissionDeniedError):
        iam.exchange_token(
            TokenExchange(
                subject_token=bob.id,
                subject_token_type=TOKEN_TYPE_SESSION,
                audience=AGENT_AUDIENCE,
            )
        )
    # A user does not either, not even for their own session.
    with h.as_(bob), pytest.raises(PermissionDeniedError):
        iam.exchange_token(
            TokenExchange(
                subject_token=bob.id,
                subject_token_type=TOKEN_TYPE_SESSION,
                audience=AGENT_AUDIENCE,
            )
        )
    # api acting on behalf of bob is still api: the user's side does not decide.
    with h.as_(actor="api", on_behalf_of=bob):
        assert iam.exchange_token(
            TokenExchange(
                subject_token=bob.id,
                subject_token_type=TOKEN_TYPE_SESSION,
                audience=AGENT_AUDIENCE,
            )
        ).token


def test_only_a_first_party_vouches_for_a_session_user(h, iam, bob):
    # A grant of iam:ExchangeToken alone does not make a module a Nexus.
    module = h.service_account("module/acme/rogue")
    h.grant(module.id, statement("Allow", ["iam:ExchangeToken"], ["*"]))
    with h.as_(module), pytest.raises(PermissionDeniedError, match="first-party"):
        iam.exchange_token(
            TokenExchange(
                subject_token=bob.id,
                subject_token_type=TOKEN_TYPE_SESSION,
                audience=AGENT_AUDIENCE,
            )
        )


def test_a_suspended_or_deleted_user_gets_nothing(h, iam, bob):
    h.admin("suspend_principal", bob.id)
    with pytest.raises(KeyRefusedError):
        _vouched(iam, bob.id, AGENT_AUDIENCE)
    h.admin("resume_principal", bob.id)
    assert _vouched(iam, bob.id, AGENT_AUDIENCE).token


@pytest.mark.parametrize(
    "audience", ["abi:nats", "abi:host:abc", "abi:delegated:other", "abi:anything", ""]
)
def test_only_the_session_and_delegated_audiences_are_issued(h, iam, bob, audience):
    with pytest.raises(ValueError):
        _vouched(iam, bob.id, audience)


def test_a_session_user_may_be_one_iam_has_no_record_of(h, iam):
    # Nexus's own users are not in IAM until they link to an identity provider.
    claims = _verify(iam, _vouched(iam, "nexus-user-1", AGENT_AUDIENCE).token)
    assert claims.subject == "nexus-user-1"


def test_a_vouched_user_is_named_one_plain_id(h, iam):
    for bad in ("", " bob", "bob\n", "x" * 300):
        with pytest.raises(ValueError):
            _vouched(iam, bad, AGENT_AUDIENCE)


# -- engine tokens: only toward a narrower audience --------------------------------------


def _session_token(h, iam, user):
    """What an IdP login yields: an abi:session token (issued as Nexus would)."""
    return _vouched(iam, user.id, SESSION_AUDIENCE).token


def test_a_session_exchanges_to_every_delegated_audience_but_never_back(h, iam, bob):
    session = _session_token(h, iam, bob)
    for audience in (APP_AUDIENCE, PREVIEW_AUDIENCE, CODING_AUDIENCE, API_KEY_AUDIENCE):
        issued = _exchange(
            iam,
            subject_token=session,
            subject_token_type=TOKEN_TYPE_JWT,
            audience=audience,
        )
        claims = _verify(iam, issued.token, audience)
        assert claims.subject == bob.id and claims.actor is None
    with pytest.raises(PermissionDeniedError, match="session"):
        _exchange(
            iam,
            subject_token=session,
            subject_token_type=TOKEN_TYPE_JWT,
            audience=SESSION_AUDIENCE,
        )


def test_a_delegated_token_never_becomes_another_delegated_audience(h, iam, bob):
    app = _exchange(
        iam,
        subject_token=_session_token(h, iam, bob),
        subject_token_type=TOKEN_TYPE_JWT,
        audience=APP_AUDIENCE,
    ).token
    for audience in (SESSION_AUDIENCE, *ALL_DELEGATED):
        with pytest.raises(PermissionDeniedError):
            _exchange(
                iam,
                subject_token=app,
                subject_token_type=TOKEN_TYPE_JWT,
                audience=audience,
            )


def test_a_service_token_is_not_a_subject(h, iam, bob):
    own = iam.issue_service_token("api").token
    with pytest.raises(InvalidServiceTokenError):
        _exchange(
            iam,
            subject_token=own,
            subject_token_type=TOKEN_TYPE_JWT,
            audience=APP_AUDIENCE,
        )
    with pytest.raises(InvalidServiceTokenError):
        _exchange(
            iam,
            subject_token="nonsense",
            subject_token_type=TOKEN_TYPE_JWT,
            audience=APP_AUDIENCE,
        )


def test_an_unknown_subject_token_type_is_refused(h, iam, bob):
    with pytest.raises(ValueError, match="subject_token_type"):
        _exchange(
            iam,
            subject_token=bob.id,
            subject_token_type="urn:made:up",
            audience=APP_AUDIENCE,
        )


# -- the actor of an agent token -------------------------------------------------------------


def test_a_resource_names_the_module_that_acts_for_the_user(h, iam, bob, people):
    issued = _vouched(iam, bob.id, AGENT_AUDIENCE, resource=MODULE)
    claims = _verify(iam, issued.token)
    assert claims.actor == people.id and claims.subject == bob.id
    assert claims.actor_name == "module/acme/people"
    assert claims.resource == MODULE
    # The same resource, spelled as one of its agents, names the same module.
    agent = "abi:discovery:agent/acme/people/summarize"
    assert (
        _verify(iam, _vouched(iam, bob.id, AGENT_AUDIENCE, resource=agent).token).actor
        == people.id
    )


def test_a_resource_that_is_no_module_or_has_no_account_is_refused(h, iam, bob, people):
    for resource in (
        "abi:triple_store:graph/x",
        "abi:discovery:module/acme/ghost",
        "not a name",
    ):
        with pytest.raises((ValueError, KeyRefusedError)):
            _vouched(iam, bob.id, AGENT_AUDIENCE, resource=resource)
    h.admin("suspend_principal", people.id)
    with pytest.raises(KeyRefusedError):
        _vouched(iam, bob.id, AGENT_AUDIENCE, resource=MODULE)


def test_the_context_of_an_agent_token_is_the_module_for_the_user(h, iam, bob, people):
    issued = _vouched(iam, bob.id, AGENT_AUDIENCE, resource=MODULE)
    context = token_context(_verify(iam, issued.token))
    assert context.principal.id == people.id
    assert context.principal.kind == "service_account"
    assert context.on_behalf_of is not None and context.on_behalf_of.id == bob.id
    assert context.audience == AGENT_AUDIENCE
    # Both sides must allow: the module may Insert but bob may not.
    assert iam.authorizer.check(context, QUERY, graph("g")).allowed
    assert not iam.authorizer.check(context, INSERT, graph("g")).allowed


def test_the_module_renews_its_own_delegation_and_nobody_else_does(h, iam, bob, people):
    first = _vouched(iam, bob.id, AGENT_AUDIENCE, resource=MODULE)
    other = h.service_account("module/acme/other")

    def renew(requester):
        with h.as_(requester):
            return iam.exchange_token(
                TokenExchange(
                    subject_token=first.token,
                    subject_token_type=TOKEN_TYPE_JWT,
                    audience=AGENT_AUDIENCE,
                )
            )

    renewed = _verify(iam, renew(people).token)
    original = _verify(iam, first.token)
    assert renewed.subject == bob.id and renewed.actor == people.id
    assert renewed.actor_name == "module/acme/people"
    assert renewed.since == original.since  # the chain keeps its start
    assert renewed.token_id != original.token_id
    with pytest.raises(PermissionDeniedError):
        renew(other)
    with pytest.raises(PermissionDeniedError):
        renew(bob)


def test_renewals_stop_after_eight_hours(h, iam, bob, people):
    first = _vouched(iam, bob.id, AGENT_AUDIENCE, resource=MODULE)
    start = _verify(iam, first.token).issued_at
    later = datetime.fromtimestamp(start, UTC) + timedelta(hours=8, seconds=5)
    iam.tokens._clock = lambda: later
    with h.as_(people), pytest.raises(PermissionDeniedError, match="renew"):
        iam.exchange_token(
            TokenExchange(
                subject_token=first.token,
                subject_token_type=TOKEN_TYPE_JWT,
                audience=AGENT_AUDIENCE,
            )
        )


def test_a_renewal_never_outlives_the_cap(h, iam, bob, people):
    first = _vouched(iam, bob.id, AGENT_AUDIENCE, resource=MODULE)
    start = _verify(iam, first.token).issued_at
    near = datetime.fromtimestamp(start, UTC) + timedelta(hours=7, minutes=58)
    iam.tokens._clock = lambda: near
    with h.as_(people):
        renewed = iam.exchange_token(
            TokenExchange(
                subject_token=first.token,
                subject_token_type=TOKEN_TYPE_JWT,
                audience=AGENT_AUDIENCE,
            )
        )
    cap = start + nats_auth.MAX_DELEGATION_SECONDS
    assert renewed.expires_at <= cap


# -- scope: an exchange only narrows --------------------------------------------------------


READ_ONE = ({"effect": "Allow", "actions": [QUERY], "resources": [graph("one")]},)


def test_a_requested_scope_narrows_the_token(h, iam, bob):
    issued = _vouched(iam, bob.id, AGENT_AUDIENCE, scope=READ_ONE)
    claims = _verify(iam, issued.token)
    assert claims.scope == READ_ONE
    context = token_context(claims)
    # The actor (api) and bob allow it; the token allows graph one only.
    assert iam.authorizer.check(context, QUERY, graph("one")).allowed
    assert not iam.authorizer.check(context, QUERY, graph("two")).allowed


@pytest.mark.parametrize(
    "scope",
    [
        ({"effect": "Deny", "actions": ["*"], "resources": ["*"]},),
        ({"effect": "Allow", "actions": "triple_store:Query", "resources": ["*"]},),
        ({"effect": "Allow", "actions": [QUERY]},),
        ("Allow",),
        tuple(
            {"effect": "Allow", "actions": [QUERY], "resources": ["*"]}
            for _ in range(40)
        ),
    ],
)
def test_a_malformed_scope_is_refused(h, iam, bob, scope):
    with pytest.raises(ValueError, match="scope"):
        _vouched(iam, bob.id, AGENT_AUDIENCE, scope=scope)


def test_a_token_that_is_already_narrowed_is_not_narrowed_again(h, iam, bob):
    session = _vouched(iam, bob.id, SESSION_AUDIENCE, scope=READ_ONE).token
    inherited = _exchange(
        iam,
        subject_token=session,
        subject_token_type=TOKEN_TYPE_JWT,
        audience=APP_AUDIENCE,
    )
    assert _verify(iam, inherited.token, APP_AUDIENCE).scope == READ_ONE
    with pytest.raises(ValueError, match="scope"):
        _exchange(
            iam,
            subject_token=session,
            subject_token_type=TOKEN_TYPE_JWT,
            audience=APP_AUDIENCE,
            scope=({"effect": "Allow", "actions": ["*"], "resources": ["*"]},),
        )


def test_groups_in_a_token_are_only_groups(h, iam, bob):
    """A user's or an account's id in the groups claim must not lend its policies
    (a user's id never lends its policies): only ids of active groups count."""
    admin = h.user("admin")
    h.grant(admin.id, statement("Allow", [INSERT], [graph("*")]))
    sales = h.group("sales")
    h.grant(sales.id, statement("Allow", ["triple_store:ListGraphs"], ["*"]))
    issued = _vouched(
        iam, bob.id, AGENT_AUDIENCE, groups=(admin.id, sales.id, "grp_unknown")
    )
    claims = _verify(iam, issued.token)
    assert set(claims.groups) == {sales.id}
    # Even a token that was forged with them is read as groups only.
    from dataclasses import replace

    from naas_abi_core.engine.call_context import Principal

    forged = Principal(id=bob.id, kind="user", groups=frozenset({admin.id, sales.id}))
    context = replace(token_context(claims), on_behalf_of=forged)
    assert not iam.authorizer.check(context, INSERT, graph("g")).allowed
    # A group that is gone grants nothing, whatever the token says.
    allowed = iam.authorizer.check(
        token_context(claims), "triple_store:ListGraphs", graph("g")
    ).allowed
    assert allowed
    h.admin("delete_group", sales.id)
    assert not iam.authorizer.check(
        token_context(claims), "triple_store:ListGraphs", graph("g")
    ).allowed


# -- identity-provider tokens ---------------------------------------------------------------


class _Idp:
    def __init__(self, principal_id, groups=()):
        self.principal_id, self.groups, self.seen = principal_id, groups, []

    def authenticate_token(self, token, token_type):
        self.seen.append((token, token_type))
        if token != "good":
            raise InvalidServiceTokenError("not a token of a provider")
        return self.principal_id, tuple(self.groups)


def test_an_idp_token_buys_a_session_token_and_nothing_else(h, iam, bob):
    sales = h.group("sales")
    iam.identity_authenticator = idp = _Idp(bob.id, (sales.id,))
    for token_type in (TOKEN_TYPE_ID_TOKEN, TOKEN_TYPE_ACCESS_TOKEN):
        issued = _exchange(
            iam,
            subject_token="good",
            subject_token_type=token_type,
            audience=SESSION_AUDIENCE,
        )
        claims = _verify(iam, issued.token, SESSION_AUDIENCE)
        assert claims.subject == bob.id and claims.kind == "user"
        assert claims.groups == (sales.id,)
        assert claims.actor is None
    assert [t for _, t in idp.seen] == [TOKEN_TYPE_ID_TOKEN, TOKEN_TYPE_ACCESS_TOKEN]
    for audience in ALL_DELEGATED:
        with pytest.raises(PermissionDeniedError):
            _exchange(
                iam,
                subject_token="good",
                subject_token_type=TOKEN_TYPE_ID_TOKEN,
                audience=audience,
            )
    with pytest.raises(InvalidServiceTokenError):
        _exchange(
            iam,
            subject_token="bad",
            subject_token_type=TOKEN_TYPE_ID_TOKEN,
            audience=SESSION_AUDIENCE,
        )


def test_idp_tokens_need_a_configured_identity_service(h, iam, bob):
    with pytest.raises(ValueError, match="identity"):
        _exchange(
            iam,
            subject_token="good",
            subject_token_type=TOKEN_TYPE_ID_TOKEN,
            audience=SESSION_AUDIENCE,
        )


def test_a_suspended_idp_user_gets_no_session(h, iam, bob):
    iam.identity_authenticator = _Idp(bob.id)
    h.admin("suspend_principal", bob.id)
    with pytest.raises(KeyRefusedError):
        _exchange(
            iam,
            subject_token="good",
            subject_token_type=TOKEN_TYPE_ID_TOKEN,
            audience=SESSION_AUDIENCE,
        )


# -- personal keys, coding keys and link grants -------------------------------------------------


def _key(h, user, **fields):
    with h.as_(actor="api", on_behalf_of=user):
        return h.iam.create_key(user.id, **fields)


def _by_key(iam, value, audience=None, **fields):
    return _exchange(
        iam,
        subject_token=value,
        subject_token_type=TOKEN_TYPE_API_KEY,
        audience=audience or API_KEY_AUDIENCE,
        **fields,
    )


def test_a_key_without_an_audience_buys_the_token_of_its_own(h, iam, bob):
    api = _key(h, bob)
    coding = _key(h, bob, audience=CODING_AUDIENCE, resource="env-1")
    for created, audience in ((api, API_KEY_AUDIENCE), (coding, CODING_AUDIENCE)):
        issued = _exchange(
            iam,
            subject_token=created.value,
            subject_token_type=TOKEN_TYPE_API_KEY,
            audience="",
        )
        assert _verify(iam, issued.token, audience).audience == audience
    # Only a requester that may exchange for any audience (api, engine) can
    # leave it out: a narrower one names the audience it was granted.
    with h.as_(actor="module/acme/people"), pytest.raises(PermissionDeniedError):
        iam.exchange_token(
            TokenExchange(
                subject_token=api.value,
                subject_token_type=TOKEN_TYPE_API_KEY,
                audience="",
            )
        )
    # It is only for keys: no other subject has an audience of its own.
    with pytest.raises(ValueError, match="audience"):
        _vouched(iam, bob.id, "")


def test_a_personal_key_is_shown_once_hashed_and_buys_an_api_key_token(h, iam, bob):
    created = _key(h, bob, description="ci")
    assert created.value.startswith(f"abi_pk_{created.record.key_id}_")
    assert created.record.kind == "personal"
    assert created.record.audience == API_KEY_AUDIENCE
    # Personal keys expire: one year at most, by default exactly that.
    assert created.record.expires_at is not None
    life = created.record.expires_at - created.record.created_at
    assert timedelta(days=364) < life <= timedelta(days=366)
    stored = iam.store.get_key(created.record.key_id)
    assert created.value.split("_", 3)[3] not in repr(stored)

    claims = _verify(iam, _by_key(iam, created.value).token, API_KEY_AUDIENCE)
    assert claims.subject == bob.id and claims.kind == "user" and claims.actor is None
    assert iam.store.get_key(created.record.key_id).last_used_at is not None


def test_a_personal_key_cannot_outlive_a_year(h, iam, bob):
    too_long = datetime.now(UTC) + timedelta(days=400)
    with pytest.raises(ValueError, match="year"):
        _key(h, bob, expires_at=too_long)
    fine = _key(h, bob, expires_at=datetime.now(UTC) + timedelta(days=30))
    assert fine.record.expires_at is not None


def test_a_key_scope_narrows_every_token_it_buys(h, iam, bob):
    created = _key(h, bob, scope=READ_ONE)
    claims = _verify(iam, _by_key(iam, created.value).token, API_KEY_AUDIENCE)
    assert claims.scope == READ_ONE
    with pytest.raises(ValueError, match="scope"):
        _by_key(iam, created.value, scope=READ_ONE)  # no widening, no re-narrowing


def test_a_personal_key_reaches_only_its_own_audience(h, iam, bob):
    created = _key(h, bob)
    for audience in (SESSION_AUDIENCE, AGENT_AUDIENCE, APP_AUDIENCE, CODING_AUDIENCE):
        with pytest.raises((PermissionDeniedError, KeyRefusedError)):
            _by_key(iam, created.value, audience)


def test_a_coding_key_is_bound_to_its_environment_and_reaches_coding_only(h, iam, bob):
    created = _key(h, bob, audience=CODING_AUDIENCE, resource="env-1", scope=READ_ONE)
    assert created.record.kind == "personal"
    issued = _by_key(iam, created.value, CODING_AUDIENCE)
    claims = _verify(iam, issued.token, CODING_AUDIENCE)
    assert claims.subject == bob.id and claims.resource == "env-1"
    assert claims.scope == READ_ONE
    with pytest.raises((PermissionDeniedError, KeyRefusedError)):
        _by_key(iam, created.value, API_KEY_AUDIENCE)


def _session_key(h, bob, resource="agent_session/s1/r1", **fields):
    fields.setdefault("expires_at", datetime.now(UTC) + timedelta(hours=8))
    return _key(h, bob, audience=AGENT_SESSION_AUDIENCE, resource=resource, **fields)


def test_an_agent_session_key_is_bound_to_its_session_and_reaches_its_audience_only(
    h, iam, bob
):
    created = _session_key(h, bob, scope=READ_ONE)
    assert created.record.kind == "personal"
    assert created.record.audience == AGENT_SESSION_AUDIENCE
    # Its own audience, named or not.
    for audience in (AGENT_SESSION_AUDIENCE, ""):
        issued = _exchange(
            iam,
            subject_token=created.value,
            subject_token_type=TOKEN_TYPE_API_KEY,
            audience=audience,
        )
        claims = _verify(iam, issued.token, AGENT_SESSION_AUDIENCE)
        assert claims.subject == bob.id and claims.resource == "agent_session/s1/r1"
        assert claims.audience == AGENT_SESSION_AUDIENCE and claims.scope == READ_ONE
    # Never another audience: not a session, not an API key, not a kernel token.
    for audience in (API_KEY_AUDIENCE, SESSION_AUDIENCE, AGENT_AUDIENCE):
        with pytest.raises((PermissionDeniedError, KeyRefusedError, ValueError)):
            _by_key(iam, created.value, audience)
    # Its token is not exchanged further, not even for itself.
    issued = _by_key(iam, created.value, AGENT_SESSION_AUDIENCE)
    for audience in (AGENT_SESSION_AUDIENCE, AGENT_AUDIENCE, API_KEY_AUDIENCE):
        with pytest.raises((PermissionDeniedError, InvalidServiceTokenError)):
            _exchange(
                iam,
                subject_token=issued.token,
                subject_token_type=TOKEN_TYPE_JWT,
                audience=audience,
            )


def test_only_its_key_buys_an_agent_session_token(h, iam, bob):
    """Neither a user a first party vouches for nor a session token becomes an
    agent session's token: a key that the runner minted is the only way."""
    with pytest.raises(PermissionDeniedError):
        _vouched(iam, bob.id, AGENT_SESSION_AUDIENCE, resource="agent_session/s1/r1")
    session = _vouched(iam, bob.id, SESSION_AUDIENCE)
    with pytest.raises(PermissionDeniedError):
        _exchange(
            iam,
            subject_token=session.token,
            subject_token_type=TOKEN_TYPE_JWT,
            audience=AGENT_SESSION_AUDIENCE,
        )


def test_an_agent_session_key_names_its_session_and_expires_within_a_day(h, iam, bob):
    with pytest.raises(ValueError, match="resource"):
        _key(
            h,
            bob,
            audience=AGENT_SESSION_AUDIENCE,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    with pytest.raises(ValueError, match="expire"):
        _key(h, bob, audience=AGENT_SESSION_AUDIENCE, resource="agent_session/s/r")
    with pytest.raises(ValueError, match="one day"):
        _session_key(h, bob, expires_at=datetime.now(UTC) + timedelta(days=2))


def test_a_user_holds_at_most_fifty_agent_session_keys_apart_from_the_others(
    h, iam, bob
):
    for index in range(50):
        _session_key(h, bob, resource=f"agent_session/s{index}/r")
    with pytest.raises(IAMConflictError):
        _session_key(h, bob, resource="agent_session/s50/r")
    # The other kinds keep their own count.
    assert _key(h, bob).value
    assert _key(h, bob, audience=CODING_AUDIENCE, resource="env-1").value
    # A revoked one makes room.
    first = next(
        k for k in h.admin("list_keys", bob.id) if k.audience == AGENT_SESSION_AUDIENCE
    )
    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_key(bob.id, first.key_id)
    assert _session_key(h, bob, resource="agent_session/s50/r").value


def test_keys_for_other_purposes_are_not_the_personal_keys_of_a_user(h, iam, bob):
    _key(h, bob, audience=CODING_AUDIENCE, resource="env-1")
    plain = [
        k
        for k in h.admin("list_keys", bob.id)
        if k.kind == "personal" and k.audience == API_KEY_AUDIENCE
    ]
    assert plain == []
    # Coding and grant keys do not count against the five personal ones.
    for _ in range(5):
        _key(h, bob)
    for index in range(8):
        _key(h, bob, audience=CODING_AUDIENCE, resource=f"env-{index + 2}")
    with pytest.raises(IAMConflictError):
        _key(h, bob)


def test_a_link_grant_opens_one_audience_for_hours_and_is_revocable(h, iam, bob):
    expires = datetime.now(UTC) + timedelta(hours=1)
    grant = _key(
        h,
        bob,
        kind="grant",
        audience=APP_AUDIENCE,
        resource="abi:discovery:app/acme/people/crm",
        scope=(
            {"effect": "Allow", "actions": ["discovery:OpenApp"], "resources": ["*"]},
        ),
        expires_at=expires,
    )
    assert grant.value.startswith("abi_gk_")
    claims = _verify(iam, _by_key(iam, grant.value, APP_AUDIENCE).token, APP_AUDIENCE)
    assert claims.subject == bob.id and claims.audience == APP_AUDIENCE
    assert claims.resource == "abi:discovery:app/acme/people/crm"
    with pytest.raises((PermissionDeniedError, KeyRefusedError)):
        _by_key(iam, grant.value, API_KEY_AUDIENCE)
    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_key(bob.id, grant.record.key_id)
    with pytest.raises(KeyRefusedError):
        _by_key(iam, grant.value, APP_AUDIENCE)


def test_a_grant_lasts_at_most_eight_hours(h, iam, bob):
    with pytest.raises(ValueError, match="8 hours"):
        _key(
            h,
            bob,
            kind="grant",
            audience=APP_AUDIENCE,
            expires_at=datetime.now(UTC) + timedelta(hours=9),
        )
    with pytest.raises(ValueError, match="expir"):
        _key(h, bob, kind="grant", audience=APP_AUDIENCE)  # a grant always expires
    with pytest.raises(ValueError, match="audience"):
        _key(
            h,
            bob,
            kind="grant",
            audience=API_KEY_AUDIENCE,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )


def test_making_a_link_forgets_the_links_that_ended_long_ago(h, iam, bob):
    """Links are made at every click: those that expired or were revoked a day
    ago can be used by nobody, and are not kept (nor counted, nor listed, at
    each new one). Recent ones stay for whoever looks into them."""
    from naas_abi_core.services.iam.IAMPorts import KeyRecord

    now = datetime.now(UTC)

    def stored(key_id, **fields):
        iam.store.create_key(
            KeyRecord(
                key_id=key_id,
                principal_id=bob.id,
                secret_hash="x",
                kind="grant",
                audience=APP_AUDIENCE,
                created_at=now - timedelta(days=3),
                **fields,
            )
        )

    stored("expired-long-ago", expires_at=now - timedelta(days=2))
    stored(
        "revoked-long-ago",
        expires_at=now + timedelta(hours=1),
        revoked_at=now - timedelta(days=2),
    )
    stored("expired-just-now", expires_at=now - timedelta(minutes=5))
    stored("live", expires_at=now + timedelta(hours=1))
    personal = _key(h, bob)  # another kind is never pruned

    fresh = _key(
        h,
        bob,
        kind="grant",
        audience=APP_AUDIENCE,
        expires_at=now + timedelta(hours=1),
    )

    kept = {k.key_id for k in iam.store.list_keys(bob.id)}
    assert kept == {
        "expired-just-now",
        "live",
        personal.record.key_id,
        fresh.record.key_id,
    }


def test_the_links_a_user_holds_at_once_are_capped_with_a_conflict(h, iam, bob):
    from naas_abi_core.services.iam import IAMService as module

    now = datetime.now(UTC)
    held = [
        module.KeyRecord(
            key_id=f"link-{index}",
            principal_id=bob.id,
            secret_hash="x",
            kind="grant",
            audience=APP_AUDIENCE,
            created_at=now,
            expires_at=now + timedelta(hours=1),
        )
        for index in range(module._KEY_LIMITS["grant"])
    ]
    for record in held:
        iam.store.create_key(record)
    with pytest.raises(IAMConflictError):
        _key(
            h,
            bob,
            kind="grant",
            audience=APP_AUDIENCE,
            expires_at=now + timedelta(hours=1),
        )


def test_key_audiences_and_kinds_are_checked_at_creation(h, iam, bob):
    for audience in (SESSION_AUDIENCE, AGENT_AUDIENCE, "abi:nats", "abi:other"):
        with pytest.raises(ValueError, match="audience"):
            _key(h, bob, audience=audience)
    with pytest.raises(ValueError, match="kind"):
        _key(h, bob, kind="service")
    with pytest.raises(ValueError, match="resource"):
        _key(h, bob, audience=CODING_AUDIENCE)  # a coding key names its environment


def test_users_manage_only_their_own_keys(h, iam, bob):
    alice = h.user("alice")
    created = _key(h, bob)
    with h.as_(actor="api", on_behalf_of=alice):
        with pytest.raises((PermissionDeniedError, LookupError)):
            iam.revoke_key(bob.id, created.record.key_id)
        with pytest.raises((PermissionDeniedError, LookupError)):
            iam.create_key(bob.id)
        assert iam.list_keys(bob.id) == []
    with h.as_(actor="api", on_behalf_of=bob):
        assert [k.key_id for k in iam.list_keys(bob.id)] == [created.record.key_id]


def test_revoked_expired_and_suspended_owner_stop_a_personal_key(h, iam, bob):
    revoked = _key(h, bob)
    assert _by_key(iam, revoked.value).token
    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_key(bob.id, revoked.record.key_id)
    with pytest.raises(KeyRefusedError):
        _by_key(iam, revoked.value)

    live = _key(h, bob)
    h.admin("suspend_principal", bob.id)
    with pytest.raises(KeyRefusedError):
        _by_key(iam, live.value)
    h.admin("resume_principal", bob.id)
    assert _by_key(iam, live.value).token


def test_a_service_key_is_not_exchanged_here_and_a_personal_key_not_there(h, iam, bob):
    account = h.service_account("module/acme/people")
    service = h.admin("create_key", account.id).value
    with pytest.raises(KeyRefusedError):
        _by_key(iam, service)
    personal = _key(h, bob).value
    with pytest.raises(KeyRefusedError):
        iam.exchange_key(personal)
    with pytest.raises(KeyRefusedError):
        iam.authenticate_key(personal)


@pytest.mark.parametrize(
    "mangle",
    [
        lambda v: v[:-1] + ("A" if v[-1] != "A" else "B"),
        lambda v: "abi_pk_aaaaaaaaaaaaaaaa_" + v.split("_", 3)[3],
        lambda v: v.replace("abi_pk_", "abi_gk_"),
        lambda v: "not-a-key",
    ],
)
def test_a_bad_personal_key_is_refused_with_one_message(h, iam, bob, mangle):
    value = _key(h, bob).value
    with pytest.raises(KeyRefusedError, match="^invalid key$"):
        _by_key(iam, mangle(value))


# -- revoking all of a user's tokens ------------------------------------------------------------


def _delegated_for(iam, user):
    return _vouched(iam, user.id, AGENT_AUDIENCE).token


def test_revoking_tokens_cuts_off_what_was_issued_before(h, iam, bob):
    token = _delegated_for(iam, bob)
    assert _verify(iam, token)
    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_tokens(bob.id)
    with pytest.raises(InvalidServiceTokenError, match="revoked"):
        _verify(iam, token)
    # The kernel's own verifier is the same one.
    with pytest.raises(InvalidServiceTokenError, match="revoked"):
        iam.verifier().verify(token)


def test_tokens_issued_after_the_revocation_work(h, iam, bob):
    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_tokens(bob.id)
    later = datetime.now(UTC) + timedelta(seconds=3)
    iam.tokens._clock = lambda: later
    assert _verify(iam, _delegated_for(iam, bob))


def test_revoked_tokens_do_not_renew(h, iam, bob, people):
    first = _vouched(iam, bob.id, AGENT_AUDIENCE, resource=MODULE).token
    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_tokens(bob.id)
    with h.as_(people), pytest.raises(InvalidServiceTokenError):
        iam.exchange_token(
            TokenExchange(
                subject_token=first,
                subject_token_type=TOKEN_TYPE_JWT,
                audience=AGENT_AUDIENCE,
            )
        )


def test_revoking_tokens_also_ends_links_and_coding_keys_but_not_api_keys(h, iam, bob):
    api_key = _key(h, bob)
    coding = _key(h, bob, audience=CODING_AUDIENCE, resource="env-1")
    session_key = _session_key(h, bob)
    session_token = _by_key(iam, session_key.value, AGENT_SESSION_AUDIENCE).token
    grant = _key(
        h,
        bob,
        kind="grant",
        audience=APP_AUDIENCE,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_tokens(bob.id)
    assert _by_key(iam, api_key.value).token
    for gone, audience in (
        (coding, CODING_AUDIENCE),
        (grant, APP_AUDIENCE),
        (session_key, AGENT_SESSION_AUDIENCE),
    ):
        with pytest.raises(KeyRefusedError):
            _by_key(iam, gone.value, audience)
    # And a token the session key bought before is refused too.
    with pytest.raises(InvalidServiceTokenError):
        _verify(iam, session_token, AGENT_SESSION_AUDIENCE)


def test_revoking_tokens_with_keys_ends_the_api_keys_too(h, iam, bob):
    api_key = _key(h, bob)
    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_tokens(bob.id, include_keys=True)
    with pytest.raises(KeyRefusedError):
        _by_key(iam, api_key.value)


def test_a_user_revokes_their_own_tokens_and_nobody_elses(h, iam, bob):
    alice = h.user("alice")
    with (
        h.as_(actor="api", on_behalf_of=alice),
        pytest.raises((PermissionDeniedError, LookupError)),
    ):
        iam.revoke_tokens(bob.id)


def test_suspending_a_user_cuts_off_their_delegated_tokens_at_the_kernel(h, iam, bob):
    token = _delegated_for(iam, bob)
    context = token_context(_verify(iam, token))
    assert iam.authorizer.check(context, QUERY, graph("g")).allowed
    h.admin("suspend_principal", bob.id)
    decision = iam.authorizer.check(context, QUERY, graph("g"))
    assert not decision.allowed and decision.reason == "suspended"


def test_a_floor_cuts_off_a_token_in_the_authorizer_too(h, iam, bob):
    """A token that was verified before the revocation, and is still held by a
    long call, stops being honoured at the next check."""
    token = _delegated_for(iam, bob)
    claims = _verify(iam, token)
    context = token_context(claims)
    assert iam.authorizer.check(context, QUERY, graph("g")).allowed
    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_tokens(bob.id)
    decision = iam.authorizer.check(context, QUERY, graph("g"))
    assert not decision.allowed and decision.reason == "suspended"


def test_the_clock_of_the_floor_is_the_issue_time(h, iam, bob):
    token = _delegated_for(iam, bob)
    claims = _verify(iam, token)
    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_tokens(bob.id)
    assert iam.token_revoked(claims)
    # Tokens of others are untouched.
    other = _verify(iam, _delegated_for(iam, h.user("alice")))
    assert not iam.token_revoked(other)
    time.sleep(0)


# -- a module acting for a user may reach what it hosts ----------------------------------------


def test_a_module_acting_for_a_user_may_invoke_what_it_hosts_and_nothing_else(
    h, iam, bob, people
):
    """Nexus calls a module's agent with a delegation naming the module: the
    module's own side of the check must let it serve its own agents, apps and
    models, for a user whose policy allows them, and no other module's."""
    from naas_abi_core.services.discovery.iam_catalog import CATALOG

    iam._register_catalog(CATALOG)
    h.grant(
        bob.id,
        statement(
            "Allow",
            [
                "discovery:InvokeAgent",
                "discovery:OpenApp",
                "discovery:ChatModel",
            ],
            ["abi:discovery:*"],
        ),
        statement(
            "Allow",
            ["discovery:GetAgentRun", "discovery:CancelAgentRun"],
            [f"abi:discovery:run/{bob.id}/*", "abi:discovery:run/usr_alice/*"],
        ),
    )
    context = token_context(
        _verify(iam, _vouched(iam, bob.id, AGENT_AUDIENCE, resource=MODULE).token)
    )

    def allowed(action, resource):
        return iam.authorizer.check(context, action, resource).allowed

    mine = "abi:discovery:{}/acme/people/x"
    for action, type_ in (
        ("discovery:InvokeAgent", "agent"),
        ("discovery:OpenApp", "app"),
        ("discovery:ChatModel", "model"),
    ):
        assert allowed(action, mine.format(type_)), action
        # Another module's, and another project's, are not its to serve.
        assert not allowed(action, f"abi:discovery:{type_}/acme/billing/x")
        assert not allowed(action, f"abi:discovery:{type_}/other/people/x")
    # The runs of the project that belong to the user it acts for: bob's, never
    # alice's (bob's policy would let him, the module's side does not).
    assert allowed("discovery:GetAgentRun", f"abi:discovery:run/{bob.id}/acme/i1")
    assert allowed("discovery:CancelAgentRun", f"abi:discovery:run/{bob.id}/acme/i1")
    assert not allowed("discovery:GetAgentRun", "abi:discovery:run/usr_alice/acme/i1")
    assert not allowed("discovery:GetAgentRun", f"abi:discovery:run/{bob.id}/other/i1")
    # And it gains nothing else: bob holds no key rights it could borrow.
    assert not allowed("discovery:Evict", "abi:discovery:module/acme/people")
    assert not allowed("iam:CreateKey", f"abi:iam:key/{bob.id}/new")


def test_the_modules_own_side_alone_grants_a_user_with_no_policy_nothing(
    h, iam, bob, people
):
    from naas_abi_core.services.discovery.iam_catalog import CATALOG

    iam._register_catalog(CATALOG)
    nobody = h.user("nobody")
    context = token_context(
        _verify(iam, _vouched(iam, nobody.id, AGENT_AUDIENCE, resource=MODULE).token)
    )
    mine = "abi:discovery:agent/acme/people/x"
    assert not iam.authorizer.check(context, "discovery:InvokeAgent", mine).allowed


def test_what_a_module_holds_for_a_delegation_opens_no_broker_subject(h, iam, people):
    """The module's side of a delegation lets it serve what it hosts. The broker
    turns an InvokeAgent grant into every agent subject of the project, so those
    statements must open none: a module is not to call the agents of others."""
    from naas_abi_core.services.discovery.iam_catalog import CATALOG

    iam._register_catalog(CATALOG)
    grants = iam.broker_grants(people.id)
    assert not [s for s in grants.publish if s.startswith("abi.agent.")]
    assert not [s for s in grants.publish if s.startswith("abi.mod.")]
    # While the module still holds the statements, for the actor side.
    context = token_context(
        _verify(
            iam,
            _vouched(iam, h.user("carol").id, AGENT_AUDIENCE, resource=MODULE).token,
        )
    )
    assert context.principal.id == people.id


def test_a_token_made_right_after_a_revocation_is_not_cut_off_with_the_old_ones(
    h, iam, bob
):
    old = _delegated_for(iam, bob)
    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_tokens(bob.id)
    # The same second: the new token's issue instant is past the floor.
    new = _delegated_for(iam, bob)
    assert _verify(iam, new)
    with pytest.raises(InvalidServiceTokenError, match="revoked"):
        _verify(iam, old)
    # And a key exchange right after is as good.
    key = _key(h, bob)
    assert _verify(iam, _by_key(iam, key.value).token, API_KEY_AUDIENCE)


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _us(instant: datetime) -> int:
    """An instant in whole microseconds since the epoch, exactly."""
    return (instant - _EPOCH) // timedelta(microseconds=1)


class _Clock:
    """The issuer's clock, a tenth into the real current second (verifiers read
    ``exp`` from ``time.time``), moved on by ``tick`` only."""

    def __init__(self, iam) -> None:
        self.at = datetime.fromtimestamp(int(time.time()), UTC) + timedelta(seconds=0.1)
        iam.tokens._clock = lambda: self.at

    def tick(self, seconds: float = 0.0, *, microseconds: int = 0) -> None:
        self.at += timedelta(seconds=seconds, microseconds=microseconds)


def _revoke(h, iam, user) -> None:
    with h.as_(actor="api", on_behalf_of=user):
        iam.revoke_tokens(user.id)


def _floor_us(iam, principal_id) -> int:
    return _us(iam.store.token_floors()[principal_id])


def _no_floor_ahead_of(iam, clock) -> bool:
    return max(iam.store.token_floors().values()) <= clock.at


def _suspended(iam, claims) -> bool:
    decision = iam.authorizer.check(token_context(claims), QUERY, graph("g"))
    return not decision.allowed and decision.reason == "suspended"


@pytest.fixture
def for_bob(iam, bob, people):
    """Two ways to make a token for bob acted by the module ``people``, each
    with the verifier that accepts it: an agent delegation (the exchange) and
    a host token issued on behalf of bob."""
    from naas_abi_core.engine.call_context import user
    from naas_abi_core.engine.call_context_types import Principal
    from naas_abi_core.engine.nats_auth import HOST_AUDIENCE_PREFIX
    from naas_abi_core.services.iam.modules import subject_token

    caller = Principal(id=people.id, kind="service_account", name=people.name)
    hosts = iam.verifier().for_audiences((), prefixes=(HOST_AUDIENCE_PREFIX,))
    return {
        "delegation": (
            lambda: _vouched(iam, bob.id, AGENT_AUDIENCE, resource=MODULE).token,
            iam.verifier(),
        ),
        "host": (
            lambda: (
                iam.issue_host_token(
                    caller, subject_token(people.id), user(bob.id)
                ).token
            ),
            hosts,
        ),
    }


@pytest.mark.parametrize("made_by", ["delegation", "host"])
def test_a_token_pushed_past_its_modules_floor_dies_with_its_users_revocation(
    h, iam, bob, people, for_bob, made_by
):
    """#872: the module is revoked, a token for bob acted by it is made, then
    bob is revoked, all in one second. The token must die with bob's
    revocation: its issue instant is not pushed past the module's floor."""
    issue, verifier = for_bob[made_by]
    clock = _Clock(iam)  # S+0.1
    h.admin("revoke_tokens", people.id)
    clock.tick(0.2)  # S+0.3
    token = issue()
    claims = verifier.verify(token)
    assert claims.subject == bob.id and claims.actor == people.id
    assert not _suspended(iam, claims)
    clock.tick(0.3)  # S+0.6
    _revoke(h, iam, bob)
    with pytest.raises(InvalidServiceTokenError, match="revoked"):
        verifier.verify(token)
    assert iam.token_revoked(claims)
    assert _suspended(iam, claims)
    clock.tick(0.2)  # S+0.8
    assert verifier.verify(issue()).subject == bob.id


@pytest.mark.parametrize("made_by", ["delegation", "host"])
def test_revoking_the_module_cuts_off_what_it_acts_for_a_user(
    h, iam, bob, people, for_bob, made_by
):
    issue, verifier = for_bob[made_by]
    clock = _Clock(iam)
    clock.tick(0.1)  # S+0.2
    token = issue()
    claims = verifier.verify(token)
    clock.tick(0.3)  # S+0.5
    h.admin("revoke_tokens", people.id)
    with pytest.raises(InvalidServiceTokenError, match="revoked"):
        verifier.verify(token)
    assert iam.token_revoked(claims)
    # The actor's side of the check: the module's own subject is suspended.
    assert iam.subject(token_context(claims), "actor").status == "suspended"
    assert _suspended(iam, claims)


def test_a_token_issued_at_the_floor_is_refused_and_a_microsecond_later_accepted(
    h, iam, bob
):
    clock = _Clock(iam)
    _revoke(h, iam, bob)
    # The clock has not moved: the token's instant is the floor itself.
    with pytest.raises(InvalidServiceTokenError, match="revoked"):
        _verify(iam, _delegated_for(iam, bob))
    clock.tick(microseconds=1)
    later = _verify(iam, _delegated_for(iam, bob))
    assert later.issued_at_us == _floor_us(iam, bob.id) + 1


def test_issue_instants_never_drift_ahead_of_the_clock(h, iam, bob, people):
    """Revocations of bob and of the module, a fraction of a second apart, each
    followed by a token for bob acted by the module: every token carries the
    clock as it was, every earlier one is cut off, and no floor is ahead."""
    clock = _Clock(iam)
    earlier = []
    for turn in range(12):
        if turn % 2:
            h.admin("revoke_tokens", people.id)
        else:
            _revoke(h, iam, bob)
        assert _no_floor_ahead_of(iam, clock)
        assert all(iam.token_revoked(claims) for claims in earlier)
        clock.tick(0.03)
        claims = _verify(
            iam, _vouched(iam, bob.id, AGENT_AUDIENCE, resource=MODULE).token
        )
        assert claims.actor == people.id
        assert claims.issued_at_us == _us(clock.at)
        assert claims.issued_at <= clock.at.timestamp()
        earlier.append(claims)
        clock.tick(0.04)
    _revoke(h, iam, bob)
    assert _no_floor_ahead_of(iam, clock)
    assert all(iam.token_revoked(claims) for claims in earlier)
    clock.tick(microseconds=1)
    fresh = _verify(iam, _vouched(iam, bob.id, AGENT_AUDIENCE, resource=MODULE).token)
    assert fresh.issued_at_us == _us(clock.at)


def _signed_without_instant(iam, user, at: datetime) -> str:
    """A delegation as an engine before #872 signed it: ``iat`` only."""
    issued_at = int(at.timestamp())
    claims = nats_auth.TokenClaims(
        issuer=iam.tokens.issuer,
        subject=user.id,
        audience=AGENT_AUDIENCE,
        kind="user",
        token_id=nats_auth.new_token_id(),
        issued_at=issued_at,
        expires_at=issued_at + 600,
        actor=iam.store.find_service_account("api").id,
        actor_name="api",
    )
    assert "abi_iat_us" not in claims.to_payload()
    return nats_auth.sign_token(iam.tokens._current_key(at), claims)


def test_a_token_without_an_issue_instant_is_judged_by_its_iat(h, iam, bob):
    clock = _Clock(iam)
    _revoke(h, iam, bob)  # S+0.1
    clock.tick(0.5)
    same_second = _signed_without_instant(iam, bob, clock.at)
    with pytest.raises(InvalidServiceTokenError, match="revoked"):
        _verify(iam, same_second)
    clock.tick(0.5)
    later_second = _verify(iam, _signed_without_instant(iam, bob, clock.at))
    assert later_second.issued_at_us is None
    assert not iam.token_revoked(later_second)
    assert not _suspended(iam, later_second)


@pytest.mark.parametrize("audience", [SESSION_AUDIENCE, AGENT_AUDIENCE])
def test_a_token_issued_between_two_revocations_in_one_second_is_cut_off(
    h, iam, bob, audience
):
    clock = _Clock(iam)
    _revoke(h, iam, bob)
    clock.tick(0.2)
    token = _vouched(iam, bob.id, audience).token
    claims = _verify(iam, token, audience)
    clock.tick(0.3)
    _revoke(h, iam, bob)
    with pytest.raises(InvalidServiceTokenError, match="revoked"):
        iam.verifier((audience,)).verify(token)
    assert iam.token_revoked(claims)
    assert _suspended(iam, claims)
    # What is issued after the second revocation works.
    clock.tick(0.1)
    assert _verify(iam, _vouched(iam, bob.id, audience).token, audience)


def test_quick_revocations_never_put_a_floor_ahead_of_the_clock(h, iam, bob):
    """Many revocations of one user, a fraction of a second apart, each followed
    by a fresh token: every earlier token is cut off, no floor is ever ahead of
    the clock, and the user's next token still works."""
    clock = _Clock(iam)
    earlier = []
    for _ in range(10):
        _revoke(h, iam, bob)
        assert _no_floor_ahead_of(iam, clock)
        assert all(iam.token_revoked(claims) for claims in earlier)
        clock.tick(0.02)
        earlier.append(_verify(iam, _delegated_for(iam, bob)))
        clock.tick(0.01)
    _revoke(h, iam, bob)
    assert _no_floor_ahead_of(iam, clock)
    assert all(iam.token_revoked(claims) for claims in earlier)
    clock.tick(0.01)
    fresh = _verify(iam, _delegated_for(iam, bob))
    assert fresh.issued_at <= clock.at.timestamp()


def test_a_revocation_that_writes_an_earlier_floor_last_keeps_the_later_one(
    h, iam, bob, monkeypatch
):
    """Two revocations of bob, as two processes would run them: the first reads
    the clock, then the second reads it and writes, then the first writes its
    earlier floor. The stored floor is the later one, and a token issued
    between the two readings is cut off."""
    clock = _Clock(iam)
    store = iam.store
    write = store.set_token_floor
    issued = []

    def set_token_floor(principal_id, not_before):
        if not issued:
            clock.tick(0.1)
            issued.append(_verify(iam, _delegated_for(iam, bob)))
            clock.tick(0.1)
            _revoke(h, iam, bob)
        write(principal_id, not_before)

    monkeypatch.setattr(store, "set_token_floor", set_token_floor)
    first = clock.at
    _revoke(h, iam, bob)
    assert store.token_floors()[bob.id] == first + timedelta(seconds=0.2)
    assert iam.token_revoked(issued[0])


def test_a_host_token_made_right_after_a_revocation_is_past_the_floor(
    h, iam, bob, people
):
    """Of the user it acts for, and of the caller it is issued to."""
    from naas_abi_core.engine.call_context import user
    from naas_abi_core.engine.call_context_types import Principal
    from naas_abi_core.engine.nats_auth import HOST_AUDIENCE_PREFIX
    from naas_abi_core.services.iam.modules import subject_token

    clock = _Clock(iam)
    recipient = subject_token(people.id)
    hosts = iam.verifier().for_audiences((), prefixes=(HOST_AUDIENCE_PREFIX,))
    caller = Principal(id=people.id, kind="service_account", name=people.name)

    _revoke(h, iam, bob)
    clock.tick(microseconds=1)
    for_bob = hosts.verify(iam.issue_host_token(caller, recipient, user(bob.id)).token)
    assert for_bob.subject == bob.id
    assert for_bob.issued_at_us > _floor_us(iam, bob.id)

    clock.tick(0.2)
    h.admin("revoke_tokens", people.id)
    clock.tick(microseconds=1)
    own = hosts.verify(iam.issue_host_token(caller, recipient).token)
    assert own.subject == people.id
    assert own.issued_at_us > _floor_us(iam, people.id)


def test_a_request_cannot_rebind_what_a_key_is_bound_to(h, iam, bob):
    key = _key(h, bob, audience=CODING_AUDIENCE, resource="env-1")
    token = _exchange(
        iam,
        subject_token=key.value,
        subject_token_type=TOKEN_TYPE_API_KEY,
        audience=CODING_AUDIENCE,
        resource="env-2",
    ).token
    assert _verify(iam, token, CODING_AUDIENCE).resource == "env-1"
    plain = _key(h, bob)
    claims = _verify(
        iam,
        _exchange(
            iam,
            subject_token=plain.value,
            subject_token_type=TOKEN_TYPE_API_KEY,
            audience=API_KEY_AUDIENCE,
            resource="anything",
        ).token,
        API_KEY_AUDIENCE,
    )
    assert claims.resource is None


# -- a job trigger stores a host token that keeps the caller's limit ---------------------------


def test_a_host_token_for_a_job_keeps_the_scope_of_the_call_that_stored_it(
    h, iam, bob, people
):
    """A read-only key triggers a job: what the job later runs for the user is
    as narrow as the key, not as wide as the user."""
    from naas_abi_core.engine.call_context import service_account, user
    from naas_abi_core.engine.nats_auth import HOST_AUDIENCE_PREFIX
    from naas_abi_core.services.iam.modules import subject_token

    read_only = ({"effect": "Allow", "actions": [QUERY], "resources": ["*"]},)
    recipient = subject_token(people.id)
    hosts = iam.verifier().for_audiences((), prefixes=(HOST_AUDIENCE_PREFIX,))
    api = service_account("api")

    scoped = iam.issue_host_token(api, recipient, user(bob.id), read_only)
    claims = hosts.verify(scoped.token)
    assert claims.subject == bob.id and claims.scope == read_only
    assert token_context(claims).scope == read_only

    unscoped = iam.issue_host_token(api, recipient, user(bob.id))
    assert hosts.verify(unscoped.token).scope is None


# -- a relying app's token (#2046) ----------------------------------------------------------

PORTAL_SCOPE = [{"effect": "Allow", "actions": [QUERY], "resources": [graph("*")]}]


def _relying(iam, user_id, **fields):
    fields.setdefault("resource", "portal")
    fields.setdefault("scope", PORTAL_SCOPE)
    return _vouched(iam, user_id, RELYING_APP_AUDIENCE, **fields)


def test_a_vouched_user_gets_a_relying_app_token_bound_to_the_app_and_narrowed(
    h, iam, bob
):
    issued = _relying(iam, bob.id, ttl_seconds=120)
    claims = _verify(iam, issued.token, RELYING_APP_AUDIENCE)
    assert claims.subject == bob.id and claims.kind == "user"
    assert claims.audience == RELYING_APP_AUDIENCE
    assert claims.resource == "portal"
    assert [dict(s) for s in claims.scope] == PORTAL_SCOPE
    assert claims.actor is None and claims.groups == ()
    assert 0 < claims.lifetime <= 120


@pytest.mark.parametrize(
    "fields",
    [
        {"resource": None},
        {"resource": ""},
        {"resource": " portal"},
        {"scope": None},
        {"scope": []},
        {"groups": ["grp_x"]},
    ],
)
def test_a_relying_app_token_is_never_unbound_unnarrowed_or_grouped(
    h, iam, bob, fields
):
    with pytest.raises(ValueError):
        _relying(iam, bob.id, **fields)


def test_a_suspended_user_gets_no_relying_app_token(h, iam, bob):
    h.admin("suspend_principal", bob.id)
    with pytest.raises(KeyRefusedError):
        _relying(iam, bob.id)


def test_only_a_first_party_makes_a_relying_app_token(h, iam, bob):
    module = h.service_account("module/acme/rogue")
    h.grant(module.id, statement("Allow", ["iam:ExchangeToken"], ["*"]))
    with h.as_(module), pytest.raises(PermissionDeniedError):
        iam.exchange_token(
            TokenExchange(
                subject_token=bob.id,
                subject_token_type=TOKEN_TYPE_SESSION,
                audience=RELYING_APP_AUDIENCE,
                resource="portal",
                scope=PORTAL_SCOPE,
            )
        )


def test_no_other_token_becomes_a_relying_app_token(h, iam, bob):
    session = _session_token(h, iam, bob)
    with pytest.raises(PermissionDeniedError):
        _exchange(
            iam,
            subject_token=session,
            subject_token_type=TOKEN_TYPE_JWT,
            audience=RELYING_APP_AUDIENCE,
            resource="portal",
            scope=PORTAL_SCOPE,
        )
    iam.identity_authenticator = _Idp(bob.id)
    with pytest.raises(PermissionDeniedError):
        _exchange(
            iam,
            subject_token="good",
            subject_token_type=TOKEN_TYPE_ID_TOKEN,
            audience=RELYING_APP_AUDIENCE,
            resource="portal",
            scope=PORTAL_SCOPE,
        )
    key = _key(h, bob).value
    with pytest.raises((KeyRefusedError, PermissionDeniedError, ValueError)):
        _by_key(iam, key, RELYING_APP_AUDIENCE)


def test_a_relying_app_token_is_exchanged_into_nothing_and_read_nowhere_by_default(
    h, iam, bob
):
    token = _relying(iam, bob.id).token
    assert RELYING_APP_AUDIENCE not in nats_auth.DELEGATED_AUDIENCES
    for audience in (SESSION_AUDIENCE, *ALL_DELEGATED, RELYING_APP_AUDIENCE):
        with pytest.raises((InvalidServiceTokenError, PermissionDeniedError)):
            _exchange(
                iam,
                subject_token=token,
                subject_token_type=TOKEN_TYPE_JWT,
                audience=audience,
                resource="portal",
                scope=PORTAL_SCOPE,
            )
    # The kernel's verifiers (its own audience, the agent's) refuse it.
    with pytest.raises(InvalidServiceTokenError):
        _verify(iam, token)
    with pytest.raises(InvalidServiceTokenError):
        _verify(iam, token, *nats_auth.KERNEL_AUDIENCES)
