"""The coding stack's Docker API guard.

coderd and the CI runner never hold the host's Docker socket: each reaches
Docker through its own guard, on an internal network only it and its client
join. A guard forwards the Docker API calls its client needs and refuses the
rest, so a workspace template or a pushed workflow cannot get the host:

- A container it runs is on the guard's networks only, and reaches nothing
  else of the host: no privileged mode, added capabilities, security options, devices,
  host namespaces (pid, ipc, uts, user, cgroup, network), host paths, published
  ports, sysctls, runtimes or volume driver options. Any other host setting
  must be left empty.
- It labels what it creates (containers, volumes) and acts on nothing else: the
  stack's own containers and volumes stay out of reach, by id or by name. No
  container it makes takes a reserved name or alias (Forgejo's, on the CI
  network), a label Traefik or Compose acts on, or a Traefik route.
- It checks the image too: an image's labels carry over to its container, so
  one labelled for Traefik, Compose or this guard is refused. Containers keep no raw sockets
  (NET_RAW dropped) and no chosen MAC or IP address on the shared network.
  A container's own labels (its image's included) are checked again before it
  starts, so a tag moved after the check changes nothing.
- Named volumes listed in DOCKER_GUARD_SCRATCH_VOLUMES (the CI runner's shared
  tool cache) become anonymous volumes of the one container, so no job leaves
  files for another repository's job. With DOCKER_GUARD_VOLUME_SCOPE, a
  container mounts named volumes of its own scope only (a CI task's).
- On an upgrade route (attach, exec start), nothing the client sends past
  the request reaches the daemon until the daemon has handed the connection
  over (101); an error answer closes it.
- Builds (CI only) take no remote context, no host network and only tags under
  DOCKER_GUARD_BUILD_TAG_PREFIX, so no build replaces an image the stack runs.
- With DOCKER_GUARD_WORKSPACE_SUBNETS (Coder only), no two containers share a
  network: one connected to the guard's network goes on a network of its own
  (a /28 of that pool), which the stack's hub services (DOCKER_GUARD_HUBS, the
  Compose services on the guard's network) join under their names there. A
  container answers by its own name only (hostname, aliases), and its network
  goes with it. A loop joins the hubs recreated since, and removes the networks
  whose container is gone.

Standard library only; it runs in a stock Python image. Configuration, from
the environment:

    DOCKER_GUARD_NAME              label value of what this guard creates
    DOCKER_GUARD_NETWORKS          comma-separated networks containers may join
    DOCKER_GUARD_EXEC              "1": exec into its own containers
    DOCKER_GUARD_BUILD_TAG_PREFIX  set: image builds, tags under this prefix
    DOCKER_GUARD_SCRATCH_VOLUMES   comma-separated named volumes made anonymous
    DOCKER_GUARD_RESERVED_NAMES    comma-separated names no container, alias or
                                   hostname takes
    DOCKER_GUARD_VOLUME_SCOPE      regex: the scope of a container's name (its
                                   leading match); named volumes of that scope only
    DOCKER_GUARD_WORKSPACE_SUBNETS IPv4 pool of the containers' own networks
                                   (/28 each); set, no two containers share one
    DOCKER_GUARD_HUBS              comma-separated Compose services on the guard's
                                   networks that join each container's network
    DOCKER_GUARD_RECONCILE_SECONDS how often hubs and networks are put in step (10)
    DOCKER_GUARD_SOCKET            the Docker socket (/var/run/docker.sock)
    DOCKER_GUARD_PORT              listening port (2375)
"""

from __future__ import annotations

import http
import http.client
import ipaddress
import json
import os
import re
import socket
import socketserver
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode

LABEL = "org.naas.abi.docker-guard"
MAX_HEAD = 64 * 1024
MAX_JSON_BODY = 4 * 1024 * 1024
# The guard's own calls to the daemon (inspect, create).
CALL_TIMEOUT = 60.0
# act_runner's Docker client (v25) and Terraform's provider negotiate above it.
MIN_API_VERSION = (1, 41)
COPY_CHUNK = 64 * 1024

# -- A container's own network (DOCKER_GUARD_WORKSPACE_SUBNETS) ---------------

# The container a network was made for (its full id).
OWNER_LABEL = LABEL + ".container"
# Room for the container, the hubs and the gateway.
OWN_PREFIX = 28
# Hubs join every container's network: none of those may become their default
# route (Docker picks the endpoint of highest priority, 0 by default).
HUB_GW_PRIORITY = -1000
# GwPriority: Docker 28. An older daemon ignores it, and a hub would route
# through the last container network it joined.
MIN_ISOLATION_API = (1, 48)
COMPOSE_SERVICE = "com.docker.compose.service"

# -- Container create: what a host setting may hold ---------------------------

# Container (not host) settings: any value.
CONFIG_FIELDS = {
    "Hostname",
    "Domainname",
    "User",
    "AttachStdin",
    "AttachStdout",
    "AttachStderr",
    "ExposedPorts",
    "Tty",
    "OpenStdin",
    "StdinOnce",
    "Env",
    "Cmd",
    "Healthcheck",
    "ArgsEscaped",
    "Image",
    "Volumes",
    "WorkingDir",
    "Entrypoint",
    "NetworkDisabled",
    "MacAddress",
    "OnBuild",
    "Labels",
    "StopSignal",
    "StopTimeout",
    "Shell",
}
# Host settings that reach nothing outside the container: any value.
HOST_FIELDS_FREE = {
    "AutoRemove",
    "RestartPolicy",
    "Dns",
    "DnsOptions",
    "DnsSearch",
    "ExtraHosts",
    "GroupAdd",
    "Init",
    "Tmpfs",
    "ShmSize",
    "Memory",
    "MemoryReservation",
    "MemorySwap",
    "MemorySwappiness",
    "NanoCpus",
    "CpuShares",
    "CpuPeriod",
    "CpuQuota",
    "CpusetCpus",
    "CpusetMems",
    "PidsLimit",
    "Ulimits",
    "ConsoleSize",
    "ReadonlyRootfs",
    "CapDrop",
    "BlkioWeight",
    "ContainerIDFile",
}
# Host settings this guard checks one by one (_check_host_config).
HOST_FIELDS_CHECKED = {
    "NetworkMode",
    "Binds",
    "Mounts",
    "LogConfig",
    "SecurityOpt",
    "IpcMode",
    "CgroupnsMode",
    "OomScoreAdj",
    "Runtime",
    "Isolation",
    "MaskedPaths",
    "ReadonlyPaths",
}
LOG_DRIVERS = {"", "json-file", "local"}
# Labels other software on the host acts on: Traefik's routers (Dokploy's
# proxy), Compose's own bookkeeping, and this guard's ownership label.
LABEL_PREFIXES_DENIED = ("traefik.", "com.docker.compose.", "org.naas.abi.")
SECURITY_OPTS = {
    "no-new-privileges",
    "no-new-privileges:true",
    "no-new-privileges=true",
}
VOLUME_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
EXEC_FIELDS = {
    "AttachStdin",
    "AttachStdout",
    "AttachStderr",
    "ConsoleSize",
    "DetachKeys",
    "Tty",
    "Env",
    "Cmd",
    "Privileged",
    "User",
    "WorkingDir",
}


class Denied(Exception):
    """A request this guard refuses; the message says why."""

    status = 403
    reason = "Forbidden"


class NotFound(Denied):
    """An object that does not exist, or is not this guard's: the client sees
    the daemon's own answer for a missing one, and learns nothing of the
    stack's containers."""

    status = 404
    reason = "Not Found"


class BadRequest(Exception):
    """A request this guard cannot read."""


def _empty(value: Any) -> bool:
    if value is None or value is False or value == "" or value == 0:
        return True
    if isinstance(value, dict):
        return all(_empty(item) for item in value.values())
    if isinstance(value, list):
        return all(_empty(item) for item in value)
    return False


def _canonical(obj: Any, known: set[str], where: str) -> dict[str, Any]:
    """The JSON object with its keys spelled as Docker's fields.

    Docker decodes field names case-insensitively and keeps the last of a
    repeated one: a body could carry a second, differently cased copy of a
    field this guard checked. Keys are matched without case, a repeated field
    is refused, and the body forwarded is the one checked. A key that names no
    field this guard knows must hold an empty value."""
    if obj is None:
        return {}
    if not isinstance(obj, dict):
        raise Denied(f"{where} is not an object")
    by_fold = {name.casefold(): name for name in known}
    result: dict[str, Any] = {}
    for key, value in obj.items():
        if not key.isascii():
            raise Denied(f"{where}: field {key!r} is not ASCII")
        name = by_fold.get(key.casefold())
        if name is None:
            if _empty(value):
                continue
            raise Denied(f"{where}.{key} is not allowed")
        if name in result:
            raise Denied(f"{where}.{name} is given twice")
        result[name] = value
    return result


def _check_labels(labels: Any, what: str) -> None:
    if labels is None:
        return
    if not isinstance(labels, dict):
        raise Denied(f"{what}s are not an object")
    for key in labels:
        if str(key).lower().startswith(LABEL_PREFIXES_DENIED):
            raise Denied(f"{what} {key} is not allowed")


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise Denied(f"field {key!r} is given twice")
        seen[key] = value
    return seen


