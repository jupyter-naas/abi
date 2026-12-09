"""``IdentityService`` records each sign-in (``identity:SignIn``, #1868): a token
authenticated, a code exchanged, a session refreshed, and the user refused as
suspended; never a refusal by IAM, never a token or an email."""

from __future__ import annotations

import secrets
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.identity.IdentityPorts import (
    PrincipalSuspendedError,
    UnknownProviderError,
)
from naas_abi_core.services.identity.IdentityService import IdentityService
from naas_abi_core.services.identity.ontologies.modules.IdentityEventOntology import (
    SignIn,
)
from naas_abi_core.services.identity.tests.fake_idp import FakeIdP
from naas_abi_core.services.identity.tests.identity_contract import (
    CALLER,
    bootstrapped_iam,
    identity_service,
    sign_in,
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


def test_a_code_exchange_records_a_sign_in(idp, service, events):
    user = idp.create_user(_email("evc"))
    signed_in = sign_in(service, idp, user)

    (event,) = events.sign_ins()
    assert event.provider == idp.provider_name
    assert event.subject == user.subject
    assert event.user_id == signed_in.user.principal_id
    assert event.method == "code"
    assert event.outcome == "signed_in"
    # Neither the person's email nor a token of the sign-in is in the record.
    dumped = str(event.model_dump())
    assert user.email not in dumped
    for token in (signed_in.tokens.id_token, signed_in.tokens.refresh_token):
        assert token and token not in dumped


def test_an_authenticated_token_records_a_sign_in(idp, service, events):
    signed_in = sign_in(service, idp, idp.create_user(_email("evt")))
    events.emitted.clear()

    with as_service_account(CALLER):
        user = service.authenticate(signed_in.tokens.id_token or "")

    (event,) = events.sign_ins()
    assert event.method == "token"
    assert event.outcome == "signed_in"
    assert event.user_id == user.principal_id


@pytest.mark.parametrize("with_id_token", [True, False])
def test_a_refresh_records_a_sign_in(idp, service, events, with_id_token):
    signed_in = sign_in(service, idp, idp.create_user(_email("evr")))
    events.emitted.clear()
    idp.refresh_returns_id_token = with_id_token

    with as_service_account(CALLER):
        service.refresh(
            idp.provider_name,
            refresh_token=signed_in.tokens.refresh_token or "",
            principal_id=signed_in.user.principal_id,
        )

    (event,) = events.sign_ins()
    assert event.method == "refresh"
    assert event.outcome == "signed_in"
    assert event.user_id == signed_in.user.principal_id
    assert event.subject == signed_in.user.subject


@pytest.mark.parametrize("with_id_token", [True, False])
def test_a_suspended_user_is_recorded_as_refused(
    idp, service, iam, events, with_id_token
):
    signed_in = sign_in(service, idp, idp.create_user(_email("evs")))
    with as_service_account("engine"):
        iam.suspend_principal(signed_in.user.principal_id)
    events.emitted.clear()
    idp.refresh_returns_id_token = with_id_token

    with as_service_account(CALLER), pytest.raises(PrincipalSuspendedError):
        service.refresh(
            idp.provider_name,
            refresh_token=signed_in.tokens.refresh_token or "",
            principal_id=signed_in.user.principal_id,
        )

    (event,) = events.sign_ins()
    assert event.outcome == "suspended"
    assert event.user_id == signed_in.user.principal_id


def test_a_caller_iam_refuses_records_nothing(idp, service, events):
    signed_in = sign_in(service, idp, idp.create_user(_email("evd")))
    events.emitted.clear()

    with (
        as_service_account("module/acme/no-policy"),
        # A caller who may not see the provider is told it does not exist.
        pytest.raises((PermissionDeniedError, UnknownProviderError)),
    ):
        service.authenticate(signed_in.tokens.id_token or "")

    assert events.sign_ins() == []


def test_a_failing_event_log_does_not_fail_the_sign_in(idp, iam):
    class _Broken:
        def emit(self, event: Any) -> None:
            raise RuntimeError("event log down")

    service = identity_service(idp, iam)
    service.events = _Broken()
    signed_in = sign_in(service, idp, idp.create_user(_email("evb")))
    assert signed_in.user.principal_id
