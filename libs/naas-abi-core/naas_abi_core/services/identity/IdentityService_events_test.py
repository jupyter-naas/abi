"""``IdentityService`` records real sign-ins only (``identity:SignIn``, #1868): a
person's interactive sign-in (a code exchanged) and how it ended, and a refresh
refused to a suspended user. A token verification, IAM's token exchange and a
refresh that succeeds record nothing: the records follow sign-ins, not
requests. Never a token, an email or an error's message."""

from __future__ import annotations

import secrets
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.nats_auth import SESSION_AUDIENCE
from naas_abi_core.services.iam.IAMPorts import (
    TOKEN_TYPE_ID_TOKEN,
    KeyRefusedError,
    PermissionDeniedError,
    TokenExchange,
)
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.identity.IdentityPorts import (
    PrincipalSuspendedError,
    SignInError,
    UnknownProviderError,
)
from naas_abi_core.services.identity.IdentityService import IdentityService
from naas_abi_core.services.identity.ontologies.modules.IdentityEventOntology import (
    SignIn,
)
from naas_abi_core.services.identity.tests.fake_idp import FakeIdP
from naas_abi_core.services.identity.tests.identity_contract import (
    CALLER,
    Pkce,
    bootstrapped_iam,
    identity_service,
    sign_in,
)
from naas_abi_core.services.identity.token_authenticator import (
    IdentityTokenAuthenticator,
)


class _Events:
    def __init__(self) -> None:
        self.emitted: list[Any] = []

    def emit(self, event: Any) -> None:
        self.emitted.append(event)

    def sign_ins(self) -> list[SignIn]:
        return [e for e in self.emitted if isinstance(e, SignIn)]


@pytest.fixture
def idp():
    with FakeIdP() as provider:
        yield provider


@pytest.fixture
def iam() -> IAMService:
    return bootstrapped_iam()


@pytest.fixture
def events() -> _Events:
    return _Events()


@pytest.fixture
def service(idp, iam, events) -> IdentityService:
    service = identity_service(idp, iam)
    service.events = events
    return service


def _email(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(3)}@example.com"


def _suspend(iam: IAMService, principal_id: str) -> None:
    with as_service_account("engine"):
        iam.suspend_principal(principal_id)


# -- an interactive sign-in is recorded, once ----------------------------------------


def test_a_code_sign_in_records_one_sign_in(idp, service, events):
    user = idp.create_user(_email("evc"))
    signed_in = sign_in(service, idp, user)

    (event,) = events.sign_ins()
    assert event.provider == idp.provider_name
    assert event.subject == user.subject
    assert event.user_id == signed_in.user.principal_id
    assert event.method == "code"
    assert event.outcome == "signed_in"
    assert event.reason is None
    # Neither the person's email nor a token of the sign-in is in the record.
    dumped = str(event.model_dump())
    assert user.email not in dumped
    for token in (signed_in.tokens.id_token, signed_in.tokens.refresh_token):
        assert token and token not in dumped


def test_a_failed_code_sign_in_is_recorded_with_its_code(idp, service, events):
    pkce = Pkce.new()
    with as_service_account(CALLER), pytest.raises(SignInError):
        service.exchange_code(
            idp.provider_name,
            code="not-a-code-the-provider-issued",
            code_verifier=pkce.verifier,
            redirect_uri=idp.redirect_uri,
            nonce=pkce.nonce,
        )

    (event,) = events.sign_ins()
    assert event.method == "code"
    assert event.outcome == "failed"
    assert event.reason == "invalid_grant"
    assert event.subject is None and event.user_id is None


def test_a_suspended_user_signing_in_is_recorded_as_refused(idp, service, iam, events):
    user = idp.create_user(_email("evs"))
    first = sign_in(service, idp, user)
    _suspend(iam, first.user.principal_id)
    events.emitted.clear()

    with pytest.raises(PrincipalSuspendedError):
        sign_in(service, idp, user)

    (event,) = events.sign_ins()
    assert event.method == "code"
    assert event.outcome == "suspended"
    assert event.user_id == first.user.principal_id
    assert event.subject == user.subject


