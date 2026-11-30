"""``X-Forwarded-For`` and ``X-Forwarded-Proto`` from trusted proxies only.

Uvicorn's own proxy headers trust addresses and networks. A Docker stack's
proxy has no fixed address, and trusting the private networks it lives in
trusts every container on them too: a coding workspace, another app on
Dokploy's shared network. Those could then pick the client address that per-IP
limits and audit logs key on.

``FORWARDED_ALLOW_IPS`` here also takes host names (``caddy``,
``dokploy-traefik``): each is resolved off the event loop, again after
``ttl_seconds``, so a proxy that restarts with another address stays trusted.
Addresses, networks (``10.0.0.0/8``) and ``*`` work as in uvicorn.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import time
from collections.abc import Callable, Iterable

from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

Address = ipaddress.IPv4Address | ipaddress.IPv6Address
Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def resolve_host(name: str) -> set[Address]:
    """Every address ``name`` resolves to (Docker's DNS on a stack network)."""
    return {
        ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        for info in socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP)
    }


def _hosts(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


class TrustedProxies:
    """The peers whose forwarded headers count: addresses, networks and names."""

    def __init__(
        self,
        spec: str,
        *,
        resolve: Callable[[str], Iterable[Address]] = resolve_host,
        ttl_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.spec = spec
        self.always = spec.strip() == "*"
        self.addresses: set[Address] = set()
        self.networks: set[Network] = set()
        self.names: list[str] = []
        self._resolve = resolve
        self._ttl = ttl_seconds
        self._clock = clock
        self._resolved: frozenset[Address] = frozenset()
        self._resolved_at: float | None = None
        self._refreshing = False
        self._unresolved: set[str] = set()
        if self.always:
            return
        for host in _hosts(spec):
            try:
                if "/" in host:
                    self.networks.add(ipaddress.ip_network(host, strict=False))
                else:
                    self.addresses.add(ipaddress.ip_address(host))
            except ValueError:
                self.names.append(host)

    def _stale(self) -> bool:
        return bool(self.names) and (
            self._resolved_at is None or self._clock() - self._resolved_at >= self._ttl
        )

    def refresh_if_stale(self) -> None:
        """Resolve the names again when their addresses are older than the TTL.
        A name that does not resolve trusts nobody until it does."""
        if not self._stale():
            return
        resolved: set[Address] = set()
        for name in self.names:
            try:
                resolved.update(self._resolve(name))
            except (OSError, ValueError) as error:
                if name not in self._unresolved:
                    logger.warning(
                        "FORWARDED_ALLOW_IPS: %s does not resolve (%s): its "
                        "forwarded headers are not trusted until it does",
                        name,
                        error,
                    )
                    self._unresolved.add(name)
                continue
            self._unresolved.discard(name)
        self._resolved = frozenset(resolved)
        self._resolved_at = self._clock()

    async def arefresh_if_stale(self) -> None:
        """``refresh_if_stale`` in a thread. One refresh at a time: requests
        that arrive meanwhile use the addresses already known."""
        if self._refreshing or not self._stale():
            return
        self._refreshing = True
        try:
            await asyncio.to_thread(self.refresh_if_stale)
        finally:
            self._refreshing = False

    def __contains__(self, host: object) -> bool:
        if self.always:
            return True
        if not isinstance(host, str) or not host:
            return False
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return False
        return (
            address in self.addresses
            or address in self._resolved
            or any(address in network for network in self.networks)
        )

    def client_host(self, x_forwarded_for: str) -> str:
        """The client: the rightmost hop no trusted proxy is (each proxy
        appends the address it saw)."""
        hops = [hop.strip() for hop in x_forwarded_for.split(",")]
        if self.always:
            return hops[0]
        for hop in reversed(hops):
            if hop not in self:
                return hop
        return hops[0]


class ProxyHeadersMiddleware:
    """Sets the request's client and scheme from the forwarded headers when,
    and only when, the peer is a trusted proxy."""

    def __init__(self, app: ASGIApp, trusted: TrustedProxies | str) -> None:
        self.app = app
        self.trusted = (
            trusted if isinstance(trusted, TrustedProxies) else TrustedProxies(trusted)
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            await self.trusted.arefresh_if_stale()
            client = scope.get("client")
            if client and client[0] in self.trusted:
                headers = dict(scope["headers"])
                proto = headers.get(b"x-forwarded-proto")
                if proto is not None:
                    value = proto.decode("latin1").strip()
                    if value in {"http", "https", "ws", "wss"}:
                        scope["scheme"] = (
                            value.replace("http", "ws")
                            if scope["type"] == "websocket"
                            else value
                        )
                forwarded_for = headers.get(b"x-forwarded-for")
                if forwarded_for is not None:
                    host = self.trusted.client_host(forwarded_for.decode("latin1"))
                    if host:
                        scope["client"] = (host, 0)
        await self.app(scope, receive, send)
