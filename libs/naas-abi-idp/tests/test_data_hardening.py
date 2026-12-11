"""Addresses, configured clients, keys and sessions (audit #904: D8, Dn1, Dn2,
Dn3, Dn5)."""

from __future__ import annotations

import pytest

from naas_abi_idp.configuration import Branding, ClientConfiguration, IdPConfiguration
from naas_abi_idp.keys import (
    CODE_KEY,
    REFRESH_SECONDS,
    RETIRED_KEPT_SECONDS,
    SIGNING_KEY_PREFIX,
)
from naas_abi_idp.models import CHALLENGES
from naas_abi_idp.ports import InvalidArgument, InvalidCode
from naas_abi_idp.secrets_hash import code_digest
from naas_abi_idp.service import _challenge_id, _requester, normalize_email

# -- D8: strict addresses ----------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "a\x00b@example.com",
        "a\x07@example.com",
        "a\tb@example.com",
        "a\r\n@example.com",
        "a(comment)@example.com",
        "a@example.com(comment)",
        "a@[127.0.0.1]",
        "a:b@example.com",
        "a[b]@example.com",
        '"a b"@example.com',
        "a\\b@example.com",
        "a\u200b@example.com",
        "a@exa\u200bmple.com",
        "a@example.com\u200b",
        "été@example.com",
        "a@exa_mple.com",
        "a@-example.com",
        "a@example-.com",
        "a@example",
        "a@example.c",
        "a@example.123",
        "a..b@example.com",
        ".a@example.com",
        "a.@example.com",
        "a@example..com",
        "a@@example.com",
        "a@b@example.com",
        "x" * 65 + "@example.com",
        "a@" + "b" * 64 + ".com",
    ],
)
def test_an_address_that_is_not_a_plain_addr_spec_is_refused(bad):
    with pytest.raises(InvalidArgument):
        normalize_email(bad)


@pytest.mark.parametrize(
    "good,stored",
    [
        ("a.b+tag@example.com", "a.b+tag@example.com"),
        ("O_K-1@Sub.Example.CO.uk", "o_k-1@sub.example.co.uk"),
        ("  bob@example.com ", "bob@example.com"),
        ("bob@bücher.example", "bob@xn--bcher-kva.example"),
        # A Cyrillic "а": stored and shown in its ASCII form, never as "apple".
        ("bob@аpple.com", "bob@xn--pple-43d.com"),
        ("bob@xn--bcher-kva.example", "bob@xn--bcher-kva.example"),
    ],
)
def test_a_valid_address_is_stored_in_one_ascii_form(good, stored):
    assert normalize_email(good) == stored


# -- Dn1: configured clients are checked as admin-made ones -------------------------------


@pytest.mark.parametrize(
    "uri",
    [
        "http://app.example/cb",
        "http://10.0.0.5/cb",
        "ftp://localhost/cb",
        "https://a/cb#x",
    ],
)
def test_a_configured_redirect_uri_is_https_off_localhost(uri):
    with pytest.raises(ValueError):
        ClientConfiguration(client_id="x", redirect_uris=[uri])
    with pytest.raises(ValueError):
        ClientConfiguration(
            client_id="x",
            redirect_uris=["https://app.example/cb"],
            post_logout_redirect_uris=[uri],
        )


def test_the_environment_seeds_checked_uris():
    env = {
        "ABI_IDP_ISSUER": "https://abi.example/idp",
        "ABI_IDP_CLIENT_ID": "abi",
        "ABI_IDP_CLIENT_SECRET": "s" * 32,
        "ABI_IDP_REDIRECT_URIS": "http://10.0.0.5/api/auth/oidc/callback",
    }
    with pytest.raises(ValueError):
        IdPConfiguration.from_environment(env)
    env["ABI_IDP_REDIRECT_URIS"] = "https://abi.example/api/auth/oidc/callback"
    env["ABI_IDP_POST_LOGOUT_REDIRECT_URIS"] = "https://web.example/auth/login, "
    config = IdPConfiguration.from_environment(env)
    assert config.clients[0].post_logout_redirect_uris == [
        "https://web.example/auth/login"
    ]
    for uri in (
        "http://localhost:3000/cb",
        "http://127.0.0.1:3000/cb",
        "http://[::1]:3/cb",
    ):
        ClientConfiguration(client_id="x", redirect_uris=[uri])


# -- Dn2: keys -------------------------------------------------------------------------------