def test_a_relying_party_iam_refuses_records_nothing(idp, service, events):
    pkce = Pkce.new()
    with (
        as_service_account("module/acme/no-policy"),
        # A caller who may not see the provider is told it does not exist.
        pytest.raises((PermissionDeniedError, UnknownProviderError)),
    ):
        service.exchange_code(
            idp.provider_name,
            code="whatever",
            code_verifier=pkce.verifier,
            redirect_uri=idp.redirect_uri,
            nonce=pkce.nonce,
        )

    assert events.sign_ins() == []


# -- requests are not sign-ins ---------------------------------------------------------


def test_a_token_verification_records_nothing(idp, service, events):
    signed_in = sign_in(service, idp, idp.create_user(_email("evt")))
    events.emitted.clear()

    with as_service_account(CALLER):
        service.authenticate(signed_in.tokens.id_token or "")
        service.verify_token(signed_in.tokens.id_token or "")

    assert events.sign_ins() == []


def test_a_token_exchange_records_nothing(idp, service, iam, events):
    signed_in = sign_in(service, idp, idp.create_user(_email("evx")))
    iam.identity_authenticator = IdentityTokenAuthenticator(service)
    events.emitted.clear()

    with as_service_account(CALLER):
        issued = iam.exchange_token(
            TokenExchange(
                signed_in.tokens.id_token or "", TOKEN_TYPE_ID_TOKEN, SESSION_AUDIENCE
            )
        )

    assert issued.token
    assert events.sign_ins() == []


def test_a_token_exchange_for_a_suspended_user_records_nothing(
    idp, service, iam, events
):
    signed_in = sign_in(service, idp, idp.create_user(_email("evy")))
    iam.identity_authenticator = IdentityTokenAuthenticator(service)
    _suspend(iam, signed_in.user.principal_id)
    events.emitted.clear()

    with as_service_account(CALLER), pytest.raises(KeyRefusedError):
        iam.exchange_token(
            TokenExchange(
                signed_in.tokens.id_token or "", TOKEN_TYPE_ID_TOKEN, SESSION_AUDIENCE
            )
        )

    assert events.sign_ins() == []


@pytest.mark.parametrize("with_id_token", [True, False])
def test_a_refresh_records_nothing(idp, service, events, with_id_token):
    signed_in = sign_in(service, idp, idp.create_user(_email("evr")))
    events.emitted.clear()
    idp.refresh_returns_id_token = with_id_token

    with as_service_account(CALLER):
        service.refresh(
            idp.provider_name,
            refresh_token=signed_in.tokens.refresh_token or "",
            principal_id=signed_in.user.principal_id,
        )

    assert events.sign_ins() == []


@pytest.mark.parametrize("with_id_token", [True, False])
def test_a_refresh_refused_to_a_suspended_user_is_recorded(
    idp, service, iam, events, with_id_token
):
    signed_in = sign_in(service, idp, idp.create_user(_email("evz")))
    _suspend(iam, signed_in.user.principal_id)
    events.emitted.clear()
    idp.refresh_returns_id_token = with_id_token

    with as_service_account(CALLER), pytest.raises(PrincipalSuspendedError):
        service.refresh(
            idp.provider_name,
            refresh_token=signed_in.tokens.refresh_token or "",
            principal_id=signed_in.user.principal_id,
        )

    (event,) = events.sign_ins()
    assert event.method == "refresh"
    assert event.outcome == "suspended"
    assert event.user_id == signed_in.user.principal_id


def test_a_failing_event_log_does_not_fail_the_sign_in(idp, iam):
    class _Broken:
        def emit(self, event: Any) -> None:
            raise RuntimeError("event log down")

    service = identity_service(idp, iam)
    service.events = _Broken()
    signed_in = sign_in(service, idp, idp.create_user(_email("evb")))
    assert signed_in.user.principal_id
