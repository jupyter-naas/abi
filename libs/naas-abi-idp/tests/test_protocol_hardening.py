"""Tokens and claims as the OAuth 2.0 security BCP (RFC 9700) asks (audit #904:
D6, D7, D9, D11, Dn4)."""

from __future__ import annotations

import os
from urllib.parse import parse_qs, urlsplit

import pytest
from support import (
    REDIRECT,
    ROOT,
    Pkce,
    authorize_params,
    browser,
    callback_query,
    csrf_of,
    sign_in,
    start,
    token,
)
from tests_helpers import verify_jwt

from naas_abi_idp.oidc import allow_local_issuer

ABI = ("abi", "abi-secret-abi-secret")
AFTER = "http://localhost:9879/after"


@pytest.fixture
def client(service):
    return browser(service)


@pytest.fixture
def alice(service):
    return service.create_user("alice@example.com")


def signed_in(client, mailer, pkce=None, email="alice@example.com", **overrides):
    pkce = pkce or Pkce()
    done = sign_in(client, mailer, email, authorize_params(pkce, **overrides))
    return pkce, callback_query(done)


def exchange(client, pkce, query):
    return token(
        client,
        {
            "grant_type": "authorization_code",
            "code": query["code"][0],
            "redirect_uri": REDIRECT,
            "code_verifier": pkce.verifier,
        },
        auth=ABI,
    )


def refresh(client, refresh_token, **extra):
    return token(
        client,
        {"grant_type": "refresh_token", "refresh_token": refresh_token, **extra},
        auth=ABI,
    )


# -- D6: refresh tokens ------------------------------------------------------------------


def test_a_down_scoped_refresh_retires_the_old_token(client, service, mailer, alice):
    pkce, query = signed_in(client, mailer)
    first = exchange(client, pkce, query).json()
    second = refresh(client, first["refresh_token"]).json()
    down = refresh(client, second["refresh_token"], scope="openid email")
    assert down.status_code == 200, down.text
    assert "refresh_token" not in down.json()
    # The token that was down-scoped is spent: its reuse is a replay.
    assert refresh(client, second["refresh_token"]).status_code == 400
    assert service.find_refresh_token(second["refresh_token"]) is None


def test_a_refresh_family_has_an_absolute_lifetime(
    client, service, mailer, clock, alice
):
    config = service.configuration
    config.refresh_token_max_days = 40
    pkce, query = signed_in(client, mailer)
    current = exchange(client, pkce, query).json()["refresh_token"]
    for _ in range(2):
        clock.advance(19 * 86400)
        answer = refresh(client, current)
        assert answer.status_code == 200, answer.text
        current = answer.json()["refresh_token"]
    clock.advance(2 * 86400 + 1)  # 40 days and a second after the sign-in
    assert refresh(client, current).status_code == 400


def test_a_refreshed_id_token_keeps_the_sign_ins_auth_time(
    client, service, mailer, clock, alice
):
    pkce, query = signed_in(client, mailer)
    first = exchange(client, pkce, query).json()
    signed_at = verify_jwt(service, first["id_token"], audience="abi")["auth_time"]
    clock.advance(3600)
    again = refresh(client, first["refresh_token"]).json()
    claims = verify_jwt(service, again["id_token"], audience="abi")
    assert claims["auth_time"] == signed_at
    assert claims["amr"] == ["otp"]


# -- D7: email_verified ------------------------------------------------------------------


def _password_sign_in(client, email, password):
    pkce = Pkce()
    page = start(client, authorize_params(pkce))
    done = client.post(
        f"{ROOT}/login/password",
        data={"csrf": csrf_of(page.text), "email": email, "password": password},
    )
    return pkce, callback_query(done)


def _email_verified(client, service, pkce, query):
    body = exchange(client, pkce, query).json()
    return verify_jwt(service, body["id_token"], audience="abi")["email_verified"]


def test_email_verified_is_true_only_once_a_code_proved_the_address(
    client, service, mailer
):
    service.configuration.password_login_enabled = True
    user = service.create_user("pat@example.com", password="correct horse battery")
    assert service.get_user(user.id).email_verified_at is None
    pkce, query = _password_sign_in(client, "pat@example.com", "correct horse battery")
    assert _email_verified(client, service, pkce, query) is False
    fresh = browser(service)
    pkce, query = signed_in(fresh, mailer, email="pat@example.com")
    assert _email_verified(fresh, service, pkce, query) is True
    # A new address is not proved by the old one's code.
    service.update_user(user.id, email="pat2@example.com")
    assert service.get_user(user.id).email_verified_at is None
    again = browser(service)
    pkce, query = _password_sign_in(again, "pat2@example.com", "correct horse battery")
    assert _email_verified(again, service, pkce, query) is False