def _load_json(body: bytes) -> Any:
    if not body.strip():
        return None
    try:
        return json.loads(body, object_pairs_hook=_unique_keys)
    except RecursionError as error:
        raise Denied("body is nested too deeply") from error
    except (ValueError, UnicodeDecodeError) as error:
        raise Denied(f"body is not JSON: {error}") from error


# -- The Docker daemon, as this guard asks it ----------------------------------


class Upstream:
    """Requests this guard makes of its own: inspecting and creating."""

    def __init__(self, socket_path: str):
        self.socket_path = socket_path

    def connect(self) -> socket.socket:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(self.socket_path)
        return sock

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        connection = http.client.HTTPConnection("docker", timeout=CALL_TIMEOUT)
        sock = self.connect()
        sock.settimeout(CALL_TIMEOUT)
        connection.sock = sock
        try:
            payload = None if body is None else json.dumps(body).encode()
            headers = {"Content-Type": "application/json"} if payload else {}
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            data = response.read()
            try:
                parsed = json.loads(data) if data else None
            except ValueError:
                parsed = None
            return response.status, parsed
        finally:
            connection.close()


# -- Policy --------------------------------------------------------------------


def _denied_label(container: dict[str, Any]) -> str | None:
    """A label of the container, its image's included, that Traefik, Compose
    or this guard acts on (besides the guard's own two)."""
    for key, value in ((container.get("Config") or {}).get("Labels") or {}).items():
        if key == LABEL or (key == "traefik.enable" and value == "false"):
            continue
        if str(key).lower().startswith(LABEL_PREFIXES_DENIED):
            return str(key)
    return None


def _with_id(request: Request, value: str) -> str:
    """The request's path with its ``id`` part replaced: the full id this
    guard checked, so the daemon acts on the very object it checked."""
    assert request.found is not None
    start, end = request.found.span("id")
    return request.path[:start] + value + request.path[end:]


@dataclass
class Request:
    method: str
    path: str  # without the API version prefix
    version: str  # "/v1.47" or ""
    query: list[tuple[str, str]]
    body: bytes | None = None  # read when the route checks it
    found: re.Match[str] | None = None  # the route's match of ``path``

    def query_values(self, name: str) -> list[str]:
        return [value for key, value in self.query if key == name]


@dataclass
class Decision:
    """What to send the daemon: the path (version prefix included), its query
    and, when the guard read the body, the body to forward."""

    path: str
    query: list[tuple[str, str]]
    body: bytes | None = None
    hijack: bool = False
    # Answered by the guard itself, the daemon not asked again: (status, JSON).
    reply: tuple[int, Any] | None = None

    @property
    def target(self) -> str:
        return self.path + ("?" + urlencode(self.query) if self.query else "")


@dataclass
class Route:
    method: str
    pattern: re.Pattern[str]
    handler: Callable[..., Decision]
    reads_body: bool = False


