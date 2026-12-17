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
import socket
import time
from collections.abc import Callable, Iterable

from naas_abi_core import logger
from starlette.types import ASGIApp, Receive, Scope, Send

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
    """The peers whose forwarded headers count: addresses, networks and names.

    A name is one proxy: it may resolve to one address per family (IPv4, IPv6).
    More than that means another container answers the name too (an alias on a
    shared network), so the name trusts nobody until it is one proxy again.
    """

    def __init__(
        self,
        spec: str,
        *,
        resolve: Callable[[str], Iterable[Address]] = resolve_host,
        ttl_seconds: float = 30.0,
        retry_seconds: float = 5.0,
        grace_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.spec = spec
        self.always = spec.strip() == "*"
        self.addresses: set[Address] = set()
        self.networks: set[Network] = set()
        self.names: list[str] = []
        self._resolve = resolve
        self._ttl = ttl_seconds
        self._retry = retry_seconds
        self._grace = grace_seconds
        self._clock = clock
        # Per name: its addresses and when they were last confirmed.
        self._known: dict[str, tuple[frozenset[Address], float]] = {}
        self._resolved: frozenset[Address] = frozenset()
        self._next_lookup: float | None = None
        self._refreshing = False
        self._warned: set[tuple[str, str]] = set()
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
            self._next_lookup is None or self._clock() >= self._next_lookup
        )

    def _warn_once(self, name: str, kind: str, message: str) -> None:
        if (name, kind) not in self._warned:
            logger.warning(message)
            self._warned.add((name, kind))

    def refresh_if_stale(self) -> None:
        """Look the names up again when it is time: after ``ttl_seconds``, or
        ``retry_seconds`` after a lookup that failed. A failed lookup keeps the
        last good addresses for ``grace_seconds`` from when they were
        confirmed (a proxy that restarts); a name never resolved, or one that
        answers for more than one proxy, trusts nobody."""
        if not self._stale():
            return
        now = self._clock()
        failed = False
        for name in self.names:
            try:
                found = set(self._resolve(name))
            except (OSError, ValueError) as error:
                failed = True
                self._warn_once(
                    name,
                    "unresolved",
                    f"FORWARDED_ALLOW_IPS: {name} does not resolve ({error}): its "
                    "forwarded headers count only while its last address is fresh",
                )
                continue
            families = [address.version for address in found]
            if not found or len(families) != len(set(families)):
                self._known.pop(name, None)
                self._warn_once(
                    name,
                    "ambiguous",
                    f"FORWARDED_ALLOW_IPS: {name} resolves to {sorted(map(str, found))}: "
                    "more than one container answers the name, so none is trusted",
                )
                continue
            self._known[name] = (frozenset(found), now)
            self._warned.discard((name, "unresolved"))
            self._warned.discard((name, "ambiguous"))
        for name, (_, confirmed) in list(self._known.items()):
            if now - confirmed > self._grace:
                del self._known[name]
        self._resolved = frozenset(
            address for addresses, _ in self._known.values() for address in addresses
        )
        self._next_lookup = now + (self._retry if failed else self._ttl)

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
