"""Review round 1 of #919: stored addresses of older releases, the lockout of a
new browser, the Authlib floor, legacy refresh tokens, a failing rehash, the
/authorize budget, an http logo and the code-key purge margin."""

from __future__ import annotations

import contextlib
import logging
import re
from pathlib import Path

import pytest
from support import (
    REDIRECT,
    ROOT,
    Pkce,
    authorize_params,
    browser,
    callback_query,
    csrf_of,
    follow,
    sign_in,
    start,
    token,
)
from tests_helpers import verify_jwt

from naas_abi_idp.configuration import Branding, IdPConfiguration
from naas_abi_idp.keys import REFRESH_SECONDS
from naas_abi_idp.models import CLIENTS, REFRESH_TOKENS, USERS, User
from naas_abi_idp.ports import RateLimited
from naas_abi_idp.secrets_hash import hash_secret, token_id

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 (requires-python ">=3.10")
    import tomli as tomllib

ABI = ("abi", "abi-secret-abi-secret")
VICTIM = "admin@corp.example"


def at(service, ip, **headers):
    return browser(service, **{"x-abi-client-ip": ip, **headers})


def hinted(email, **overrides):
    return authorize_params(Pkce(), login_hint=email, **overrides)


def _stored(service, user_id, email):
    """A user as an older release stored it: its email as it was then."""
    user = User(id=user_id, email=email, name="Old", created_at=0.0)
    service.store.create(USERS, user.id, user.to_doc())


# -- 1. addresses stored by an older release -------------------------------------------


def test_a_user_stored_in_an_older_form_still_gets_a_code(service, mailer, caplog):
    _stored(service, "u_old", "bob@exämple.com")
    _stored(service, "u_bad", "élodie@example.com")
    _stored(service, "u_ok", "carol@example.com")
    with caplog.at_level(logging.WARNING):
        changed, invalid = service.migrate_emails()
    assert (changed, invalid) == (1, 1)
    assert service.get_user("u_old").email == "bob@xn--exmple-cua.com"
    assert service.get_user("u_ok").email == "carol@example.com"
    assert service.request_code("bob@exämple.com", "192.0.2.1") is True
    assert mailer.sent[-1].to == "bob@xn--exmple-cua.com"
    # The admin is told which user to fix, never the address.
    assert "u_bad" in caplog.text and "élodie" not in caplog.text
    assert service.migrate_emails() == (0, 1)  # once is enough


def test_two_stored_forms_of_one_address_are_reported_not_merged(service, caplog):
    _stored(service, "u_a", "bob@exämple.com")
    _stored(service, "u_b", "bob@xn--exmple-cua.com")
    with caplog.at_level(logging.WARNING):
        assert service.migrate_emails() == (0, 1)
    assert service.get_user("u_a").email == "bob@exämple.com"
    assert "u_a" in caplog.text


def test_the_module_rewrites_stored_emails_at_start():
    source = Path(__file__).parents[1] / "naas_abi_idp" / "module.py"
    assert "service.migrate_emails()" in source.read_text()


# -- 2. a new browser of a flooded address ----------------------------------------------


def _flood(service):
    config = service.configuration
    for n in range(config.rate_limit_email_sends_per_address_per_day):
        with contextlib.suppress(RateLimited):  # past a limit: what a flood gets
            service.request_code(VICTIM, f"203.0.113.{n % 250}")


def test_a_browser_with_a_live_session_is_known_to_its_address(service, mailer):
    service.create_user(VICTIM)
    victim = at(service, "198.51.100.7")
    done = sign_in(victim, mailer, VICTIM, hinted(VICTIM))
    assert done.status_code == 302
    victim.cookies.delete("abi_idp_device", domain="localhost.local", path="/idp")
    victim.cookies.delete("abi_idp_device")
    assert not victim.cookies.get("abi_idp_device")  # as before the upgrade
    _flood(service)
    victim.headers["x-abi-client-ip"] = "192.0.2.44"
    started = start(victim, hinted(VICTIM, prompt="login"))
    assert started.status_code == 303, started.text
    assert victim.cookies.get("abi_idp_device")


def test_an_admin_lifts_the_limits_of_a_flooded_address(service, mailer):
    from starlette.testclient import TestClient
    from test_admin import AsCaller

    from naas_abi_idp.admin import AdminAPI

    user = service.create_user(VICTIM)
    _flood(service)
    newcomer = at(service, "192.0.2.45")
    assert start(newcomer, hinted(VICTIM)).status_code == 429
    admin = TestClient(AsCaller(AdminAPI(service).app()))
    assert admin.post(f"/users/{user.id}/unlock").status_code == 200
    assert admin.post("/users/u_missing/unlock").status_code == 404
    assert start(newcomer, hinted(VICTIM)).status_code == 303


# -- 3. the Authlib floor ---------------------------------------------------------------


def test_authlib_is_required_from_the_release_that_accepts_every_loopback_issuer():
    """Without AUTHLIB_INSECURE_TRANSPORT, an http issuer on 127.0.0.1, [::1] or
    without a port needs Authlib's own loopback rule, complete from 1.8."""
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    spec = next(
        d for d in project["project"]["dependencies"] if d.startswith("authlib")
    )
    floor = re.search(r">=\s*([0-9.]+)", spec).group(1)
    assert tuple(int(p) for p in floor.split(".")[:2]) >= (1, 8)