@dataclass
class Policy:
    name: str
    networks: frozenset[str]
    exec_allowed: bool = False
    build_tag_prefix: str | None = None
    scratch_volumes: frozenset[str] = frozenset()
    reserved_names: frozenset[str] = frozenset()
    volume_scope: re.Pattern[str] | None = None
    # container:<id> network mode (act runs a Docker action's step in its
    # job's namespace): CI only. A workspace in another's namespace would reach
    # its loopback, where code-server listens without a sign-in.
    shared_netns: bool = False
    # No two containers share a network: each gets its own, from this pool,
    # which the hubs (Compose services on the guard's networks) join.
    workspace_subnets: ipaddress.IPv4Network | None = None
    hubs: frozenset[str] = frozenset()
    routes: list[Route] = field(default_factory=list)
    # Network changes (own networks, hubs joining) one at a time: the
    # requests and the reconcile loop run in threads of their own.
    lock: threading.RLock = field(
        default_factory=threading.RLock, repr=False, compare=False
    )
    api_checked: bool = field(default=False, repr=False, compare=False)
    # Containers the loop left where they are, reported once each.
    reported: set[str] = field(default_factory=set, repr=False, compare=False)

    @classmethod
    def from_env(cls, env: dict[str, str]) -> Policy:
        name = env.get("DOCKER_GUARD_NAME", "").strip()
        networks = frozenset(
            n.strip()
            for n in env.get("DOCKER_GUARD_NETWORKS", "").split(",")
            if n.strip()
        )
        if not name or not networks:
            raise SystemExit("DOCKER_GUARD_NAME and DOCKER_GUARD_NETWORKS are required")
        hubs = frozenset(
            v.strip() for v in env.get("DOCKER_GUARD_HUBS", "").split(",") if v.strip()
        )
        pool = env.get("DOCKER_GUARD_WORKSPACE_SUBNETS", "").strip()
        workspace_subnets = None
        if pool:
            try:
                workspace_subnets = ipaddress.IPv4Network(pool)
            except ValueError as error:
                raise SystemExit(
                    f"DOCKER_GUARD_WORKSPACE_SUBNETS: {pool!r} is not an IPv4 "
                    f"network ({error})"
                ) from error
            if workspace_subnets.prefixlen > OWN_PREFIX:
                raise SystemExit(
                    f"DOCKER_GUARD_WORKSPACE_SUBNETS: {pool} is smaller than one "
                    f"/{OWN_PREFIX}"
                )
            if not hubs:
                raise SystemExit(
                    "DOCKER_GUARD_WORKSPACE_SUBNETS needs DOCKER_GUARD_HUBS: the "
                    "services each container's network joins"
                )
        return cls(
            name=name,
            networks=networks,
            exec_allowed=env.get("DOCKER_GUARD_EXEC", "0") == "1",
            build_tag_prefix=env.get("DOCKER_GUARD_BUILD_TAG_PREFIX", "").strip()
            or None,
            scratch_volumes=frozenset(
                v.strip()
                for v in env.get("DOCKER_GUARD_SCRATCH_VOLUMES", "").split(",")
                if v.strip()
            ),
            reserved_names=frozenset(
                v.strip().lower()
                for v in env.get("DOCKER_GUARD_RESERVED_NAMES", "").split(",")
                if v.strip()
            ),
            volume_scope=(
                re.compile(env["DOCKER_GUARD_VOLUME_SCOPE"])
                if env.get("DOCKER_GUARD_VOLUME_SCOPE", "").strip()
                else None
            ),
            shared_netns=env.get("DOCKER_GUARD_SHARED_NETNS", "0") == "1",
            workspace_subnets=workspace_subnets,
            hubs=hubs,
        )

    @property
    def isolating(self) -> bool:
        return self.workspace_subnets is not None

    def __post_init__(self) -> None:
        ident = r"(?P<id>[A-Za-z0-9][A-Za-z0-9_.-]*)"
        image = r"(?P<image>[A-Za-z0-9][A-Za-z0-9_.:/@-]*)"

        def route(method: str, path: str, handler, reads_body: bool = False) -> None:
            self.routes.append(
                Route(method, re.compile(f"^{path}$"), handler, reads_body)
            )

        for method in ("GET", "HEAD"):
            route(method, "/_ping", self._pass)
        route("GET", "/version", self._pass)
        route("GET", "/info", self._pass)
        route("GET", "/containers/json", self._list_own)
        route("POST", "/containers/create", self._create_container, reads_body=True)
        route("GET", f"/containers/{ident}/json", self._own_container)
        for action in ("stop", "kill", "wait", "resize", "pause", "unpause"):
            route("POST", f"/containers/{ident}/{action}", self._own_container)
        route(
            "POST", f"/containers/{ident}/start", self._start_container, reads_body=True
        )
        route(
            "POST",
            f"/containers/{ident}/restart",
            self._start_container,
            reads_body=True,
        )
        route("POST", f"/containers/{ident}/attach", self._attach, reads_body=True)
        for action in ("logs", "top", "stats", "changes"):
            route("GET", f"/containers/{ident}/{action}", self._own_container)
        for method in ("GET", "HEAD", "PUT"):
            route(method, f"/containers/{ident}/archive", self._own_container)
        route("DELETE", f"/containers/{ident}", self._remove_container)
        route("POST", f"/containers/{ident}/exec", self._create_exec, reads_body=True)
        route("POST", f"/exec/{ident}/start", self._start_exec, reads_body=True)
        route("POST", f"/exec/{ident}/resize", self._own_exec)
        route("GET", f"/exec/{ident}/json", self._own_exec)
        route("GET", "/images/json", self._pass)
        route("GET", f"/images/{image}/json", self._pass)
        route("GET", f"/distribution/{image}/json", self._pass)
        route("POST", "/images/create", self._pull)
        route("DELETE", f"/images/{image}", self._remove_image)
        route("POST", "/build", self._build)
        route("GET", "/networks", self._pass)
        route("GET", f"/networks/{ident}", self._own_network)
        route("POST", f"/networks/{ident}/connect", self._connect, reads_body=True)
        route(
            "POST", f"/networks/{ident}/disconnect", self._disconnect, reads_body=True
        )
        route("GET", "/volumes", self._list_own)
        route("POST", "/volumes/create", self._create_volume, reads_body=True)
        route("GET", f"/volumes/{ident}", self._own_volume)
        route("DELETE", f"/volumes/{ident}", self._own_volume)

    # -- Dispatch --------------------------------------------------------------

    def match(self, method: str, path: str) -> tuple[Route, re.Match[str]]:
        for route in self.routes:
            if route.method != method:
                continue
            found = route.pattern.match(path)
            if found:
                return route, found
        raise Denied(f"{method} {path} is not allowed")

    def decide(self, request: Request, upstream: Upstream) -> Decision:
        route, found = self.match(request.method, request.path)
        request.found = found
        try:
            return route.handler(request, upstream, **found.groupdict())
        except (TypeError, AttributeError, ValueError, KeyError) as error:
            # A field of the wrong type (Mounts: 5): refused, not a dropped
            # connection.
            raise Denied(f"malformed request: {error}") from error

    def _forward(self, request: Request, path: str | None = None, **kwargs) -> Decision:
        return Decision(
            path=request.version + (path if path is not None else request.path),
            query=list(request.query),
            **kwargs,
        )

    # -- Ownership ---------------------------------------------------------------

    def _owned(self, labels: Any) -> bool:
        return isinstance(labels, dict) and labels.get(LABEL) == self.name

    def _inspect_own(self, upstream: Upstream, ref: str) -> dict[str, Any]:
        status, data = upstream.call("GET", f"/containers/{quote(ref, safe='')}/json")
        if (
            status != 200
            or not isinstance(data, dict)
            or not self._owned((data.get("Config") or {}).get("Labels"))
        ):
            raise NotFound(f"No such container: {ref}")
        return data

    def _container(self, upstream: Upstream, ref: str) -> str:
        return str(self._inspect_own(upstream, ref)["Id"])

    def _volume_owned(self, upstream: Upstream, name: str) -> bool | None:
        """True: this guard's; False: another's; None: no such volume."""
        status, data = upstream.call("GET", f"/volumes/{quote(name, safe='')}")
        if status == 404:
            return None
        if status != 200 or not isinstance(data, dict):
            raise Denied(f"volume {name} could not be inspected")
        return self._owned(data.get("Labels"))

    def _claim_volume(
        self, upstream: Upstream, name: str, scope: str | None, claims: list[str]
    ) -> None:
        """A named volume a container mounts: this guard's, or to be made
        (``claims``, once every other check of the create passed). With a
        volume scope, of the container's own scope (a CI task's)."""
        if not VOLUME_NAME.match(name):
            raise Denied(f"{name!r} is not a volume name")
        if self.volume_scope is not None and (
            scope is None or self._scope(name) != scope
        ):
            raise Denied(f"volume {name} is not of this container's task")
        owned = self._volume_owned(upstream, name)
        if owned is False:
            raise Denied(f"volume {name} is not one of this guard's")
        if owned is None and name not in claims:
            claims.append(name)

    def _make_volume(self, upstream: Upstream, body: dict[str, Any]) -> Any:
        """Create a volume and check what Docker made: a create of a name that
        exists (another guard made it meanwhile) answers with that volume."""
        status, made = upstream.call("POST", "/volumes/create", body)
        if status not in (200, 201) or not isinstance(made, dict):
            raise Denied(f"volume {body.get('Name')} could not be created")
        if not self._owned(made.get("Labels")):
            raise Denied(f"volume {made.get('Name')} is not one of this guard's")
        return made

    def _shared_network(self, upstream: Upstream, mode: str, scope: str | None) -> str:
        """container:<ref>, another container's network namespace: act runs a
        Docker action's step in its job's. Only a container this guard made,
        of the same task (CI); checked again at start."""
        if not self.shared_netns:
            raise Denied(f"network {mode!r} is not allowed")
        data = self._inspect_own(upstream, mode.split(":", 1)[1])
        if self.volume_scope is not None and (
            scope is None or self._scope(str(data.get("Name", "")).lstrip("/")) != scope
        ):
            raise Denied(f"network {mode!r} is not of this container's task")
        return f"container:{data['Id']}"

    def _scope(self, name: str) -> str | None:
        if self.volume_scope is None:
            return None
        found = self.volume_scope.match(name)
        return found.group(0) if found else None

    def _network(self, upstream: Upstream, ref: str) -> str:
        """The name of an allowed network ``ref`` names (a name or an id)."""
        if ref in self.networks:
            return ref
        if ref.startswith("container:") or ref in ("host", "none", "bridge", "default"):
            raise Denied(f"network {ref!r} is not allowed")
        status, data = upstream.call("GET", f"/networks/{quote(ref, safe='')}")
        name = data.get("Name") if status == 200 and isinstance(data, dict) else None
        if name not in self.networks:
            raise Denied(f"network {ref!r} is not allowed")
        return str(name)

    # -- A container's own network (isolating) -------------------------------------

    def own_network(self, full: str) -> str:
        """The network made for the container whose full id is ``full``."""
        return f"{self.name}-ws-{full[:12]}"

    def _isolate(self, upstream: Upstream, full: str, endpoint: dict[str, Any]) -> None:
        """Put the container on its own network, with the hubs, and take it off
        the default bridge and the guard's shared networks. Caller holds the
        lock."""
        data = self._inspect_own(upstream, full)
        foreign = _foreign_names(data)
        if foreign:
            raise Denied(_answers_for(full, data, foreign))
        own = self._ensure_own_network(upstream, full)
        current = set((data.get("NetworkSettings") or {}).get("Networks") or {})
        if own not in current:
            status, answer = upstream.call(
                "POST",
                f"/networks/{quote(own, safe='')}/connect",
                {"Container": full, "EndpointConfig": endpoint},
            )
            if status != 200:
                raise Denied(
                    f"container {full[:12]} could not join {own}: {_message(answer)}"
                )
        for network in sorted(current & (self.networks | {"bridge"})):
            status, answer = upstream.call(
                "POST",
                f"/networks/{quote(network, safe='')}/disconnect",
                {"Container": full, "Force": True},
            )
            if status != 200:
                raise Denied(
                    f"container {full[:12]} could not leave {network}: {_message(answer)}"
                )
        self._join_hubs(upstream, own)

    def _check_own_network(self, upstream: Upstream, name: str, full: str) -> None:
        status, data = upstream.call("GET", f"/networks/{quote(name, safe='')}")
        if status != 200 or not isinstance(data, dict):
            raise Denied(f"network {name} could not be inspected")
        labels = data.get("Labels") or {}
        if labels.get(LABEL) != self.name or labels.get(OWNER_LABEL) != full:
            raise Denied(f"network {name} was not made for container {full[:12]}")

    def _ensure_own_network(self, upstream: Upstream, full: str) -> str:
        name = self.own_network(full)
        status, _ = upstream.call("GET", f"/networks/{quote(name, safe='')}")
        if status == 200:
            self._check_own_network(upstream, name, full)
            return name
        if status != 404:
            raise Denied(f"network {name} could not be inspected")
        self._require_api(upstream)
        for subnet in self._free_subnets(upstream):
            status, made = upstream.call(
                "POST",
                "/networks/create",
                {
                    "Name": name,
                    "Driver": "bridge",
                    # A bridge with a gateway: the container's way out, as the
                    # shared network was.
                    "Internal": False,
                    "Attachable": False,
                    "EnableIPv6": False,
                    "IPAM": {"Driver": "default", "Config": [{"Subnet": str(subnet)}]},
                    "Options": {},
                    "Labels": {LABEL: self.name, OWNER_LABEL: full},
                },
            )
            if status in (200, 201):
                return name
            if status == 409:
                self._check_own_network(upstream, name, full)
                return name
            # Taken meanwhile (another stack's guard on the same daemon).
            if "overlap" in _message(made).lower():
                continue
            raise Denied(f"network {name} could not be created: {_message(made)}")
        raise Denied(
            f"no free subnet left in DOCKER_GUARD_WORKSPACE_SUBNETS "
            f"({self.workspace_subnets}) for network {name}"
        )

    def _require_api(self, upstream: Upstream) -> None:
        if self.api_checked:
            return
        status, data = upstream.call("GET", "/version")
        text = str(data.get("ApiVersion", "")) if isinstance(data, dict) else ""
        try:
            version = tuple(int(n) for n in text.split("."))
        except ValueError:
            version = ()
        if status != 200 or version < MIN_ISOLATION_API:
            raise Denied(
                "a network of its own for each container needs Docker 28 or "
                f"later (API {'.'.join(map(str, MIN_ISOLATION_API))}); the "
                f"daemon answers API {text or 'unknown'}"
            )
        self.api_checked = True

    def _free_subnets(self, upstream: Upstream):
        """The pool's /28s that overlap no network of the daemon."""
        assert self.workspace_subnets is not None
        status, listed = upstream.call("GET", "/networks")
        if status != 200 or not isinstance(listed, list):
            raise Denied("networks could not be listed")
        used = []
        for network in listed:
            for config in ((network or {}).get("IPAM") or {}).get("Config") or []:
                try:
                    used.append(
                        ipaddress.ip_network(str(config.get("Subnet")), strict=False)
                    )
                except ValueError:
                    continue
        used = [
            n for n in used if n.version == 4 and n.overlaps(self.workspace_subnets)
        ]
        for subnet in self.workspace_subnets.subnets(new_prefix=OWN_PREFIX):
            if not any(subnet.overlaps(n) for n in used):
                yield subnet

    def _hubs(self, upstream: Upstream) -> list[tuple[str, set[str], list[str]]]:
        """(id, networks, aliases) of each hub: a container on the guard's
        networks whose Compose service is in DOCKER_GUARD_HUBS. A container
        any guard made is never one (the guards refuse Compose labels)."""
        hubs = []
        for network in sorted(self.networks):
            status, data = upstream.call("GET", f"/networks/{quote(network, safe='')}")
            if status != 200 or not isinstance(data, dict):
                continue
            for ident in list(data.get("Containers") or {}):
                status, found = upstream.call(
                    "GET", f"/containers/{quote(str(ident), safe='')}/json"
                )
                if status != 200 or not isinstance(found, dict):
                    continue
                labels = (found.get("Config") or {}).get("Labels") or {}
                if LABEL in labels or labels.get(COMPOSE_SERVICE) not in self.hubs:
                    continue
                networks = (found.get("NetworkSettings") or {}).get("Networks") or {}
                aliases = [
                    str(a)
                    for a in (networks.get(network) or {}).get("Aliases") or []
                    if a
                ]
                hubs.append((str(found["Id"]), set(networks), aliases))
        return hubs

    def _join_hubs(
        self,
        upstream: Upstream,
        network: str,
        hubs: list[tuple[str, set[str], list[str]]] | None = None,
    ) -> None:
        for ident, networks, aliases in self._hubs(upstream) if hubs is None else hubs:
            if network in networks:
                continue
            status, answer = upstream.call(
                "POST",
                f"/networks/{quote(network, safe='')}/connect",
                {
                    "Container": ident,
                    "EndpointConfig": {
                        "Aliases": aliases,
                        "GwPriority": HUB_GW_PRIORITY,
                    },
                },
            )
            if status == 200:
                networks.add(network)
            else:
                print(
                    f"docker-guard: hub {ident[:12]} could not join {network}: "
                    f"{_message(answer)}",
                    file=sys.stderr,
                    flush=True,
                )

    def _drop_network(self, upstream: Upstream, name: str) -> None:
        """Remove one of this guard's own networks, its hubs disconnected
        first. Caller holds the lock."""
        status, data = upstream.call("GET", f"/networks/{quote(name, safe='')}")
        if status != 200 or not isinstance(data, dict):
            return
        if (data.get("Labels") or {}).get(LABEL) != self.name:
            return
        for ident in list(data.get("Containers") or {}):
            upstream.call(
                "POST",
                f"/networks/{quote(name, safe='')}/disconnect",
                {"Container": str(ident), "Force": True},
            )
        status, answer = upstream.call("DELETE", f"/networks/{quote(name, safe='')}")
        if status not in (200, 204, 404):
            print(
                f"docker-guard: network {name} could not be removed: {_message(answer)}",
                file=sys.stderr,
                flush=True,
            )

    def reconcile(self, upstream: Upstream) -> None:
        """Hubs recreated since (docker compose up) join every own network; a
        network whose container is gone goes; a container of this guard still
        on its shared network (made before it isolated them) moves to its own."""
        if not self.isolating:
            return
        mine = json.dumps({"label": {f"{LABEL}={self.name}": True}})
        with self.lock:
            # Networks first: a network listed has its container in the list
            # that follows, unless the container is gone.
            status, networks = upstream.call("GET", f"/networks?filters={quote(mine)}")
            if status != 200 or not isinstance(networks, list):
                raise Denied("networks could not be listed")
            status, containers = upstream.call(
                "GET", f"/containers/json?all=1&filters={quote(mine)}"
            )
            if status != 200 or not isinstance(containers, list):
                raise Denied("containers could not be listed")
            alive = {str(c.get("Id")) for c in containers if isinstance(c, dict)}
            hubs = self._hubs(upstream)
            for network in networks:
                labels = (network or {}).get("Labels") or {}
                name, owner = str(network.get("Name")), labels.get(OWNER_LABEL)
                if labels.get(LABEL) != self.name or not owner:
                    continue
                if owner not in alive or name != self.own_network(str(owner)):
                    self._drop_network(upstream, name)
                    continue
                if all(name in networks for _, networks, _ in hubs):
                    continue
                # A hub joins only a container that answers for its own names.
                data = self._inspect_own(upstream, str(owner))
                foreign = _foreign_names(data)
                if foreign:
                    self._report(str(owner), _answers_for(str(owner), data, foreign))
                else:
                    self._join_hubs(upstream, name, hubs)
            for container in containers:
                joined = set(
                    (container.get("NetworkSettings") or {}).get("Networks") or {}
                )
                if joined & self.networks:
                    try:
                        self._isolate(upstream, str(container["Id"]), {})
                    except Denied as error:
                        self._report(str(container["Id"]), str(error))

    def _report(self, full: str, message: str) -> None:
        """Log what the loop leaves as it is, once per container."""
        if full in self.reported:
            return
        self.reported.add(full)
        print(f"docker-guard: left as it is: {message}", file=sys.stderr, flush=True)

    # -- Handlers ------------------------------------------------------------------

    def _pass(self, request: Request, upstream: Upstream, **_: str) -> Decision:
        return self._forward(request)

    def _own_network(self, request: Request, upstream: Upstream, id: str) -> Decision:
        """A network's inspection lists its containers: the guard's networks
        only."""
        try:
            name = self._network(upstream, id)
        except Denied as error:
            raise NotFound(f"network {id} not found") from error
        return self._forward(request, _with_id(request, name))

    def _list_own(self, request: Request, upstream: Upstream) -> Decision:
        """List only what this guard made: its label joins the filters."""
        raw = request.query_values("filters")
        filters: dict[str, Any] = {}
        if raw:
            try:
                filters = json.loads(raw[-1])
            except ValueError as error:
                raise Denied("filters is not JSON") from error
            if not isinstance(filters, dict):
                raise Denied("filters is not an object")
        normalized: dict[str, dict[str, bool]] = {}
        for key, values in filters.items():
            if isinstance(values, dict):
                normalized[key] = {str(v): True for v, on in values.items() if on}
            elif isinstance(values, list):
                normalized[key] = {str(v): True for v in values}
            else:
                raise Denied(f"filter {key} is not a list")
        normalized.setdefault("label", {})[f"{LABEL}={self.name}"] = True
        query = [(k, v) for k, v in request.query if k != "filters"]
        query.append(("filters", json.dumps(normalized)))
        return Decision(path=request.version + request.path, query=query)

    def _own_container(self, request: Request, upstream: Upstream, id: str) -> Decision:
        full = self._container(upstream, id)
        return self._forward(request, _with_id(request, full))

    def _start_container(
        self, request: Request, upstream: Upstream, id: str
    ) -> Decision:
        """A container runs on this guard's networks only. Created on the
        daemon's default bridge, it is moved before it starts (Terraform's
        Docker provider creates, disconnects the bridge, then connects)."""
        if not _empty(_load_json(request.body or b"")):
            raise Denied("a container is started without settings")
        for key, _ in request.query:
            if key not in ("detachKeys", "t", "signal"):
                raise Denied(f"start option {key} is not allowed")
        data = self._inspect_own(upstream, id)
        mode = str((data.get("HostConfig") or {}).get("NetworkMode") or "")
        if mode.startswith("container:"):
            if not self.shared_netns:
                raise Denied(f"container {id} is on network {mode}")
            # The namespace it shares: one of this guard's containers, on its
            # networks only.
            shared = self._inspect_own(upstream, mode.split(":", 1)[1])
            networks = set(
                ((shared.get("NetworkSettings") or {}).get("Networks") or {}).keys()
            )
        else:
            networks = set(
                ((data.get("NetworkSettings") or {}).get("Networks") or {}).keys()
            )
        if mode in ("host", "none"):
            raise Denied(f"container {id} is on network {mode}")
        # Its labels as the daemon made them, its image's included.
        denied = _denied_label(data)
        if denied:
            raise Denied(f"container {id} carries the label {denied}")
        full = str(data["Id"])
        if self.isolating:
            foreign = _foreign_names(data)
            if foreign:
                raise Denied(_answers_for(id, data, foreign))
            own = self.own_network(full)
            if networks != {own}:
                raise Denied(
                    f"container {id} is on {sorted(networks)}, not only its own "
                    f"network {own}"
                )
            with self.lock:
                self._check_own_network(upstream, own, full)
                # A hub recreated since (docker compose up) joins again.
                self._join_hubs(upstream, own)
        elif not networks or not networks <= self.networks:
            raise Denied(
                f"container {id} is on {sorted(networks)}, not only {sorted(self.networks)}"
            )
        return self._forward(request, _with_id(request, full), body=b"")

    def _attach(self, request: Request, upstream: Upstream, id: str) -> Decision:
        if request.body:
            raise Denied("an attach takes no body")
        decision = self._own_container(request, upstream, id)
        decision.body = b""
        decision.hijack = True
        return decision

    def _create_container(self, request: Request, upstream: Upstream) -> Decision:
        body = _load_json(request.body or b"")
        top = _canonical(
            body, CONFIG_FIELDS | {"HostConfig", "NetworkingConfig"}, "body"
        )
        # Every DNS name the container takes on its network: its name, its
        # hostname (Docker 25+ resolves it too), aliases below.
        names = [name.lstrip("/") for name in request.query_values("name")]
        # Docker names the container after the first: every check reads the
        # one name it takes.
        if len(names) > 1:
            raise Denied("a container takes one name at most")
        for name in names:
            self._check_name(name)
        hostname = str(top.get("Hostname") or "")
        domain = str(top.get("Domainname") or "")
        for name in (hostname, domain, f"{hostname}.{domain}" if domain else ""):
            if name:
                self._check_name(name)
        own_name = names[0] if names else ""
        if self.isolating:
            # The API calls a workspace's sidecar by its container name, with
            # that workspace's secret, on every workspace network it joins: a
            # container answering for another name would get the call.
            if hostname and hostname.lower() != own_name.lower():
                raise Denied(
                    f"a container's hostname is its container name "
                    f"({own_name or 'none given'}), not {hostname}"
                )
            if domain:
                raise Denied(
                    "a container answers by its container name only: no domain name"
                )
        if top.get("MacAddress"):
            raise Denied("a fixed MAC address is not allowed")
        self._check_image(upstream, str(top.get("Image") or ""))
        host = _canonical(
            top.pop("HostConfig", None),
            HOST_FIELDS_FREE | HOST_FIELDS_CHECKED | _HOST_FIELDS_EMPTY,
            "HostConfig",
        )
        for name in sorted(_HOST_FIELDS_EMPTY):
            if name in host and not _empty(host[name]):
                raise Denied(f"HostConfig.{name} is not allowed")
            host.pop(name, None)
        claims: list[str] = []
        self._check_host_config(
            host, upstream, self._scope(names[0]) if names else None, claims
        )
        networking = _canonical(
            top.pop("NetworkingConfig", None), {"EndpointsConfig"}, "NetworkingConfig"
        )
        endpoints = networking.get("EndpointsConfig") or {}
        if not isinstance(endpoints, dict):
            raise Denied("NetworkingConfig.EndpointsConfig is not an object")
        checked_endpoints = {}
        for network, settings in endpoints.items():
            name = self._network(upstream, network)
            checked_endpoints[name] = self._check_endpoint(settings, own_name)
        if host.get("NetworkMode") is None and checked_endpoints:
            host["NetworkMode"] = next(iter(checked_endpoints))
        # Isolating: made on the default bridge, then moved to its own network
        # with the endpoint settings it asked for on the guard's.
        moved: dict[str, Any] | None = None
        if self.isolating and (checked_endpoints or host.get("NetworkMode")):
            moved = next(iter(checked_endpoints.values()), {})
            host.pop("NetworkMode", None)
            checked_endpoints = {}
        # Without one, the daemon's default bridge: the container must leave it
        # for one of this guard's networks before it starts.
        labels = top.get("Labels") or {}
        if not isinstance(labels, dict):
            raise Denied("Labels is not an object")
        for key in labels:
            if str(key).lower().startswith(LABEL_PREFIXES_DENIED):
                raise Denied(f"label {key} is not allowed")
        # An image's own labels carry over: Traefik never routes to a container
        # this guard made, whatever its image says.
        top["Labels"] = {**labels, LABEL: self.name, "traefik.enable": "false"}
        top["HostConfig"] = host
        if checked_endpoints:
            top["NetworkingConfig"] = {"EndpointsConfig": checked_endpoints}
        # Every check passed: the named volumes it mounts, then the container.
        for name in claims:
            self._make_volume(upstream, {"Name": name, "Labels": {LABEL: self.name}})
        return self._make_container(request, upstream, top, moved)

    def _make_container(
        self,
        request: Request,
        upstream: Upstream,
        body: dict[str, Any],
        moved: dict[str, Any] | None = None,
    ) -> Decision:
        """Create the container and check what the daemon made: it resolves
        the image again (a tag moved since the check, another platform's
        variant), and the image's labels become the container's. One carrying
        a label Compose or Traefik act on is removed: Compose would adopt and
        start a stopped container of its project."""
        target = request.version + request.path
        if request.query:
            target += "?" + urlencode(request.query)
        status, made = upstream.call("POST", target, body)
        decision = Decision(path="", query=[], body=json.dumps(body).encode())
        if status != 201 or not isinstance(made, dict) or not made.get("Id"):
            decision.reply = (status, made if made is not None else {"message": ""})
            return decision
        ident = str(made["Id"])
        try:
            self._check_made(upstream, ident, str(body.get("Image") or ""))
            if moved is not None:
                with self.lock:
                    self._isolate(upstream, ident, moved)
        except Denied:
            # Fail closed: a container made but refused, or not checked, is
            # not left behind.
            removed, _ = upstream.call(
                "DELETE", f"/containers/{quote(ident, safe='')}?force=1&v=1"
            )
            if removed not in (200, 204, 404):
                print(
                    f"docker-guard: could not remove refused container {ident}",
                    file=sys.stderr,
                    flush=True,
                )
            raise
        decision.reply = (201, made)
        return decision

    def _check_made(self, upstream: Upstream, ident: str, image: str) -> None:
        """What the daemon made: its labels (its image's included), and, for an
        image this guard builds (act-*), the very image it runs, by id."""
        status, data = upstream.call("GET", f"/containers/{quote(ident, safe='')}/json")
        if status != 200 or not isinstance(data, dict) or data.get("Id") != ident:
            raise Denied(f"container {ident} could not be inspected")
        denied = _denied_label(data)
        if denied:
            raise Denied(f"the container's image carries the label {denied}")
        if self._built_here(image):
            self._check_built_image(upstream, str(data.get("Image") or ""), image)

    def _built_here(self, image: str) -> bool:
        """An image name this guard builds (act-*): one tag for every repository
        and stack on the host, so only the image this guard built runs."""
        return bool(self.build_tag_prefix) and self._tag_allowed(
            image if ":" in image else image + ":latest"
        )

    def _check_built_image(self, upstream: Upstream, ref: str, image: str) -> None:
        status, data = upstream.call("GET", f"/images/{quote(ref, safe='')}/json")
        labels = (
            ((data.get("Config") or {}).get("Labels") or {})
            if status == 200 and isinstance(data, dict)
            else {}
        )
        if labels.get(LABEL) != self.name:
            raise Denied(f"image {image} was not built by this guard")

    def _check_image(self, upstream: Upstream, image: str) -> None:
        """An image's labels carry over to its container (a Compose service
        label would make a job pass for a stack service). Checked here, and the
        container's own labels again at start, whatever image the daemon used:
        the image keeps its name, which Terraform reads back."""
        if not image:
            raise Denied("a container names its image")
        status, data = upstream.call("GET", f"/images/{quote(image, safe='')}/json")
        if status == 404:
            raise NotFound(f"No such image: {image}")
        if status != 200 or not isinstance(data, dict) or not data.get("Id"):
            raise Denied(f"image {image} could not be inspected")
        labels = (data.get("Config") or {}).get("Labels") or {}
        for key, value in labels.items():
            # This guard's own label: an image it built.
            if key == LABEL and value == self.name:
                continue
            if str(key).lower().startswith(LABEL_PREFIXES_DENIED):
                raise Denied(f"image {image} carries the label {key}")
        if self._built_here(image) and labels.get(LABEL) != self.name:
            raise Denied(f"image {image} was not built by this guard")

    def _check_name(self, name: str) -> None:
        """A container name or network alias is a DNS name on the network: none
        may answer for a service of the stack (Forgejo for CI jobs)."""
        if name.lower() in self.reserved_names:
            raise Denied(f"the name {name} is the stack's")

    def _check_endpoint(self, settings: Any, own_name: str = "") -> dict[str, Any]:
        known = {
            "IPAMConfig",
            "Aliases",
            "MacAddress",
            "NetworkID",
            "EndpointID",
            "Gateway",
            "IPAddress",
            "IPPrefixLen",
            "IPv6Gateway",
            "GlobalIPv6Address",
            "GlobalIPv6PrefixLen",
            "DNSNames",
            "GwPriority",
        }
        checked = _canonical(settings, known, "EndpointConfig")
        # A chosen address on the shared bridge could take a neighbour's.
        for name in ("MacAddress", "IPAddress", "GlobalIPv6Address"):
            if checked.get(name):
                raise Denied(f"a fixed {name} address is not allowed")
        ipam = _canonical(
            checked.get("IPAMConfig"),
            {"IPv4Address", "IPv6Address", "LinkLocalIPs"},
            "IPAMConfig",
        )
        if not _empty(ipam):
            raise Denied("a fixed IPAM address is not allowed")
        checked.pop("IPAMConfig", None)
        aliases = checked.get("Aliases") or []
        if not isinstance(aliases, list):
            raise Denied("EndpointConfig.Aliases is not a list")
        for alias in aliases:
            self._check_name(str(alias))
            if self.isolating and str(alias).lower() != own_name.lower():
                raise Denied(
                    f"a container's only alias is its container name "
                    f"({own_name or 'none given'}), not {alias}"
                )
        if self.isolating and not _empty(checked.get("DNSNames")):
            raise Denied("a container's DNS names are its container name only")
        checked.pop("DNSNames", None)
        return checked

    def _check_host_config(
        self,
        host: dict[str, Any],
        upstream: Upstream,
        scope: str | None,
        claims: list[str],
    ) -> None:
        cap_drop = host.get("CapDrop") or []
        if not isinstance(cap_drop, list):
            raise Denied("HostConfig.CapDrop is not a list")
        # No raw sockets: no ARP or forged packets on the shared bridge. Docker
        # reads NET_RAW, CAP_NET_RAW (Terraform's spelling) and ALL alike.
        dropped = {str(c).upper().removeprefix("CAP_") for c in cap_drop}
        host["CapDrop"] = [str(c) for c in cap_drop] + (
            [] if dropped & {"NET_RAW", "ALL"} else ["NET_RAW"]
        )
        network = host.pop("NetworkMode", None) or None
        if isinstance(network, str) and network.startswith("container:"):
            host["NetworkMode"] = self._shared_network(upstream, network, scope)
        elif network not in (None, "default", "bridge"):
            host["NetworkMode"] = self._network(upstream, str(network))
        mounts = host.get("Mounts") or []
        bind_list = host.get("Binds") or []
        security = host.get("SecurityOpt") or []
        for name, value in (
            ("Mounts", mounts),
            ("Binds", bind_list),
            ("SecurityOpt", security),
        ):
            if not isinstance(value, list):
                raise Denied(f"HostConfig.{name} is not a list")
        mounts = list(mounts)
        binds = []
        for bind in bind_list:
            source, _, rest = str(bind).partition(":")
            if not rest:
                raise Denied(f"bind {bind!r} has no target")
            if source in self.scratch_volumes:
                target = rest.split(":", 1)[0]
                mounts.append({"Type": "volume", "Target": target})
                continue
            if (
                source.startswith("/")
                or "\\" in source
                or not VOLUME_NAME.match(source)
            ):
                raise Denied(f"bind {bind!r}: a host path is not allowed")
            self._claim_volume(upstream, source, scope, claims)
            binds.append(bind)
        host["Binds"] = binds
        host["Mounts"] = [
            self._check_mount(mount, upstream, scope, claims) for mount in mounts
        ]
        log = _canonical(host.get("LogConfig"), {"Type", "Config"}, "LogConfig")
        if (log.get("Type") or "") not in LOG_DRIVERS:
            raise Denied(f"log driver {log.get('Type')!r} is not allowed")
        for option in host.get("SecurityOpt") or []:
            if option not in SECURITY_OPTS:
                raise Denied(f"security option {option!r} is not allowed")
        if (host.get("IpcMode") or "") not in ("", "private", "none", "shareable"):
            raise Denied(f"IPC mode {host.get('IpcMode')!r} is not allowed")
        if (host.get("CgroupnsMode") or "") not in ("", "private"):
            raise Denied(
                f"cgroup namespace {host.get('CgroupnsMode')!r} is not allowed"
            )
        # Empty, the daemon's default is the host's on cgroup v1 hosts.
        host["CgroupnsMode"] = "private"
        if (
            not isinstance(host.get("OomScoreAdj") or 0, int)
            or (host.get("OomScoreAdj") or 0) < 0
        ):
            raise Denied("a negative OOM score is not allowed")
        if (host.get("Runtime") or "") not in ("", "runc"):
            raise Denied(f"runtime {host.get('Runtime')!r} is not allowed")
        if (host.get("Isolation") or "") not in ("", "default"):
            raise Denied(f"isolation {host.get('Isolation')!r} is not allowed")
        # An empty list unmasks /proc and /sys: only the daemon's defaults.
        for name in ("MaskedPaths", "ReadonlyPaths"):
            if host.get(name) is not None:
                raise Denied(f"HostConfig.{name} is not allowed")
            host.pop(name, None)

    def _check_mount(
        self, mount: Any, upstream: Upstream, scope: str | None, claims: list[str]
    ) -> dict[str, Any]:
        known = {
            "Type",
            "Source",
            "Target",
            "ReadOnly",
            "Consistency",
            "VolumeOptions",
            "TmpfsOptions",
        }
        checked = _canonical(mount, known, "Mount")
        kind = checked.get("Type") or ""
        if kind == "tmpfs":
            return checked
        if kind != "volume":
            raise Denied(f"a {kind or 'bind'} mount is not allowed")
        options = _canonical(
            checked.get("VolumeOptions"),
            {"NoCopy", "Labels", "Subpath"},
            "VolumeOptions",
        )
        _check_labels(options.get("Labels"), "volume label")
        if options:
            checked["VolumeOptions"] = options
        source = checked.get("Source") or ""
        if source in self.scratch_volumes:
            checked["Source"] = ""
        elif source:
            self._claim_volume(upstream, str(source), scope, claims)
        return checked

    def _create_exec(self, request: Request, upstream: Upstream, id: str) -> Decision:
        if not self.exec_allowed:
            raise Denied("exec is not allowed")
        body = _canonical(_load_json(request.body or b""), EXEC_FIELDS, "exec")
        if body.get("Privileged"):
            raise Denied("a privileged exec is not allowed")
        decision = self._own_container(request, upstream, id)
        decision.body = json.dumps(body).encode()
        return decision

    def _exec_container(self, upstream: Upstream, exec_id: str) -> None:
        status, data = upstream.call("GET", f"/exec/{quote(exec_id, safe='')}/json")
        if status != 200 or not isinstance(data, dict):
            raise NotFound(f"No such exec instance: {exec_id}")
        try:
            self._container(upstream, str(data.get("ContainerID", "")))
        except NotFound as error:
            raise NotFound(f"No such exec instance: {exec_id}") from error

    def _own_exec(self, request: Request, upstream: Upstream, id: str) -> Decision:
        if not self.exec_allowed:
            raise Denied("exec is not allowed")
        self._exec_container(upstream, id)
        return self._forward(request)

    def _start_exec(self, request: Request, upstream: Upstream, id: str) -> Decision:
        decision = self._own_exec(request, upstream, id)
        body = _canonical(
            _load_json(request.body or b""),
            {"Detach", "Tty", "ConsoleSize"},
            "exec start",
        )
        decision.body = json.dumps(body).encode()
        # Attached, the daemon hands the connection to the process.
        decision.hijack = not body.get("Detach")
        return decision

    def _pull(self, request: Request, upstream: Upstream) -> Decision:
        names = {key for key, _ in request.query}
        if not request.query_values("fromImage") or names - {
            "fromImage",
            "tag",
            "platform",
        }:
            raise Denied("only pulling an image is allowed")
        return self._forward(request)

    def _tag_allowed(self, tag: str) -> bool:
        prefix = self.build_tag_prefix
        return bool(
            prefix
            and tag.startswith(prefix)
            and re.match(r"^[a-z0-9][a-z0-9._-]*(:[A-Za-z0-9_.-]+)?$", tag)
        )

    def _remove_image(
        self, request: Request, upstream: Upstream, image: str
    ) -> Decision:
        if not self._tag_allowed(image):
            raise Denied(f"removing image {image} is not allowed")
        return self._forward(request)

    def _build(self, request: Request, upstream: Upstream) -> Decision:
        if not self.build_tag_prefix:
            raise Denied("building images is not allowed")
        tags = request.query_values("t")
        if not tags or not all(self._tag_allowed(tag) for tag in tags):
            raise Denied(f"a build is tagged {self.build_tag_prefix}<name>")
        free = {
            "t",
            "dockerfile",
            "q",
            "nocache",
            "cachefrom",
            "pull",
            "rm",
            "forcerm",
            "memory",
            "memswap",
            "cpushares",
            "cpusetcpus",
            "cpuperiod",
            "cpuquota",
            "buildargs",
            "shmsize",
            "labels",
            "platform",
            "target",
            "version",
            "networkmode",
            "squash",
        }
        # Older Docker clients (act_runner's, v25) send these on every build,
        # empty: allowed empty only.
        empty_only = {
            "cgroupparent": ("",),
            "securityopt": ("",),
            "extrahosts": ("", "null"),
            "isolation": ("", "default"),
            "outputs": ("", "null"),
            "session": ("",),
            "remote": ("",),
        }
        free |= {"cpusetmems", "ulimits", "buildid"}
        for key, value in request.query:
            if key in empty_only:
                if value not in empty_only[key]:
                    raise Denied(f"build option {key} is not allowed")
            elif key not in free:
                raise Denied(f"build option {key} is not allowed")
        if any(
            v not in ("", "default", "bridge")
            for v in request.query_values("networkmode")
        ):
            raise Denied("a build runs on the default network")
        if any(v not in ("", "1") for v in request.query_values("version")):
            raise Denied("only the classic builder is allowed")
        # The image carries this guard's name: only it runs as an act-* image
        # here, whoever (another stack's runner) re-tags the name.
        labels: Any = None
        for raw in request.query_values("labels"):
            labels = _load_json(raw.encode())
        if labels is None:
            labels = {}
        _check_labels(labels, "build label")
        query = [(k, v) for k, v in request.query if k != "labels"]
        query.append(("labels", json.dumps({**labels, LABEL: self.name})))
        return Decision(path=request.version + request.path, query=query)

    def _connect(self, request: Request, upstream: Upstream, id: str) -> Decision:
        network = self._network(upstream, id)
        body = _canonical(
            _load_json(request.body or b""), {"Container", "EndpointConfig"}, "connect"
        )
        data = self._inspect_own(upstream, str(body.get("Container", "")))
        container = str(data["Id"])
        own_name = str(data.get("Name") or "").lstrip("/")
        payload: dict[str, Any] = {"Container": container}
        if body.get("EndpointConfig") is not None:
            payload["EndpointConfig"] = self._check_endpoint(
                body["EndpointConfig"], own_name
            )
        if self.isolating:
            # Its own network instead of the shared one: Terraform's provider
            # does not read networks_advanced back, so it sees no change.
            with self.lock:
                self._isolate(upstream, container, payload.get("EndpointConfig") or {})
            return Decision(path="", query=[], reply=(200, None))
        return self._forward(
            request,
            _with_id(request, network),
            body=json.dumps(payload).encode(),
        )

    def _disconnect(self, request: Request, upstream: Upstream, id: str) -> Decision:
        """Taking one of its containers off a network: any network."""
        body = _canonical(
            _load_json(request.body or b""), {"Container", "Force"}, "disconnect"
        )
        body["Container"] = self._container(upstream, str(body.get("Container", "")))
        path = request.path
        if self.isolating and self._network_name(upstream, id):
            # Off the guard's network: off the container's own, where it is.
            path = _with_id(request, self.own_network(str(body["Container"])))
        return self._forward(request, path, body=json.dumps(body).encode())

    def _network_name(self, upstream: Upstream, ref: str) -> str | None:
        """The guard's network ``ref`` names, or None."""
        try:
            return self._network(upstream, ref)
        except Denied:
            return None

    def _remove_container(
        self, request: Request, upstream: Upstream, id: str
    ) -> Decision:
        """Isolating, the guard removes the container itself, then its own
        network (hubs disconnected first: Docker keeps a network that has
        endpoints)."""
        full = self._container(upstream, id)
        if not self.isolating:
            return self._forward(request, _with_id(request, full))
        target = request.version + _with_id(request, full)
        if request.query:
            target += "?" + urlencode(request.query)
        status, data = upstream.call("DELETE", target)
        if status in (200, 204):
            with self.lock:
                self._drop_network(upstream, self.own_network(full))
        return Decision(path="", query=[], reply=(status, data))

    def _create_volume(self, request: Request, upstream: Upstream) -> Decision:
        body = _canonical(
            _load_json(request.body or b""),
            {"Name", "Driver", "DriverOpts", "Labels"},
            "volume",
        )
        if (body.get("Driver") or "") not in ("", "local"):
            raise Denied("only local volumes are allowed")
        if not _empty(body.get("DriverOpts")):
            raise Denied("volume driver options are not allowed")
        body.pop("DriverOpts", None)
        labels = body.get("Labels") or {}
        _check_labels(labels, "volume label")
        name = body.get("Name") or ""
        if name and self._volume_owned(upstream, str(name)) is False:
            raise Denied(f"volume {name} is not one of this guard's")
        body["Labels"] = {**labels, LABEL: self.name}
        made = self._make_volume(upstream, body)
        return Decision(path="", query=[], reply=(201, made))

    def _own_volume(self, request: Request, upstream: Upstream, id: str) -> Decision:
        if not self._volume_owned(upstream, id):
            raise NotFound(f"get {id}: no such volume")
        return self._forward(request)


