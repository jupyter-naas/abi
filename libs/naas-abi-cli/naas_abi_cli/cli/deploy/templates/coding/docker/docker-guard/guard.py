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
- Named volumes listed in DOCKER_GUARD_SCRATCH_VOLUMES (the CI runner's shared
  tool cache) become anonymous volumes of the one container, so no job leaves
  files for another repository's job.
- Builds (CI only) take no remote context, no host network and only tags under
  DOCKER_GUARD_BUILD_TAG_PREFIX, so no build replaces an image the stack runs.

Standard library only; it runs in a stock Python image. Configuration, from
the environment:

    DOCKER_GUARD_NAME              label value of what this guard creates
    DOCKER_GUARD_NETWORKS          comma-separated networks containers may join
    DOCKER_GUARD_EXEC              "1": exec into its own containers
    DOCKER_GUARD_BUILD_TAG_PREFIX  set: image builds, tags under this prefix
    DOCKER_GUARD_SCRATCH_VOLUMES   comma-separated named volumes made anonymous
    DOCKER_GUARD_RESERVED_NAMES    comma-separated names no container or alias takes
    DOCKER_GUARD_SOCKET            the Docker socket (/var/run/docker.sock)
    DOCKER_GUARD_PORT              listening port (2375)
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import socketserver
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode

