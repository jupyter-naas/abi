"""H9: whose ``X-Forwarded-For`` the API believes.

The client address is what per-IP limits (``/api/iam/token``, the IdP's sign-in
limits through ``x-abi-client-ip``) and audit logs key on. Only the stack's TLS
proxy may name it: a container on a shared network (a coding workspace, another
Dokploy app) that calls the API directly gets its own address, whatever it
sends.
"""

from __future__ import annotations

import ipaddress

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from naas_abi_core.apps.api.proxy_headers import (
    ProxyHeadersMiddleware,
    TrustedProxies,
)

CADDY = "172.18.0.9"
WORKSPACE = "172.19.0.4"


def _resolver(table: dict[str, list[str]], calls: list[str] | None = None):
    def resolve(name: str) -> set[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        if calls is not None:
            calls.append(name)
        if name not in table:
            raise OSError(f"{name}: not found")
        return {ipaddress.ip_address(a) for a in table[name]}

    return resolve


def _client(trusted: TrustedProxies, peer: str) -> TestClient:
    app = FastAPI()

    @app.get("/whoami")
    def whoami(request: Request) -> dict[str, str]:
        return {
            "client": request.client.host if request.client else "",
            "scheme": request.url.scheme,
        }

    return TestClient(ProxyHeadersMiddleware(app, trusted), client=(peer, 50000))


def test_the_named_proxy_names_the_client() -> None:
    trusted = TrustedProxies(
        "127.0.0.1,::1,caddy", resolve=_resolver({"caddy": [CADDY]})
    )
    client = _client(trusted, CADDY)
    answer = client.get(
        "/whoami",
        headers={"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"},
    ).json()
    assert answer == {"client": "203.0.113.7", "scheme": "https"}


def test_another_container_cannot_name_the_client() -> None:
    """A coding workspace or another Dokploy app on a shared network: its
    forged header is ignored, it keeps its own address."""
    trusted = TrustedProxies(
        "127.0.0.1,::1,caddy", resolve=_resolver({"caddy": [CADDY]})
    )
    client = _client(trusted, WORKSPACE)
    answer = client.get(
        "/whoami",
        headers={"X-Forwarded-For": "198.51.100.1", "X-Forwarded-Proto": "https"},
    ).json()
    assert answer == {"client": WORKSPACE, "scheme": "http"}


def test_the_rightmost_untrusted_hop_is_the_client() -> None:
    """A client that sends its own X-Forwarded-For through the proxy: the proxy
    appends the address it saw, and that one counts."""
    trusted = TrustedProxies("caddy", resolve=_resolver({"caddy": [CADDY]}))
    client = _client(trusted, CADDY)
    answer = client.get(
        "/whoami", headers={"X-Forwarded-For": "198.51.100.1, 203.0.113.7"}
    ).json()
    assert answer["client"] == "203.0.113.7"


def test_addresses_and_networks_still_work() -> None:
    trusted = TrustedProxies("10.0.0.0/8,192.0.2.1", resolve=_resolver({}))
    assert "10.1.2.3" in trusted
    assert "192.0.2.1" in trusted
    assert "192.0.2.2" not in trusted
    assert None not in trusted
    assert "not-an-address" not in trusted


def test_a_name_is_resolved_again_after_its_ttl() -> None:
    """The proxy's container can restart with another address."""
    table = {"caddy": [CADDY]}
    calls: list[str] = []
    now = [0.0]
    trusted = TrustedProxies(
        "caddy", resolve=_resolver(table, calls), ttl_seconds=30, clock=lambda: now[0]
    )
    trusted.refresh_if_stale()
    assert CADDY in trusted
    table["caddy"] = ["172.18.0.11"]
    now[0] = 10.0
    trusted.refresh_if_stale()
    assert calls == ["caddy"]
    now[0] = 31.0
    trusted.refresh_if_stale()
    assert calls == ["caddy", "caddy"]
    assert CADDY not in trusted
    assert "172.18.0.11" in trusted


def test_a_name_that_does_not_resolve_trusts_nobody() -> None:
    trusted = TrustedProxies("127.0.0.1,dokploy-traefik", resolve=_resolver({}))
    trusted.refresh_if_stale()
    assert "127.0.0.1" in trusted
    assert "10.0.1.5" not in trusted


def test_star_trusts_every_peer() -> None:
    trusted = TrustedProxies("*", resolve=_resolver({}))
    assert "10.0.1.5" in trusted


@pytest.mark.parametrize("value", [None, ""])
def test_the_default_stays_loopback_and_private_networks(monkeypatch, value) -> None:
    """Unset (a bare run, `abi dev`), the default is unchanged; the deploy
    templates set FORWARDED_ALLOW_IPS to their proxy."""
    from naas_abi_core.apps.api import api as api_module

    if value is None:
        monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    else:
        monkeypatch.setenv("FORWARDED_ALLOW_IPS", value)
    assert api_module.trusted_proxy_ips() == api_module._DEFAULT_TRUSTED_PROXIES


def test_the_served_app_reads_forwarded_headers_from_the_configured_proxy(
    monkeypatch,
) -> None:
    from naas_abi_core.apps.api import api as api_module

    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1,caddy")
    monkeypatch.setattr(api_module, "get_app", lambda: FastAPI())
    served = api_module.get_served_app()
    assert isinstance(served, ProxyHeadersMiddleware)
    assert served.trusted.spec == "127.0.0.1,caddy"


def test_a_name_with_two_addresses_of_one_family_trusts_none() -> None:
    """H9 (review): every container with the alias answers the name. On
    Dokploy's shared network another app can add `aliases: [dokploy-traefik]`:
    two addresses for the name means it cannot tell which is the proxy."""
    trusted = TrustedProxies(
        "127.0.0.1,dokploy-traefik",
        resolve=_resolver({"dokploy-traefik": ["10.0.1.5", "10.0.1.9"]}),
    )
    trusted.refresh_if_stale()
    assert "10.0.1.5" not in trusted
    assert "10.0.1.9" not in trusted
    assert "127.0.0.1" in trusted


def test_one_address_per_family_is_one_proxy() -> None:
    trusted = TrustedProxies(
        "caddy", resolve=_resolver({"caddy": ["172.18.0.9", "fd00::9"]})
    )
    trusted.refresh_if_stale()
    assert "172.18.0.9" in trusted
    assert "fd00::9" in trusted


def test_a_failed_lookup_keeps_the_last_address_for_a_while_and_retries_soon() -> None:
    """A proxy that restarts does not put every user behind its address: the
    last good address stays trusted for a short grace, and the name is looked
    up again after a short backoff, not a full TTL."""
    table = {"caddy": [CADDY]}
    calls: list[str] = []
    now = [0.0]
    trusted = TrustedProxies(
        "caddy",
        resolve=_resolver(table, calls),
        ttl_seconds=30,
        retry_seconds=5,
        grace_seconds=60,
        clock=lambda: now[0],
    )
    trusted.refresh_if_stale()
    del table["caddy"]
    now[0] = 31.0
    trusted.refresh_if_stale()
    assert CADDY in trusted  # the last good address, in its grace
    now[0] = 33.0
    trusted.refresh_if_stale()
    assert calls == ["caddy", "caddy"]  # no retry before the backoff
    now[0] = 36.5
    trusted.refresh_if_stale()
    assert calls == ["caddy", "caddy", "caddy"]
    now[0] = 92.0  # past the grace, still no answer
    trusted.refresh_if_stale()
    assert CADDY not in trusted
    table["caddy"] = ["172.18.0.11"]
    now[0] = 98.0
    trusted.refresh_if_stale()
    assert "172.18.0.11" in trusted