def _foreign_names(data: dict[str, Any]) -> list[str]:
    """The names a container answers for on its networks besides its own name
    and its short id: its hostname (Docker 25+ resolves it), its domain name,
    its aliases and DNS names. A workspace made before the guard checked names
    took the old template's hostname, its workspace name."""
    full = str(data.get("Id") or "")
    own = {str(data.get("Name") or "").lstrip("/").lower(), full[:12].lower()}
    config = data.get("Config") or {}
    found: list[str] = []
    hostname = str(config.get("Hostname") or "")
    if hostname and hostname.lower() not in own:
        found.append(hostname)
    if config.get("Domainname"):
        found.append(f"{hostname}.{config['Domainname']}")
    networks = (data.get("NetworkSettings") or {}).get("Networks") or {}
    for endpoint in networks.values():
        for key in ("Aliases", "DNSNames"):
            for name in (endpoint or {}).get(key) or []:
                if str(name).lower() not in own and str(name) not in found:
                    found.append(str(name))
    return found


def _answers_for(ref: str, data: dict[str, Any], foreign: list[str]) -> str:
    name = str(data.get("Name") or "").lstrip("/") or ref
    return (
        f"container {name} answers for {', '.join(foreign)}, not only its "
        f"container name: rebuild the workspace"
    )