@pytest.mark.parametrize(
    "issuer",
    ["http://127.0.0.1:9879/idp", "http://[::1]:9879/idp", "http://localhost/idp"],
)
def test_a_loopback_issuer_signs_in_without_the_insecure_flag(
    issuer, mailer, clock, monkeypatch
):
    from naas_abi_idp.adapters.memory import MemoryDocumentStore, MemorySecretStore
    from naas_abi_idp.configuration import ClientConfiguration
    from naas_abi_idp.service import IdPService

    monkeypatch.delenv("AUTHLIB_INSECURE_TRANSPORT", raising=False)
    config = IdPConfiguration(
        issuer=issuer,
        background_mail=False,
        clients=[
            ClientConfiguration(
                client_id="abi",
                secret="abi-secret-abi-secret",
                redirect_uris=[REDIRECT],
            )
        ],
    )
    service = IdPService(
        MemoryDocumentStore(), MemorySecretStore(), mailer, config, clock=clock
    )
    service.seed_clients(config.clients)
    service.create_user("alice@example.com")
    done = sign_in(
        browser(service), mailer, "alice@example.com", authorize_params(Pkce())
    )
    assert done.status_code == 302 and "code=" in done.headers["location"], done.text


# -- 4. refresh tokens of an older release ----------------------------------------------


def test_a_legacy_refresh_token_claims_no_auth_time(service, mailer):
    service.create_user("alice@example.com")
    client = browser(service)
    pkce = Pkce()
    query = callback_query(
        sign_in(client, mailer, "alice@example.com", authorize_params(pkce))
    )
    first = token(
        client,
        {
            "grant_type": "authorization_code",
            "code": query["code"][0],
            "redirect_uri": REDIRECT,
            "code_verifier": pkce.verifier,
        },
        auth=ABI,
    ).json()
    doc = service.store.get(REFRESH_TOKENS, token_id(first["refresh_token"]))
    legacy = {
        k: v
        for k, v in doc.data.items()
        if k not in ("auth_time", "family_created_at", "amr")
    }
    service.store.replace(doc, REFRESH_TOKENS, legacy)
    again = token(
        client,
        {"grant_type": "refresh_token", "refresh_token": first["refresh_token"]},
        auth=ABI,
    )
    assert again.status_code == 200, again.text
    claims = verify_jwt(service, again.json()["id_token"], audience="abi")
    assert "auth_time" not in claims and "amr" not in claims


# -- 5. a rehash that fails ---------------------------------------------------------------


def test_a_failing_rehash_never_fails_a_correct_secret(service, monkeypatch):
    client, secret = service.create_client("legacy robot", scopes=["jobs"])
    doc = service.store.get(CLIENTS, client.client_id)
    service.store.replace(
        doc, CLIENTS, {**doc.data, "secret_hash": hash_secret(secret)}
    )

    def broken(*args, **kwargs):
        raise RuntimeError("the store is down")

    monkeypatch.setattr(service, "upgrade_client_secret", broken)
    answer = token(
        at(service, "203.0.113.80"),
        {"grant_type": "client_credentials", "scope": "jobs"},
        auth=(client.client_id, secret),
    )
    assert answer.status_code == 200, answer.text


# -- 6. /authorize's budget ----------------------------------------------------------------


def test_the_authorize_budget_is_as_loose_as_the_request_budget():
    """Both count every sign-in started behind one address, which is every
    user's when a proxy is not trusted to forward the real one."""
    config = IdPConfiguration()
    assert config.rate_limit_authorize >= config.rate_limit_ip_sends


# -- nits ----------------------------------------------------------------------------------


def test_an_http_logo_is_dropped_with_a_warning(caplog):
    with caplog.at_level(logging.WARNING):
        branding = Branding(logo_url="http://cdn.example/logo.png")
    assert branding.logo_url is None
    assert "logo_url" in caplog.text
    with pytest.raises(ValueError):
        Branding(logo_url="javascript:alert(1)")


def test_an_old_code_key_outlives_a_code_and_a_replicas_reread(service, clock):
    config = service.configuration
    first, _ = service.keys.code_key()
    clock.advance(config.code_key_rotation_days * 86400 + 1)
    second, _ = service.keys.code_key()
    assert second != first
    clock.advance(config.code_ttl_seconds + 1)
    service.purge_expired()
    assert service.keys.code_key_by_id(first) is not None  # a replica may still use it
    clock.advance(REFRESH_SECONDS)
    service.purge_expired()
    assert service.keys.code_key_by_id(first) is None


def test_a_cross_site_logout_confirmation_ends_on_the_signed_out_page(service, mailer):
    """Documented: without a verified hint the confirmation does not return to
    the relying party."""
    service.create_user("alice@example.com")
    client = browser(service)
    sign_in(client, mailer, "alice@example.com", authorize_params(Pkce()))
    asked = client.get(
        f"{ROOT}/logout",
        params={"post_logout_redirect_uri": "http://localhost:9879/after"},
    )
    done = client.post(f"{ROOT}/logout", data={"csrf": csrf_of(asked.text)})
    assert done.status_code == 200 and "location" not in done.headers
    assert follow
