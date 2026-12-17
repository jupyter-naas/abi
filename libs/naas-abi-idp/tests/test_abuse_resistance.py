"""Abuse resistance: nobody locks a person out of sign-in, floods their mailbox,
tells registered addresses apart or exhausts the provider (audit #904: D1 to D5)."""

from __future__ import annotations

import time

import pytest
from support import (
    ROOT,
    Pkce,
    authorize_params,
    browser,
    csrf_of,
    follow,
    start,
    token,
)

from naas_abi_idp.adapters.memory import MemoryDocumentStore
from naas_abi_idp.limits import RateLimiter
from naas_abi_idp.models import AUTH_REQUESTS, COLLECTIONS
from naas_abi_idp.ports import InvalidCode, RateLimited
from naas_abi_idp.secrets_hash import hash_secret
from naas_abi_idp.service import client_key

VICTIM = "admin@corp.example"
PASSWORD = "a long and right password"
ROBOT = ("robot", "robot-secret-robot-secret")


def hinted(email: str, **overrides: str) -> dict[str, str]:
    return authorize_params(Pkce(), login_hint=email, **overrides)


def at(service, ip: str, **headers):
    return browser(service, **{"x-abi-client-ip": ip, **headers})


def other_than(code: str) -> str:
    return str((int(code) + 1) % 10 ** len(code)).zfill(len(code))


def sign_in_with_a_hint(client, mailer, email: str, **overrides: str):
    """``/authorize`` with a hint, then the code it mailed: the final response."""
    started = start(client, hinted(email, **overrides))
    assert started.status_code == 303, started.text
    page = follow(client, started)
    return client.post(
        f"{ROOT}/login/code",
        data={
            "csrf": csrf_of(page.text),
            "email": email,
            "code": mailer.last_code(email),
        },
    )


def auth_requests(service) -> int:
    return len(service.store.find(AUTH_REQUESTS, limit=500).items)


# -- D1: one attacker cannot lock a person out or flood their mailbox ---------------


def test_a_known_browser_still_gets_a_code_while_its_address_is_flooded(
    service, mailer
):
    service.create_user(VICTIM)
    victim = at(service, "198.51.100.7")
    assert sign_in_with_a_hint(victim, mailer, VICTIM).status_code == 302
    assert victim.cookies.get("abi_idp_device")
    mailer.sent.clear()
    # Six addresses, five requests each, for the victim's address.
    for n in range(6):
        attacker = at(service, f"203.0.113.{n}")
        for _ in range(5):
            start(attacker, hinted(VICTIM))
    flood = len(mailer.sent)
    assert flood <= service.configuration.rate_limit_email_sends_per_address
    # The victim, from a fresh address, with the browser it signed in with.
    victim.headers["x-abi-client-ip"] = "192.0.2.44"
    done = sign_in_with_a_hint(victim, mailer, VICTIM, prompt="login")
    assert done.status_code == 302, done.text
    assert len(mailer.sent) == flood + 1


def test_the_mail_to_one_address_is_bounded_whatever_the_number_of_clients(
    service, mailer, clock
):
    service.create_user(VICTIM)
    config = service.configuration
    for window in range(30):
        for n in range(20):
            try:
                service.request_code(VICTIM, f"2001:db8:{window}:{n}::1")
            except RateLimited:
                pass
        clock.advance(config.rate_limit_window_seconds + 1)
    assert 0 < len(mailer.sent) <= config.rate_limit_email_sends_per_address_per_day
    assert config.rate_limit_email_sends_per_address <= 10


def test_ipv6_clients_are_grouped_by_their_64(service):
    assert client_key("2001:db8:1:2::1") == client_key("2001:db8:1:2:abcd::5")
    assert client_key("2001:db8:1:2::1") != client_key("2001:db8:1:3::1")
    assert client_key("::ffff:192.0.2.1") == client_key("192.0.2.1") == "192.0.2.1"
    assert client_key("principal:module/p/x") == "principal:module/p/x"
    assert client_key(None) == "-"
    service.create_user("bob@example.com")
    config = service.configuration
    for i in range(config.rate_limit_email_sends):
        service.request_code("bob@example.com", f"2001:db8:1:2::{i + 1}")
    with pytest.raises(RateLimited):
        service.request_code("bob@example.com", "2001:db8:1:2:ffff::9")
    assert service.request_code("bob@example.com", "2001:db8:1:3::1") is True


def test_failures_from_everywhere_do_not_slow_down_a_known_browser(service, mailer):
    config = service.configuration
    config.max_failures_per_address = 3
    service.create_user(VICTIM)
    device = service.remember_device(None, VICTIM)
    for n in range(5):
        service.request_code(VICTIM, f"203.0.113.{n}", requester=f"a{n}")
        with pytest.raises(InvalidCode):
            service.verify_code(
                VICTIM,
                other_than(mailer.last_code(VICTIM)),
                f"203.0.113.{n}",
                requester=f"a{n}",
            )
    service.request_code(VICTIM, "192.0.2.1", requester="me", device=device)
    code = mailer.last_code(VICTIM)
    with pytest.raises(InvalidCode):  # a typo: the code takes more than one guess
        service.verify_code(
            VICTIM, other_than(code), "192.0.2.1", requester="me", device=device
        )
    assert service.verify_code(VICTIM, code, "192.0.2.1", requester="me", device=device)