def _message(answer: Any) -> str:
    """The daemon's error message, if it gave one."""
    if isinstance(answer, dict):
        return str(answer.get("message") or "")
    return ""


# Host settings that must be left empty: host namespaces, devices, privileges,
# published ports, links, sysctls... Also every field this guard does not
# know, which _canonical refuses when it holds a value.
_HOST_FIELDS_EMPTY = {
    "Privileged",
    "CapAdd",
    "Capabilities",
    "PidMode",
    "UTSMode",
    "UsernsMode",
    "Cgroup",
    "CgroupParent",
    "Devices",
    "DeviceRequests",
    "DeviceCgroupRules",
    "PortBindings",
    "PublishAllPorts",
    "Links",
    "VolumesFrom",
    "VolumeDriver",
    "Sysctls",
    "StorageOpt",
    "Annotations",
    "OomKillDisable",
    "CpuRealtimePeriod",
    "CpuRealtimeRuntime",
    "KernelMemory",
    "KernelMemoryTCP",
    "BlkioWeightDevice",
    "BlkioDeviceReadBps",
    "BlkioDeviceWriteBps",
    "BlkioDeviceReadIOps",
    "BlkioDeviceWriteIOps",
    "CpuCount",
    "CpuPercent",
    "IOMaximumIOps",
    "IOMaximumBandwidth",
}