LABEL = "org.naas.abi.docker-guard"
MAX_HEAD = 64 * 1024
MAX_JSON_BODY = 4 * 1024 * 1024
COPY_CHUNK = 64 * 1024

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
        connection = http.client.HTTPConnection("docker", timeout=60)
        connection.sock = self.connect()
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
    routes: list[Route] = field(default_factory=list)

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
        )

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
        route("POST", f"/containers/{ident}/attach", self._attach)
        for action in ("logs", "top", "stats", "changes"):
            route("GET", f"/containers/{ident}/{action}", self._own_container)
        for method in ("GET", "HEAD", "PUT"):
            route(method, f"/containers/{ident}/archive", self._own_container)
        route("DELETE", f"/containers/{ident}", self._own_container)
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
        route("GET", f"/networks/{ident}", self._pass)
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
        return route.handler(request, upstream, **found.groupdict())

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

    def _claim_volume(self, upstream: Upstream, name: str) -> None:
        """A named volume a container mounts: this guard's, or made now."""
        if not VOLUME_NAME.match(name):
            raise Denied(f"{name!r} is not a volume name")
        owned = self._volume_owned(upstream, name)
        if owned is False:
            raise Denied(f"volume {name} is not one of this guard's")
        if owned is None:
            status, _ = upstream.call(
                "POST", "/volumes/create", {"Name": name, "Labels": {LABEL: self.name}}
            )
            if status not in (200, 201):
                raise Denied(f"volume {name} could not be created")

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

    # -- Handlers ------------------------------------------------------------------

    def _pass(self, request: Request, upstream: Upstream, **_: str) -> Decision:
        return self._forward(request)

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
        data = self._inspect_own(upstream, id)
        networks = set(
            ((data.get("NetworkSettings") or {}).get("Networks") or {}).keys()
        )
        mode = str((data.get("HostConfig") or {}).get("NetworkMode") or "")
        if mode in ("host", "none") or mode.startswith("container:"):
            raise Denied(f"container {id} is on network {mode}")
        if not networks or not networks <= self.networks:
            raise Denied(
                f"container {id} is on {sorted(networks)}, not only {sorted(self.networks)}"
            )
        return self._forward(request, _with_id(request, str(data["Id"])), body=b"")

    def _attach(self, request: Request, upstream: Upstream, id: str) -> Decision:
        decision = self._own_container(request, upstream, id)
        decision.hijack = True
        return decision

    def _create_container(self, request: Request, upstream: Upstream) -> Decision:
        body = _load_json(request.body or b"")
        top = _canonical(
            body, CONFIG_FIELDS | {"HostConfig", "NetworkingConfig"}, "body"
        )
        host = _canonical(
            top.pop("HostConfig", None),
            HOST_FIELDS_FREE | HOST_FIELDS_CHECKED | _HOST_FIELDS_EMPTY,
            "HostConfig",
        )
        for name in sorted(_HOST_FIELDS_EMPTY):
            if name in host and not _empty(host[name]):
                raise Denied(f"HostConfig.{name} is not allowed")
            host.pop(name, None)
        self._check_host_config(host, upstream)
        networking = _canonical(
            top.pop("NetworkingConfig", None), {"EndpointsConfig"}, "NetworkingConfig"
        )
        endpoints = networking.get("EndpointsConfig") or {}
        if not isinstance(endpoints, dict):
            raise Denied("NetworkingConfig.EndpointsConfig is not an object")
        checked_endpoints = {}
        for network, settings in endpoints.items():
            name = self._network(upstream, network)
            checked_endpoints[name] = self._check_endpoint(settings)
        if host.get("NetworkMode") is None and checked_endpoints:
            host["NetworkMode"] = next(iter(checked_endpoints))
        # Without one, the daemon's default bridge: the container must leave it
        # for one of this guard's networks before it starts.
        for name in request.query_values("name"):
            self._check_name(name.lstrip("/"))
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
        return self._forward(request, body=json.dumps(top).encode())

    def _check_name(self, name: str) -> None:
        """A container name or network alias is a DNS name on the network: none
        may answer for a service of the stack (Forgejo for CI jobs)."""
        if name.lower() in self.reserved_names:
            raise Denied(f"the name {name} is the stack's")

    def _check_endpoint(self, settings: Any) -> dict[str, Any]:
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
        aliases = checked.get("Aliases") or []
        if not isinstance(aliases, list):
            raise Denied("EndpointConfig.Aliases is not a list")
        for alias in aliases:
            self._check_name(str(alias))
        return checked

    def _check_host_config(self, host: dict[str, Any], upstream: Upstream) -> None:
        network = host.pop("NetworkMode", None) or None
        if network not in (None, "default", "bridge"):
            host["NetworkMode"] = self._network(upstream, str(network))
        mounts = list(host.get("Mounts") or [])
        binds = []
        for bind in host.get("Binds") or []:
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
            self._claim_volume(upstream, source)
            binds.append(bind)
        host["Binds"] = binds
        host["Mounts"] = [self._check_mount(mount, upstream) for mount in mounts]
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

    def _check_mount(self, mount: Any, upstream: Upstream) -> dict[str, Any]:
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
        if options:
            checked["VolumeOptions"] = options
        source = checked.get("Source") or ""
        if source in self.scratch_volumes:
            checked["Source"] = ""
        elif source:
            self._claim_volume(upstream, source)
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
        for key, value in request.query:
            if key not in free:
                raise Denied(f"build option {key} is not allowed")
        if any(
            v not in ("", "default", "bridge")
            for v in request.query_values("networkmode")
        ):
            raise Denied("a build runs on the default network")
        if any(v not in ("", "1") for v in request.query_values("version")):
            raise Denied("only the classic builder is allowed")
        return self._forward(request)

    def _connect(self, request: Request, upstream: Upstream, id: str) -> Decision:
        network = self._network(upstream, id)
        body = _canonical(
            _load_json(request.body or b""), {"Container", "EndpointConfig"}, "connect"
        )
        container = self._container(upstream, str(body.get("Container", "")))
        payload: dict[str, Any] = {"Container": container}
        if body.get("EndpointConfig") is not None:
            payload["EndpointConfig"] = self._check_endpoint(body["EndpointConfig"])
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
        return self._forward(request, body=json.dumps(body).encode())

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
        if not isinstance(labels, dict):
            raise Denied("Labels is not an object")
        name = body.get("Name") or ""
        if name and self._volume_owned(upstream, str(name)) is False:
            raise Denied(f"volume {name} is not one of this guard's")
        body["Labels"] = {**labels, LABEL: self.name}
        return self._forward(request, body=json.dumps(body).encode())

    def _own_volume(self, request: Request, upstream: Upstream, id: str) -> Decision:
        if not self._volume_owned(upstream, id):
            raise NotFound(f"get {id}: no such volume")
        return self._forward(request)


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
    lines += [
        f"{name}: {value}"
        for name, value in head.headers
        if name.lower() not in HOP_HEADERS
    ]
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
        client.settimeout(None)
        daemon = upstream.connect()
        try:
            _send_request(daemon, head, decision, body)
            if decision.hijack:
                # Bytes the client sent past the request are the process's input.
                early = reader.buffered()
                if early:
                    daemon.sendall(early)
                inbound = threading.Thread(
                    target=_pipe, args=(client, daemon, True), daemon=True
                )
                inbound.start()
                _pipe(daemon, client, True)
                inbound.join(timeout=5)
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


def main() -> None:
    policy = Policy.from_env(dict(os.environ))
    upstream = Upstream(os.environ.get("DOCKER_GUARD_SOCKET", "/var/run/docker.sock"))
    port = int(os.environ.get("DOCKER_GUARD_PORT", "2375"))

    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            serve_connection(self.request, policy, upstream)

    with _Server(("0.0.0.0", port), Handler) as server:  # nosec B104 - internal network
        print(
            f"docker-guard {policy.name}: port {port}, networks {sorted(policy.networks)}",
            flush=True,
        )
        server.serve_forever()


if __name__ == "__main__":
    main()