def test_password_guesses_from_elsewhere_do_not_refuse_a_known_browser(service):
    service.configuration.password_login_enabled = True
    service.create_user(VICTIM, password=PASSWORD)
    device = service.remember_device(None, VICTIM)
    for n in range(20):
        try:
            service.verify_password(VICTIM, "wrong", f"203.0.113.{n}")
        except (InvalidCode, RateLimited):
            pass
    assert service.verify_password(VICTIM, PASSWORD, "192.0.2.9", device=device)


def test_other_sign_ins_codes_never_evict_a_known_browsers_code(service, mailer):
    config = service.configuration
    for name in (
        "rate_limit_email_sends",
        "rate_limit_email_sends_per_address",
        "rate_limit_email_sends_per_address_per_day",
        "rate_limit_email_sends_per_window",
        "rate_limit_ip_sends",
    ):
        setattr(config, name, 10**6)
    service.create_user(VICTIM)
    device = service.remember_device(None, VICTIM)
    service.request_code(VICTIM, "192.0.2.1", requester="victim", device=device)
    code = mailer.last_code(VICTIM)
    for n in range(200):
        service.request_code(VICTIM, f"203.0.113.{n % 250}", requester=f"a{n}")
    assert service.verify_code(
        VICTIM, code, "192.0.2.1", requester="victim", device=device
    )


def test_a_device_is_known_for_the_addresses_it_signed_in_as_only(service):
    device = service.remember_device(None, "alice@example.com")
    assert service.known_device(device, "alice@example.com")
    assert service.known_device(device, "ALICE@example.com")
    assert not service.known_device(device, "bob@example.com")
    assert not service.known_device("forged", "alice@example.com")
    assert not service.known_device(None, "alice@example.com")
    assert service.remember_device(device, "bob@example.com") == device
    assert service.known_device(device, "bob@example.com")


class _Busy(MemoryDocumentStore):
    """A counter someone else changes every time: each compare-and-set fails."""

    def replace(self, doc, collection, data):
        return None


def test_a_busy_shared_counter_does_not_refuse_when_told_so(clock):
    store = _Busy()
    for spec in COLLECTIONS:
        store.ensure(spec)
    limiter = RateLimiter(store, 300, clock)
    limiter.consume("k", 5)  # creates the counter
    with pytest.raises(RateLimited):
        limiter.consume("k", 5)
    assert limiter.consume("k", 5, busy_allows=True) >= 0


# -- D2: the client's budget does not reveal which addresses are registered -----------


def test_the_client_budget_does_not_tell_registered_addresses_apart(service):
    service.create_user("alice@example.com")
    client = at(service, "203.0.113.50")
    for i in range(service.configuration.rate_limit_ip_attempts):
        assert start(client, hinted(f"ghost{i}@example.com")).status_code == 303

    def probe(email: str):
        answer = start(client, hinted(email))
        headers = sorted(
            (k, v) for k, v in answer.headers.items() if k.lower() != "set-cookie"
        )
        return answer.status_code, headers, answer.content

    known, unknown = probe("alice@example.com"), probe("nobody@example.com")
    assert known == unknown
    assert known[0] == 303


def test_a_registered_and_an_unknown_address_cost_a_guess_the_same(service, mailer):
    from test_service import _CountingStore

    from naas_abi_idp.adapters.memory import MemorySecretStore
    from naas_abi_idp.service import IdPService

    store = _CountingStore()
    probe = IdPService(
        store, MemorySecretStore(), mailer, service.configuration, clock=service.clock
    )
    probe.create_user("known@example.com")
    runs = {}
    for email in ("known@example.com", "unknown@example.com"):
        probe.request_code(email, "203.0.113.9", requester="r")
        store.ops.clear()
        with pytest.raises(InvalidCode):
            probe.verify_code(email, "00000000", "203.0.113.9", requester="r")
        runs[email] = list(store.ops)
    assert runs["known@example.com"] == runs["unknown@example.com"]


# -- D3: client authentication is cheap, and failures are budgeted --------------------


def test_client_secrets_are_checked_in_well_under_a_millisecond(service):
    client = service.get_client("abi")
    assert client.secret_hash.startswith("sha256$")
    began = time.perf_counter()
    for _ in range(200):
        assert not client.check_client_secret("wrong")
    assert (time.perf_counter() - began) / 200 < 0.001
    assert client.check_client_secret("abi-secret-abi-secret")


def test_failed_client_authentication_is_budgeted_per_client(service):
    config = service.configuration
    form = {"grant_type": "client_credentials", "scope": "jobs"}
    attacker = at(service, "203.0.113.60")
    for _ in range(config.rate_limit_client_auth_failures):
        assert token(attacker, form, auth=(ROBOT[0], "wrong")).status_code == 401
    refused = token(attacker, form, auth=ROBOT)
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) > 0
    revoked = attacker.post(
        f"{ROOT}/revoke", data={"token": "x"}, auth=(ROBOT[0], "wrong")
    )
    assert revoked.status_code == 429
    # Another client is not refused.
    assert token(at(service, "203.0.113.61"), form, auth=ROBOT).status_code == 200