# -- HTTP ----------------------------------------------------------------------

VERSION = re.compile(r"^(/v[0-9]+\.[0-9]+)(/.*)$")
SAFE_PATH = re.compile(r"^[A-Za-z0-9._:/@+-]*$")
HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-connection",
    "transfer-encoding",
    "content-length",
    "upgrade",
    "te",
    "trailer",
    "expect",
    "host",
}


@dataclass
class Head:
    method: str
    target: str
    headers: list[tuple[str, str]]

    def header(self, name: str) -> list[str]:
        return [v for k, v in self.headers if k.lower() == name]


class SocketReader:
    """Reads a socket through a buffer this guard can see: what the client
    sent past the request is never read by accident."""

    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.buffer = bytearray()

    def _fill(self) -> bool:
        data = self.sock.recv(COPY_CHUNK)
        if not data:
            return False
        self.buffer += data
        return True

    def readline(self, limit: int) -> bytes:
        while True:
            end = self.buffer.find(b"\n", 0, limit)
            if end >= 0:
                return self._take(end + 1)
            if len(self.buffer) >= limit or not self._fill():
                return self._take(min(limit, len(self.buffer)))

    def read(self, size: int) -> bytes:
        """Up to ``size`` bytes; empty at the end of the stream."""
        if not self.buffer and not self._fill():
            return b""
        return self._take(min(size, len(self.buffer)))

    def read_exact(self, size: int) -> bytes:
        while len(self.buffer) < size:
            if not self._fill():
                raise BadRequest("body ended early")
        return self._take(size)

    def buffered(self) -> bytes:
        return self._take(len(self.buffer))

    def _take(self, size: int) -> bytes:
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        return data