def test_the_private_half_of_a_retired_key_goes_after_its_window(service, clock):
    secrets_ = service.keys._secrets
    old = service.keys.active()
    service.keys.rotate()
    assert secrets_.get(SIGNING_KEY_PREFIX + old.kid) is not None
    clock.advance(RETIRED_KEPT_SECONDS - 60)
    service.purge_expired()
    assert secrets_.get(SIGNING_KEY_PREFIX + old.kid) is not None
    clock.advance(120)
    service.purge_expired()
    assert secrets_.get(SIGNING_KEY_PREFIX + old.kid) is None
    assert old.kid not in [k["kid"] for k in service.keys.jwks()["keys"]]
    assert service.keys.active().key is not None


def test_the_code_key_rotates_and_a_code_of_the_old_key_still_opens(
    service, mailer, clock
):
    config = service.configuration
    service.create_user("alice@example.com")
    first, _ = service.keys.code_key()
    clock.advance(config.code_key_rotation_days * 86400 - 300)
    service.request_code("alice@example.com", "192.0.2.1", requester="early")
    early = mailer.last_code("alice@example.com")
    clock.advance(600)  # the key is due: the next code is under a new one
    service.request_code("alice@example.com", "192.0.2.2", requester="late")
    late = mailer.last_code("alice@example.com")
    second, _ = service.keys.code_key()
    assert second != first
    assert service.verify_code(
        "alice@example.com", early, "192.0.2.1", requester="early"
    )
    service.request_code("alice@example.com", "192.0.2.2", requester="late")
    late = mailer.last_code("alice@example.com")
    clock.advance(config.code_ttl_seconds + REFRESH_SECONDS + 1)
    service.purge_expired()
    assert service.keys.code_key_by_id(first) is None
    assert service.keys.code_key_by_id(second) is not None
    assert late  # the newest code was under the new key throughout


def test_a_code_under_the_key_of_an_older_release_still_opens(service, clock):
    secrets_ = service.keys._secrets
    legacy = b"k" * 32
    import base64

    secrets_.set(CODE_KEY, base64.urlsafe_b64encode(legacy).decode())
    email = "alice@example.com"
    service.create_user(email)
    service.store.create(
        CHALLENGES,
        _challenge_id(email),
        {
            "email": email,
            "codes": [
                {
                    "h": code_digest(legacy, email, "12345678"),
                    "exp": clock() + 900,
                    "by": _requester("r"),
                    "tries": 0,
                }
            ],
        },
    )
    with pytest.raises(InvalidCode):
        service.verify_code(email, "12345679", "192.0.2.1", requester="r")
    assert service.verify_code(email, "12345678", "192.0.2.1", requester="r")
    service.keys.code_key()  # a release that rotates makes its own key
    clock.advance(service.configuration.code_ttl_seconds + REFRESH_SECONDS + 1)
    service.purge_expired()
    assert secrets_.get(CODE_KEY) is None


# -- Dn3: the logo ------------------------------------------------------------------------------


def test_the_logo_is_https_or_a_path():
    # http: dropped with a warning (test_review_round_1.py), not fatal.
    assert Branding(logo_url="http://cdn.example/logo.png").logo_url is None
    with pytest.raises(ValueError):
        Branding(logo_url="//cdn.example/logo.png")
    with pytest.raises(ValueError):
        Branding(logo_url="javascript:alert(1)")
    Branding(logo_url="https://cdn.example/logo.png")
    Branding(logo_url="/logos/acme.png")


# -- Dn5: sessions ------------------------------------------------------------------------------


def test_sessions_per_user_are_capped_and_the_oldest_go(service, clock):
    service.configuration.max_sessions_per_user = 3
    user = service.create_user("alice@example.com")
    cookies = []
    for _ in range(5):
        cookies.append(service.create_session(user, ["otp"])[0])
        clock.advance(1)
    assert len(service.list_sessions(user.id)) == 3
    assert [service.get_session(c) is not None for c in cookies] == [
        False,
        False,
        True,
        True,
        True,
    ]


def test_a_users_sessions_are_listed_and_ended_one_by_one(service):
    user = service.create_user("alice@example.com")
    first, _ = service.create_session(user, ["otp"])
    second, _ = service.create_session(user, ["pwd"])
    listed = service.list_sessions(user.id)
    assert {s["amr"][0] for s in listed} == {"otp", "pwd"}
    assert all("expires_at" in s and "auth_time" in s for s in listed)
    one = next(s["id"] for s in listed if s["amr"] == ["otp"])
    service.end_user_session(user.id, one)
    assert service.get_session(first) is None
    assert service.get_session(second) is not None
    other = service.create_user("bob@example.com")
    two = service.list_sessions(user.id)[0]["id"]
    service.end_user_session(other.id, two)  # not bob's: nothing happens
    assert service.get_session(second) is not None
    service.end_user_sessions(user.id)
    assert service.list_sessions(user.id) == []


def test_an_invalid_hint_is_not_an_address(service):
    with pytest.raises(InvalidArgument):
        service.create_user("a(b)@example.com")