def test_a_legacy_scrypt_client_secret_still_signs_in_and_is_rehashed(service):
    from naas_abi_idp.models import CLIENTS

    client, secret = service.create_client("legacy robot", scopes=["jobs"])
    doc = service.store.get(CLIENTS, client.client_id)
    service.store.replace(
        doc, CLIENTS, {**doc.data, "secret_hash": hash_secret(secret)}
    )
    form = {"grant_type": "client_credentials", "scope": "jobs"}
    answer = token(at(service, "203.0.113.62"), form, auth=(client.client_id, secret))
    assert answer.status_code == 200, answer.text
    assert service.get_client(client.client_id).secret_hash.startswith("sha256$")


def test_seeding_rehashes_a_configured_secret_kept_with_scrypt(service, configuration):
    from naas_abi_idp.models import CLIENTS

    doc = service.store.get(CLIENTS, "abi")
    service.store.replace(
        doc, CLIENTS, {**doc.data, "secret_hash": hash_secret("abi-secret-abi-secret")}
    )
    service.seed_clients(configuration.clients)
    assert service.get_client("abi").secret_hash.startswith("sha256$")


# -- D4: only Nexus's route says where a browser is -----------------------------------


@pytest.mark.parametrize(
    "caller,user_id",
    [("module/p/x", ""), ("api", "usr_1"), ("engine", ""), (None, "")],
)
def test_a_caller_other_than_the_route_cannot_choose_the_client_address(
    service, caller, user_id
):
    service.create_user(VICTIM)
    config = service.configuration
    other = browser(service, caller=caller, user_id=user_id)
    for n in range(config.rate_limit_email_sends):
        other.headers["x-abi-client-ip"] = f"203.0.113.{n}"  # a fresh one each time
        assert start(other, hinted(VICTIM)).status_code == 303
    other.headers["x-abi-client-ip"] = "203.0.113.200"
    assert start(other, hinted(VICTIM)).status_code == 429
    # Nor is the address it names charged: that client still gets its codes.
    assert start(at(service, "203.0.113.0"), hinted(VICTIM)).status_code == 303


def test_a_module_without_the_header_is_limited_too(service):
    service.create_user(VICTIM)
    module = browser(service, caller="module/p/x")
    del module.headers["x-abi-client-ip"]
    for _ in range(service.configuration.rate_limit_email_sends):
        assert start(module, hinted(VICTIM)).status_code == 303
    assert start(module, hinted(VICTIM)).status_code == 429


# -- D5: /authorize's side effects ------------------------------------------------------


def test_authorize_past_its_budget_is_refused_and_writes_nothing(service):
    client = at(service, "203.0.113.70")
    for _ in range(service.configuration.rate_limit_authorize):
        assert start(client, authorize_params(Pkce())).status_code == 200
    before = auth_requests(service)
    refused = start(client, authorize_params(Pkce()))
    assert refused.status_code == 429
    assert "abi_idp_login" not in refused.headers.get("set-cookie", "")
    assert auth_requests(service) == before
    # Another client is not refused.
    assert (
        start(at(service, "203.0.113.71"), authorize_params(Pkce())).status_code == 200
    )


def test_a_cross_site_authorize_sends_no_mail_and_shows_the_filled_form(
    service, mailer
):
    service.create_user("alice@example.com")
    client = at(service, "203.0.113.72", **{"sec-fetch-site": "cross-site"})
    page = start(client, hinted("alice@example.com"))
    assert page.status_code == 200 and mailer.sent == []
    assert 'name="email" type="email" value="alice@example.com"' in page.text
    sent = client.post(
        f"{ROOT}/login/email",
        data={"csrf": csrf_of(page.text), "email": "alice@example.com"},
    )
    assert sent.status_code == 200 and len(mailer.sent) == 1


@pytest.mark.parametrize("site", ["same-origin", "same-site", "none"])
def test_a_same_site_authorize_mails_the_code(service, mailer, site):
    service.create_user("alice@example.com")
    client = at(service, "203.0.113.73", **{"sec-fetch-site": site})
    assert start(client, hinted("alice@example.com")).status_code == 303
    assert len(mailer.sent) == 1


def test_sign_up_creates_the_user_only_once_the_code_is_verified(service, mailer):
    service.configuration.signup_enabled = True
    client = at(service, "203.0.113.74")
    started = start(client, hinted("new@example.com"))
    assert started.status_code == 303
    assert service.find_user("new@example.com") is None
    page = follow(client, started)
    done = client.post(
        f"{ROOT}/login/code",
        data={
            "csrf": csrf_of(page.text),
            "email": "new@example.com",
            "code": mailer.last_code("new@example.com"),
        },
    )
    assert done.status_code == 302, done.text
    assert service.find_user("new@example.com") is not None