def read_head(stream: SocketReader) -> Head | None:
    lines: list[bytes] = []
    size = 0
    while True:
        line = stream.readline(MAX_HEAD + 1)
        if not line:
            if lines:
                raise BadRequest("connection closed in the request head")
            return None
        size += len(line)
        if size > MAX_HEAD:
            raise BadRequest("request head too large")
        if not line.endswith(b"\r\n"):
            raise BadRequest("lines end with CRLF")
        if line == b"\r\n":
            if not lines:
                continue
            break
        lines.append(line[:-2])
    try:
        text = [line.decode("ascii") for line in lines]
    except UnicodeDecodeError as error:
        raise BadRequest("request head is not ASCII") from error
    parts = text[0].split(" ")
    if len(parts) != 3 or parts[2] not in ("HTTP/1.1", "HTTP/1.0"):
        raise BadRequest("bad request line")
    method, target, _ = parts
    if not re.match(r"^[A-Z]+$", method):
        raise BadRequest("bad method")
    headers = []
    for field_line in text[1:]:
        if field_line[:1] in (" ", "\t") or ":" not in field_line:
            raise BadRequest("bad header line")
        name, _, value = field_line.partition(":")
        if not re.match(r"^[A-Za-z0-9-]+$", name):
            raise BadRequest("bad header name")
        if any(ord(c) < 32 and c != "\t" for c in value):
            raise BadRequest("bad header value")
        headers.append((name, value.strip()))
    return Head(method, target, headers)


def parse_target(target: str) -> tuple[str, str, list[tuple[str, str]]]:
    """(version prefix, path, query) of a request target."""
    path, _, query = target.partition("?")
    if not path.startswith("/") or not SAFE_PATH.match(path):
        raise Denied(f"path {path!r} is not allowed")
    if "//" in path or any(seg in (".", "..") for seg in path.split("/")):
        raise Denied(f"path {path!r} is not allowed")
    version = ""
    found = VERSION.match(path)
    if found:
        version, path = found.group(1), found.group(2)
        number = tuple(int(n) for n in version[2:].split("."))
        if number < MIN_API_VERSION:
            # Older versions answer otherwise (GET /v1.27/networks lists
            # every network with its containers).
            raise Denied(
                f"API version {version[2:]} is below "
                f"{'.'.join(map(str, MIN_API_VERSION))}"
            )
    return version, path, parse_qsl(query, keep_blank_values=True)