def test_userinfo_says_the_same_as_the_id_token(client, service, mailer):
    service.configuration.password_login_enabled = True
    service.create_user("pat@example.com", password="correct horse battery")
    pkce, query = _password_sign_in(client, "pat@example.com", "correct horse battery")
    body = exchange(client, pkce, query).json()
    info = client.get(
        f"{ROOT}/userinfo", headers={"authorization": f"Bearer {body['access_token']}"}
    ).json()
    assert info["email_verified"] is False


# -- D9: logout --------------------------------------------------------------------------


def _id_token(client, mailer):
    pkce, query = signed_in(client, mailer)
    return exchange(client, pkce, query).json()["id_token"]


def _has_session(client) -> bool:
    answer = start(client, authorize_params(Pkce(), prompt="none"))
    return answer.status_code == 302 and "code" in callback_query(answer)


def test_logout_redirects_only_to_a_registered_uri(client, mailer, alice):
    id_token = _id_token(client, mailer)
    elsewhere = client.get(
        f"{ROOT}/logout",
        params={
            "id_token_hint": id_token,
            "post_logout_redirect_uri": "http://localhost:9879/elsewhere",
        },
    )
    assert elsewhere.status_code == 200 and "location" not in elsewhere.headers
    _id_token(client, mailer)
    registered = client.get(
        f"{ROOT}/logout",
        params={
            "id_token_hint": id_token,
            "post_logout_redirect_uri": AFTER,
            "state": "s",
        },
    )
    assert registered.status_code == 302
    assert registered.headers["location"] == f"{AFTER}?state=s"
    assert not _has_session(client)


def test_logout_without_a_hint_asks_before_it_ends_the_session(client, mailer, alice):
    _id_token(client, mailer)
    asked = client.get(f"{ROOT}/logout", params={"post_logout_redirect_uri": AFTER})
    assert asked.status_code == 200 and 'method="post"' in asked.text
    assert _has_session(client)  # a cross-site GET ends nothing
    forged = client.post(f"{ROOT}/logout", data={"csrf": "forged"})
    assert forged.status_code == 400 and _has_session(client)
    done = client.post(f"{ROOT}/logout", data={"csrf": csrf_of(asked.text)})
    assert done.status_code == 200 and "Signed out" in done.text
    assert not _has_session(client)


def test_a_hint_for_another_user_ends_no_session(client, service, mailer, alice):
    service.create_user("bob@example.com")
    bob = browser(service)
    pkce, query = signed_in(bob, mailer, email="bob@example.com")
    bobs = exchange(bob, pkce, query).json()["id_token"]
    _id_token(client, mailer)
    answer = client.get(f"{ROOT}/logout", params={"id_token_hint": bobs})
    assert answer.status_code == 200 and _has_session(client)


def test_a_client_registers_its_post_logout_uris_exactly(service):
    from naas_abi_idp.ports import InvalidArgument

    client, _ = service.create_client(
        "app",
        redirect_uris=["https://app.example/cb"],
        grant_types=["authorization_code"],
        post_logout_redirect_uris=["https://app.example/bye"],
    )
    assert client.post_logout_redirect_uris == ["https://app.example/bye"]
    with pytest.raises(InvalidArgument):
        service.create_client(
            "app",
            redirect_uris=["https://app.example/cb"],
            grant_types=["authorization_code"],
            post_logout_redirect_uris=["http://app.example/bye"],
        )


# -- D11: the issuer in the authorization response (RFC 9207) ---------------------------


def test_the_authorization_response_names_the_issuer(client, service, mailer, alice):
    issuer = service.configuration.issuer
    _, query = signed_in(client, mailer)
    assert query["iss"] == [issuer] and query["code"]
    other = browser(service)
    failed = start(other, authorize_params(Pkce(), prompt="none"))
    assert failed.status_code == 302
    error = parse_qs(urlsplit(failed.headers["location"]).query)
    assert error["error"] == ["login_required"] and error["iss"] == [issuer]
    document = client.get(f"{ROOT}/.well-known/openid-configuration").json()
    assert document["authorization_response_iss_parameter_supported"] is True


# -- Dn4: no process-wide relaxation of authlib's transport check ------------------------


def test_the_provider_leaves_authlibs_transport_check_alone(
    service, mailer, alice, monkeypatch
):
    monkeypatch.delenv("AUTHLIB_INSECURE_TRANSPORT", raising=False)
    client = browser(service)
    _, query = signed_in(client, mailer)
    assert query["code"]
    assert "AUTHLIB_INSECURE_TRANSPORT" not in os.environ


@pytest.mark.parametrize(
    "issuer", ["http://idp.example/idp", "http://10.0.0.5/idp", "ftp://localhost/idp"]
)
def test_a_local_issuer_is_local(issuer):
    with pytest.raises(ValueError):
        allow_local_issuer(issuer)