class Body:
    """The request body as framed by Content-Length or chunked encoding."""

    def __init__(self, head: Head, stream: SocketReader):
        self.stream = stream
        lengths = head.header("content-length")
        encodings = head.header("transfer-encoding")
        if lengths and encodings:
            raise BadRequest("Content-Length and Transfer-Encoding together")
        if len(lengths) > 1 or len(encodings) > 1:
            raise BadRequest("repeated framing header")
        self.chunked = bool(encodings)
        if self.chunked and encodings[0].lower() != "chunked":
            raise BadRequest("unsupported Transfer-Encoding")
        self.length = 0
        if lengths:
            if not lengths[0].isdigit():
                raise BadRequest("bad Content-Length")
            self.length = int(lengths[0])

    def chunks(self):
        if not self.chunked:
            remaining = self.length
            while remaining:
                data = self.stream.read(min(COPY_CHUNK, remaining))
                if not data:
                    raise BadRequest("body ended early")
                remaining -= len(data)
                yield data
            return
        while True:
            line = self.stream.readline(1024)
            if not line.endswith(b"\r\n"):
                raise BadRequest("bad chunk size line")
            size_text = line[:-2].split(b";", 1)[0].strip()
            if not re.match(rb"^[0-9A-Fa-f]{1,16}$", size_text):
                raise BadRequest("bad chunk size")
            size = int(size_text, 16)
            if size == 0:
                while True:  # trailers, dropped
                    trailer = self.stream.readline(MAX_HEAD)
                    if not trailer:
                        raise BadRequest("body ended early")
                    if trailer == b"\r\n":
                        return
            remaining = size
            while remaining:
                data = self.stream.read(min(COPY_CHUNK, remaining))
                if not data:
                    raise BadRequest("body ended early")
                remaining -= len(data)
                yield data
            if self.stream.read_exact(2) != b"\r\n":
                raise BadRequest("bad chunk end")

    def read_all(self, limit: int) -> bytes:
        data = bytearray()
        for chunk in self.chunks():
            data += chunk
            if len(data) > limit:
                raise Denied("request body too large")
        return bytes(data)


def _send_error(sock: socket.socket, status: int, reason: str, message: str) -> None:
    payload = json.dumps({"message": f"docker-guard: {message}"}).encode()
    sock.sendall(
        f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()
        + payload
    )


def _pipe(source: socket.socket, sink: socket.socket, half_close: bool) -> None:
    try:
        while True:
            data = source.recv(COPY_CHUNK)
            if not data:
                break
            sink.sendall(data)
    except OSError:
        pass
    finally:
        try:
            sink.shutdown(socket.SHUT_WR if half_close else socket.SHUT_RDWR)
        except OSError:
            pass


def _close_when_readable(client: socket.socket, daemon: socket.socket) -> None:
    """A client that goes away cancels its request (a wait, a log stream)."""
    try:
        client.recv(1)
    except OSError:
        pass
    try:
        daemon.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _send_request(
    daemon: socket.socket, head: Head, decision: Decision, body: Body
) -> None:
    lines = [f"{head.method} {decision.target} HTTP/1.1", "Host: docker"]
    # A body the guard re-serialized is JSON, whatever the client said it was.
    dropped = HOP_HEADERS | ({"content-type"} if decision.body is not None else set())
    lines += [
        f"{name}: {value}"
        for name, value in head.headers
        if name.lower() not in dropped
    ]
    if decision.body is not None:
        lines.append("Content-Type: application/json")
    # One request per connection: the daemon closes after its answer, or
    # hands the connection to the process (attach, exec).
    lines += (
        ["Connection: Upgrade", "Upgrade: tcp"]
        if decision.hijack
        else ["Connection: close"]
    )
    if decision.body is not None:
        lines.append(f"Content-Length: {len(decision.body)}")
        daemon.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + decision.body)
    elif body.chunked:
        lines.append("Transfer-Encoding: chunked")
        daemon.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        for chunk in body.chunks():
            daemon.sendall(b"%x\r\n%s\r\n" % (len(chunk), chunk))
        daemon.sendall(b"0\r\n\r\n")
    else:
        if body.length:
            lines.append(f"Content-Length: {body.length}")
        daemon.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        for chunk in body.chunks():
            daemon.sendall(chunk)


def _phrase(status: int) -> str:
    try:
        return http.HTTPStatus(status).phrase
    except ValueError:
        return "Unknown"


def _send_reply(sock: socket.socket, status: int, payload: Any) -> None:
    if status == 204:
        # No content: no body, and no Content-Length.
        sock.sendall(
            f"HTTP/1.1 204 {_phrase(204)}\r\nConnection: close\r\n\r\n".encode()
        )
        return
    text = b"" if payload is None else json.dumps(payload).encode()
    sock.sendall(
        f"HTTP/1.1 {status} {_phrase(status)}\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(text)}\r\n"
        "Connection: close\r\n\r\n".encode()
        + text
    )


def _relay_upgrade(
    client: socket.socket, reader: SocketReader, daemon: socket.socket
) -> None:
    """An upgrade route (attach, exec start). The client's bytes past the
    request reach the daemon only once it has handed the connection to the
    process (101): on an error answer the daemon keeps the connection and
    would read them as a new, unchecked request."""
    answer = SocketReader(daemon)
    status_line = answer.readline(MAX_HEAD + 1)
    head = [status_line]
    while head[-1] not in (b"\r\n", b""):
        head.append(answer.readline(MAX_HEAD + 1))
        if sum(len(line) for line in head) > MAX_HEAD:
            raise BadRequest("daemon answer head too large")
    parts = status_line.split(b" ", 2)
    upgraded = len(parts) >= 2 and parts[1] == b"101"
    client.sendall(b"".join(head) + answer.buffered())
    if not upgraded:
        # Its answer, then nothing more: the daemon closes at our end of input.
        try:
            daemon.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        _pipe(daemon, client, False)
        return
    early = reader.buffered()
    if early:
        daemon.sendall(early)
    inbound = threading.Thread(target=_pipe, args=(client, daemon, True), daemon=True)
    inbound.start()
    _pipe(daemon, client, True)
    inbound.join(timeout=5)


def serve_connection(
    client: socket.socket, policy: Policy, upstream: Upstream, log=print
) -> None:
    """Check one request, forward it, relay the answer."""
    reader = SocketReader(client)
    try:
        client.settimeout(60)
        try:
            head = read_head(reader)
            if head is None:
                return
            body = Body(head, reader)
        except BadRequest as error:
            _send_error(client, 400, "Bad Request", str(error))
            return
        try:
            version, path, query = parse_target(head.target)
            request = Request(head.method, path, version, query)
            route, _ = policy.match(head.method, path)
            if any(v.lower() == "100-continue" for v in head.header("expect")):
                client.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
            if route.reads_body:
                request.body = body.read_all(MAX_JSON_BODY)
            decision = policy.decide(request, upstream)
        except Denied as error:
            log(
                f"denied {head.method} {head.target}: {error}",
                file=sys.stderr,
                flush=True,
            )
            _send_error(client, error.status, error.reason, str(error))
            return
        except BadRequest as error:
            _send_error(client, 400, "Bad Request", str(error))
            return
        if decision.reply is not None:
            _send_reply(client, *decision.reply)
            return
        client.settimeout(None)
        daemon = upstream.connect()
        try:
            _send_request(daemon, head, decision, body)
            if decision.hijack:
                _relay_upgrade(client, reader, daemon)
            else:
                threading.Thread(
                    target=_close_when_readable, args=(client, daemon), daemon=True
                ).start()
                _pipe(daemon, client, False)
        finally:
            daemon.close()
    except (OSError, BadRequest):
        pass
    finally:
        try:
            client.close()
        except OSError:
            pass


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def _reconcile_forever(policy: Policy, upstream: Upstream, interval: float) -> None:
    while True:
        try:
            policy.reconcile(upstream)
        except Exception as error:  # noqa: BLE001 - the loop goes on
            print(f"docker-guard: reconcile: {error}", file=sys.stderr, flush=True)
        time.sleep(interval)


def main() -> None:
    policy = Policy.from_env(dict(os.environ))
    upstream = Upstream(os.environ.get("DOCKER_GUARD_SOCKET", "/var/run/docker.sock"))
    port = int(os.environ.get("DOCKER_GUARD_PORT", "2375"))
    if policy.isolating:
        interval = float(os.environ.get("DOCKER_GUARD_RECONCILE_SECONDS", "10"))
        threading.Thread(
            target=_reconcile_forever, args=(policy, upstream, interval), daemon=True
        ).start()

    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            serve_connection(self.request, policy, upstream)

    with _Server(("0.0.0.0", port), Handler) as server:  # nosec B104 - internal network
        print(
            f"docker-guard {policy.name}: port {port}, networks {sorted(policy.networks)}"
            + (
                f", a network of its own for each container from "
                f"{policy.workspace_subnets}, hubs {sorted(policy.hubs)}"
                if policy.isolating
                else ""
            ),
            flush=True,
        )
        server.serve_forever()


if __name__ == "__main__":
    main()
