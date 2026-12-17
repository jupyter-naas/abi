"""
Local dev runtime: starts ABI services as native uv/pnpm processes, no Docker.

Multiple worktrees can run concurrently — each worktree gets a deterministic
per-service port offset derived from its absolute path. Storage is
worktree-local (lives under `./storage`), so there is no cross-worktree state
collision.

Managed services:
  - api         (FastAPI, uvicorn)
  - dagster     (Dagster dev UI; legacy, needs naas-abi-core[dagster])
  - nexus-web   (Next.js dev server)

Added by a mode or a flag:
  - nats        (NATS/JetStream; requires the `nats-server` binary on PATH)
  - jaeger      (Jaeger v2, OpenTelemetry traces; requires the `jaeger` binary)

`abi dev up` runs the engine in NATS mode when the project config has a
`nats:` block: it starts nats first and leaves dagster out (module jobs replace
it, and a second engine would compete for the serving lease). A project
without one runs in-process, with dagster and without the broker or the
modules. Dagster is legacy, to be removed in the next major: it starts only
when the project installs the naas-abi-core[dagster] extra. `--with-nats` and
`--without-nats` choose the mode whatever the config says. `--with-tracing` starts a
native Jaeger and has the engine export spans to it. Jaeger keeps the traces on
disk in `storage/jaeger` for 7 days, across restarts. The project config is
left untouched: a generated overlay (`.abi/dev/dev.overlay.yaml`, via
ABI_CONFIG_OVERLAY) adds the `nats:` and `telemetry:` blocks, or, with
`--without-nats`, turns off the project's own `nats:` block.

In NATS mode, the SDK modules listed under `dev.modules` in the project config
start once the api is ready, each supervised (restarted when it exits on its
own; see `dev_modules.py`). They are named like services: `--service <name>`,
`abi dev logs <name>`, `abi dev down --service <name>`.
"""

from __future__ import annotations

import collections
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import termios
import threading
import time
import tty
import urllib.error
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path

import click
from naas_abi_core.utils.LegacyExtras import LEGACY_NOTICE, install_hint
from rich.console import Console, Group
from rich.live import Live
from rich.table import Table
from rich.text import Text

from naas_abi_cli.cli.admin_credentials import (
    ADMIN_ADDRESS_ENV,
    ADMIN_EMAIL,
    configured_superadmins,
    ensure_admin_email,
    ensure_idp_client_secret,
    ensure_nats_callout_seed,
    ensure_nats_passwords,
    nats_callout_issuer,
    nats_login,
)
from naas_abi_cli.cli.dev_modules import (
    IDP_ISSUER_ENV,
    IDP_SIGNUP_ENV,
    builtin_identity,
    configured_identity,
    configured_nats,
    has_identity_providers,
    idp_environment,
    idp_signup_allowed,
    is_builtin_idp,
    load_dev_modules,
    module_command,
    module_environment,
    read_overlay,
    wants_builtin_idp,
    with_builtin_idp,
)
from naas_abi_cli.cli.private_dir import private_directory

DEV_DIR_NAME = ".abi/dev"
INSTANCE_FILENAME = "instance.json"

# Two names for the same loopback interface, used deliberately:
#
#   BIND_HOST    what servers bind to and what we probe over — both of which
#                happen *inside* whatever machine ran `abi dev up`.
#   BROWSER_HOST what we print, open, and hand to the browser as origins. The
#                browser may not be on that machine.
#
# That gap is the whole point. On WSL the services run in the Linux VM while
# the browser is a Windows app, so `127.0.0.1` in the address bar is Windows'
# own loopback and hits nothing. WSL's port forwarding publishes the VM's
# ports under the *name* `localhost` on the Windows side, so `localhost` is
# the only spelling that reaches the dev stack from a Windows browser.
#
# Overridable because WSL networking differs by version and `.wslconfig`
# (NAT + localhostForwarding vs. networkingMode=mirrored). If forwarding is
# not cooperating, bind wider and point the browser at the VM directly:
#
#   ABI_DEV_BIND_HOST=0.0.0.0 ABI_DEV_BROWSER_HOST=$(hostname -I | cut -d' ' -f1) abi dev up
#
# The default stays loopback-only so a plain `abi dev up` never exposes an
# unauthenticated dev stack to the local network.
BIND_HOST = os.environ.get("ABI_DEV_BIND_HOST") or "127.0.0.1"
BROWSER_HOST = os.environ.get("ABI_DEV_BROWSER_HOST") or "localhost"

# Where *we* dial to check on a service, and where services dial each other.
# A wildcard bind is an accept-any address, not a connect target, so fall back
# to loopback when BIND_HOST is widened.
PROBE_HOST = (
    "127.0.0.1" if BIND_HOST in ("0.0.0.0", "::", "*") else BIND_HOST  # nosec B104
)

PORT_OFFSET_RANGE = 900  # ~3-digit per-worktree offset
PORT_RELEASE_WAIT_SECONDS = 5.0

# Per-service port bases — chosen so that base + offset ranges never overlap.
SERVICE_PORT_BASES = {
    "oxigraph": 7878,  # 7878..8777
    "api": 9879,  # 9879..10778
    "dagster": 11000,  # 11000..11899
    "nexus-web": 12000,  # 12000..12899
    "nats": 13000,  # 13000..13899 (client port; see NATS_MONITOR_PORT_OFFSET)
    "jaeger": 15000,  # 15000..15899 (query API + UI; see _jaeger_ports)
}

# nats-server needs two ports: the client port (allocated like every other
# service, above) and an HTTP monitoring port used for the /healthz readiness
# probe. Rather than give it a second full ServiceSpec, derive the monitor
# port from the client one — +1000 stays clear of every other service's
# 900-wide window even with the maximum per-worktree offset.
NATS_MONITOR_PORT_OFFSET = 1000


def _nats_monitor_port(client_port: int) -> int:
    return client_port + NATS_MONITOR_PORT_OFFSET


NEXUS_ROOT = Path("libs/naas-abi/naas_abi/apps/nexus")
NEXUS_WEB_DIR = NEXUS_ROOT / "apps" / "web"
ALT_NEXUS_ROOT = Path(".abi") / NEXUS_ROOT
ALT_NEXUS_WEB_DIR = ALT_NEXUS_ROOT / "apps" / "web"

# Order matters: oxigraph must come up before api/dagster, since they connect
# to it on boot. nexus-web is independent of oxigraph but ordered last so
# the API URL is available when Next.js starts polling it.
ALL_SERVICES = ("oxigraph", "api", "dagster", "nexus-web")

# Selectable via `--service`, and added by their mode: nats in NATS mode (a
# project with a `nats:` block, or `--with-nats`), jaeger with `--with-tracing`.
OPTIONAL_SERVICES = ("nats", "jaeger")

# nats-server refuses any single message above `max_payload` (1 MB by default),
# which is the hard ceiling for one RPC request or reply. 8 MB is the largest
# value NATS recommends. Anything bigger must stream or return a storage
# reference -- do not raise this further. Config-file key only (no CLI flag),
# so every launcher (this one, docker-compose) carries a nats.conf.
NATS_MAX_PAYLOAD = "8MB"

# The full universe of names `--service`/`abi dev status`/`abi dev logs`
# accept. `_validate_services` still defaults to just `ALL_SERVICES` when
# nothing is explicitly selected.
KNOWN_SERVICES = ALL_SERVICES + OPTIONAL_SERVICES

# Start order. nats comes before the api and dagster: in NATS mode their engine
# connects to it while booting. Stopping goes the other way round.
START_ORDER = ("oxigraph", "nats", "jaeger", "api", "dagster", "nexus-web")

# The overlay `abi dev up` hands the engine through this variable.
CONFIG_OVERLAY_ENV = "ABI_CONFIG_OVERLAY"
DEV_OVERLAY_FILENAME = "dev.overlay.yaml"

# A dev module's supervisor gives it 15 s to drain on SIGTERM (unregister from
# discovery) before forcing it; `abi dev down` waits a little longer than that.
MODULE_STOP_SECONDS = 20.0
# How long `abi dev up` waits for the api before starting dev modules.
MODULE_API_WAIT_SECONDS = 180.0

# Jaeger listens on three ports: the query API/UI (allocated like every other
# service) plus OTLP/HTTP and query gRPC derived from it, clear of every other
# service's 900-wide window.
JAEGER_OTLP_PORT_OFFSET = 1000
JAEGER_GRPC_PORT_OFFSET = 2000

# `abi dev up` exists to watch the stack come up, and the slowest part of api
# boot — `Engine.load()`, behind the lazy app factory — narrates itself only at
# DEBUG. At the library default (WARNING) that whole phase is silent, so a boot
# that is merely slow is indistinguishable from one that is wedged. Default the
# api and dagster processes to DEBUG here and let `--log-level` dial it back.
LOG_LEVELS = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")
DEFAULT_LOG_LEVEL = "DEBUG"


def _resolve_log_level(log_level: str | None) -> str:
    """Pick the LOG_LEVEL handed to the api/dagster processes.

    Explicit `--log-level` wins; otherwise a LOG_LEVEL already exported in the
    parent environment is honoured (so the flag adds a knob without taking the
    existing one away), and DEBUG is the fallback.
    """
    if log_level:
        return log_level.upper()
    inherited = os.environ.get("LOG_LEVEL", "").strip()
    return inherited.upper() if inherited else DEFAULT_LOG_LEVEL


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    port: int
    log_relpath: str
    pid_relpath: str


# =============================================================================
# Project paths / instance allocation
# =============================================================================


def _project_root() -> Path:
    # The `abi` entrypoint chdir's to the project root before dispatching.
    return Path.cwd().resolve()


def _dev_dir() -> Path:
    return _project_root() / DEV_DIR_NAME


def _instance_path() -> Path:
    return _dev_dir() / INSTANCE_FILENAME


def _compute_offset(project_root: Path) -> int:
    digest = hashlib.sha256(str(project_root).encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % PORT_OFFSET_RANGE


def _load_or_create_instance() -> dict:
    path = _instance_path()
    if path.exists():
        data = json.loads(path.read_text())
        # Backwards-compat: fill in any newly-added services.
        ports = data.setdefault("ports", {})
        offset = data["offset"]
        for service, base in SERVICE_PORT_BASES.items():
            ports.setdefault(service, base + offset)
        return data

    root = _project_root()
    offset = _compute_offset(root)
    data = {
        "project_root": str(root),
        "offset": offset,
        "ports": {
            service: base + offset for service, base in SERVICE_PORT_BASES.items()
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")
    return data


def _service_spec(name: str, port: int) -> ServiceSpec:
    return ServiceSpec(
        name=name,
        port=port,
        log_relpath=f"logs/{name}.log",
        pid_relpath=f"{name}.pid",
    )


def _log_path(spec: ServiceSpec) -> Path:
    return _dev_dir() / spec.log_relpath


def _pid_path(spec: ServiceSpec) -> Path:
    return _dev_dir() / spec.pid_relpath


def _service_url(port: int) -> str:
    """URL for a locally-bound service, as a human or browser should see it."""
    return f"http://{BROWSER_HOST}:{port}"


# =============================================================================
# Process helpers
# =============================================================================


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        # Bind like the servers do: connections a stopped server closed linger in
        # TIME_WAIT on its port and would otherwise read as "busy" (and move the
        # service to another port). A listening socket still conflicts.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(0.3)
        try:
            sock.bind((BIND_HOST, port))
        except OSError as exc:
            return exc.errno in (errno.EADDRINUSE, errno.EACCES)
    return False


def _find_free_port(service: str, preferred: int) -> int:
    """Return `preferred` if it's free, else walk the service's port range.

    Each service has a 900-port window starting at its `SERVICE_PORT_BASES`
    entry. We start at `preferred` (the deterministic per-worktree
    allocation), then scan forward inside the window. If the whole window
    is busy we wrap to the start. Returns the first free port found, or
    raises if nothing is available.
    """
    # A service stopped a moment ago may still be releasing it: moving away
    # would break the api <-> nexus-web wiring both read at launch.
    deadline = time.monotonic() + PORT_RELEASE_WAIT_SECONDS
    while _port_in_use(preferred):
        if time.monotonic() >= deadline:
            break
        time.sleep(0.2)
    else:
        return preferred
    base = SERVICE_PORT_BASES[service]
    end = base + PORT_OFFSET_RANGE
    # Start one above `preferred` and wrap.
    start = preferred + 1 if base <= preferred < end else base
    for offset in range(PORT_OFFSET_RANGE):
        candidate = base + ((start - base + offset) % PORT_OFFSET_RANGE)
        if candidate == preferred:
            continue
        if not _port_in_use(candidate):
            return candidate
    raise click.ClickException(
        f"No free port in {service}'s range ({base}..{base + PORT_OFFSET_RANGE - 1})."
    )


def _read_pid(spec: ServiceSpec) -> int | None:
    path = _pid_path(spec)
    if not path.exists():
        return None
    try:
        return int(path.read_text().strip())
    except (ValueError, OSError):
        return None


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError as exc:
        return exc.errno == errno.EPERM
    return True


def _ensure_storage_layout() -> None:
    # storage/ holds the dev stack's data and sign-in mails, .abi/dev/ its keys
    # and logs: their owner's only.
    private_directory(_project_root() / "storage")
    private_directory(_dev_dir())
    private_directory(_dev_dir() / "logs")


def _spawn(spec: ServiceSpec, cmd: list[str], cwd: Path, env: dict[str, str]) -> int:
    log_file = _log_path(spec)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    # Truncate per session so each `dev up` shows a fresh log. Owner-only: a
    # service may log what it was handed.
    log_fh = os.fdopen(
        os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
        "wb",
        buffering=0,
    )
    os.chmod(log_file, 0o600)
    process = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    return process.pid


def _http_ready(port: int, path: str = "/", timeout: float = 1.0) -> bool:
    # Probe the literal, not BROWSER_HOST: this runs on the machine hosting the
    # services, where loopback is always the shortest correct answer — and
    # `localhost` can resolve to ::1 first and report an IPv4 service as down.
    url = f"http://{PROBE_HOST}:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # nosec B310 - localhost probe
            return getattr(response, "status", 200) < 500
    except urllib.error.HTTPError as exc:
        return exc.code < 500
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return False


def _wait_until_ready(port: int, max_wait: float = 90.0, path: str = "/") -> bool:
    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        if _http_ready(port, path=path):
            return True
        time.sleep(1.0)
    return False


# =============================================================================
# Per-service launchers
# =============================================================================


def _oxigraph_url(ports: dict[str, int]) -> str:
    # Server-to-server (api/dagster -> oxigraph), same host, never a browser.
    return f"http://{PROBE_HOST}:{ports['oxigraph']}"


OXIGRAPH_TOKEN_ENV = "OXIGRAPH_TOKEN"
# The stack services that read the token when they start.
OXIGRAPH_CLIENTS = ("api", "dagster")


def _oxigraph_token_path() -> Path:
    return _dev_dir() / "oxigraph.token"


def _new_oxigraph_token() -> str:
    """A fresh token for the SPARQL server about to start, kept owner-only in
    the dev directory, where the services started after it read it."""
    token = secrets.token_urlsafe(32)
    path = _oxigraph_token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    path.write_text(token, encoding="utf-8")
    return token


def _oxigraph_token() -> str:
    """The running SPARQL server's token ("" before it ever started)."""
    try:
        return _oxigraph_token_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _oxigraph_launch_token() -> str:
    """The token of the SPARQL server about to start: the current one while a
    service that read it at its start (api, dagster) still runs, so restarting
    the server alone keeps them working; a fresh one otherwise."""
    current = _oxigraph_token()
    if current:
        for name in OXIGRAPH_CLIENTS:
            pid = _read_pid(_service_spec(name, 0))
            if pid is not None and _pid_alive(pid):
                return current
    return _new_oxigraph_token()


def _point_at_oxigraph(env: dict[str, str], ports: dict[str, int]) -> None:
    """Point a service's triple-store adapter at this stack's SPARQL server."""
    env["OXIGRAPH_URL"] = _oxigraph_url(ports)
    token = _oxigraph_token()
    if token:
        env[OXIGRAPH_TOKEN_ENV] = token


def _launch_oxigraph(spec: ServiceSpec) -> int:
    store_path = _project_root() / "storage" / "triplestore" / "oxigraph"
    store_path.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    # Per run: only the services this stack starts present it.
    env[OXIGRAPH_TOKEN_ENV] = _oxigraph_launch_token()
    cmd = [
        "uv",
        "run",
        "python",
        "-m",
        "naas_abi_core.services.triple_store.oxigraph_server",
        "--location",
        str(store_path),
        "--bind",
        f"{BIND_HOST}:{spec.port}",
    ]
    return _spawn(spec, cmd, _project_root(), env)


def _nats_url(ports: dict[str, int]) -> str:
    # Server-to-server (api/dagster -> nats), same host, never a browser.
    return f"nats://{PROBE_HOST}:{ports['nats']}"


def _project_config() -> Path | None:
    """The config the dev engine loads (EngineConfiguration.configuration_file)."""
    from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
        EngineConfiguration,
    )

    try:
        return Path(EngineConfiguration.configuration_file())
    except FileNotFoundError:
        return None


def _project_nats() -> dict | None:
    """The project config's own `nats:` block (secrets left empty); None
    without one, or when the config cannot be read here (the engine reports
    that itself when it loads)."""
    import jinja2
    import yaml

    config = _project_config()
    if config is None:
        return None
    try:
        return configured_nats(config)
    except (OSError, ValueError, jinja2.TemplateError, yaml.YAMLError):
        return None


def _discovery_project() -> str:
    """Discovery project for the dev engine: the one the project config names
    (its remote modules default to it), else the project folder name, sanitized."""
    discovery = (_project_nats() or {}).get("discovery")
    configured = discovery.get("project") if isinstance(discovery, dict) else None
    if isinstance(configured, str) and configured:
        return configured
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", _project_root().name).strip("-")
    return (name or "dev")[:64]


def _project_declares_nats() -> bool:
    return _project_nats() is not None


def _project_identity() -> dict | None:
    """The project config's own `identity:` block (secrets left empty, not
    validated); None without one, or when the config cannot be read here."""
    import jinja2
    import yaml

    config = _project_config()
    if config is None:
        return None
    try:
        return configured_identity(config)
    except (OSError, ValueError, jinja2.TemplateError, yaml.YAMLError):
        return None


def _api_origin(ports: dict[str, int]) -> str:
    """Where the browser reaches the API, and so where the built-in IdP's
    issuer URL (`<origin>/idp`) and its redirect back to Nexus live."""
    return f"http://{BROWSER_HOST}:{ports['api']}"


DAGSTER_MISSING = (
    "dagster: not installed in this project, so it is left out. "
    f"{LEGACY_NOTICE} Start on NATS with `--with-nats` (module jobs and "
    "dataset maintenance run in the engine), or keep Dagster. "
    f"{install_hint('dagster')}"
)


def _project_lacks_dagster() -> bool:
    """Whether the project's environment exists without the `dagster` command.

    naas-abi-core installs Dagster only with its legacy `dagster` extra. A
    project with no environment yet is not judged: `uv run` creates it.
    """
    venv = Path(os.environ.get("UV_PROJECT_ENVIRONMENT") or ".venv")
    if not venv.is_absolute():
        venv = _project_root() / venv
    if not venv.is_dir():
        return False
    return not any(
        (venv / folder / name).exists()
        for folder, name in (("bin", "dagster"), ("Scripts", "dagster.exe"))
    )


def _jaeger_ports(query_port: int) -> dict[str, int]:
    return {
        "query": query_port,
        "otlp": query_port + JAEGER_OTLP_PORT_OFFSET,
        "grpc": query_port + JAEGER_GRPC_PORT_OFFSET,
    }


def _write_dev_overlay(
    ports: dict[str, int],
    *,
    nats_passwords: dict[str, str] | None = None,
    callout_seed: str | None = None,
    tracing: bool = False,
    nats_off: bool = False,
    identity: dict | None = None,
) -> Path:
    """The blocks the engine merges over the project config (ABI_CONFIG_OVERLAY).

    `nats:` (and the JetStream bus) when `nats_passwords` are given: the engine
    logs in as the broker user `engine` and answers the auth callout as `auth`,
    signing admitted modules with `callout_seed`; module manifests are approved
    as they come (`services.iam.modules.auto_approve`, dev only). `nats: null`
    with `nats_off`, which turns a project's own block off (`--without-nats`);
    `telemetry:` when `tracing`. JSON is valid YAML, so no YAML writer is
    needed. Holds passwords and the seed: owner-only. ``identity``: the built-in
    IdP as the engine's identity provider, for a project that names none.
    """
    overlay: dict = {}
    if identity is not None:
        overlay["identity"] = identity
    if nats_off:
        overlay["nats"] = None
    if nats_passwords is not None:
        if not callout_seed:
            raise ValueError("The dev broker's auth callout needs its seed")
        nats_url = nats_login(
            _nats_url(ports), "engine", nats_passwords["NATS_ENGINE_PASSWORD"]
        )
        overlay["nats"] = {
            "nats_url": nats_url,
            "auth_callout": {
                "nats_url": nats_login(
                    _nats_url(ports), "auth", nats_passwords["NATS_AUTH_PASSWORD"]
                ),
                "system_url": nats_login(
                    _nats_url(ports), "sys", nats_passwords["NATS_SYSTEM_PASSWORD"]
                ),
                "issuer_seed": callout_seed,
            },
            "discovery": {"project": _discovery_project()},
            "monitoring_url": f"http://{PROBE_HOST}:{_nats_monitor_port(ports['nats'])}",
        }
        overlay["services"] = {
            # NATS mode runs the bus on JetStream (replaces the project's bus adapter).
            "bus": {
                "bus_adapter": {
                    "adapter": "nats_jetstream",
                    "config": {"nats_url": nats_url},
                }
            },
            # dev.modules start without review (never in a deployed config).
            "iam": {"modules": {"auto_approve": True}},
        }
    if tracing:
        jaeger = _jaeger_ports(ports["jaeger"])
        overlay["telemetry"] = {
            "enabled": True,
            "otlp_endpoint": f"http://{PROBE_HOST}:{jaeger['otlp']}",
            "service_name": f"{_discovery_project()}-engine",
            "ui_url": f"http://{BROWSER_HOST}:{jaeger['query']}",
            "query_url": f"http://{PROBE_HOST}:{jaeger['query']}",
        }
    path = _dev_dir() / DEV_OVERLAY_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    path.write_text(
        "# Generated by `abi dev up`; rewritten on every start.\n"
        + json.dumps(overlay, indent=2)
        + "\n",
        encoding="utf-8",
    )
    return path


# How long the dev Jaeger keeps a span before Badger deletes it (7 days).
JAEGER_TRACE_TTL = "168h"
JAEGER_STORE = "badger_store"


def _jaeger_dir() -> Path:
    """`storage/jaeger`: the generated config, and the stored traces in `data/`."""
    return _project_root() / "storage" / "jaeger"


def _jaeger_config(ports: dict[str, int], data_dir: Path) -> str:
    """Jaeger v2 (an OpenTelemetry Collector build): OTLP/HTTP in, query API + UI,
    traces on disk in a Badger store under ``data_dir`` (`keys/` and `values/`).
    Traces stay when Jaeger stops; Badger deletes them after 7 days."""
    # A JSON string is a YAML double-quoted scalar. ensure_ascii=False: go-yaml
    # (Jaeger's loader) refuses the surrogate pair escapes of a character
    # outside the BMP; json still escapes quotes, backslashes and controls.
    keys = json.dumps(str(data_dir / "keys"), ensure_ascii=False)
    values = json.dumps(str(data_dir / "values"), ensure_ascii=False)
    return f"""service:
  extensions: [jaeger_storage, jaeger_query]
  pipelines:
    traces:
      receivers: [otlp]
      processors: [batch]
      exporters: [jaeger_storage_exporter]
  telemetry:
    metrics:
      level: none
extensions:
  jaeger_query:
    storage:
      traces: {JAEGER_STORE}
    http:
      endpoint: {BIND_HOST}:{ports["query"]}
    grpc:
      endpoint: {BIND_HOST}:{ports["grpc"]}
  jaeger_storage:
    backends:
      {JAEGER_STORE}:
        badger:
          directories:
            keys: {keys}
            values: {values}
          ephemeral: false
          ttl:
            spans: {JAEGER_TRACE_TTL}
receivers:
  otlp:
    protocols:
      http:
        endpoint: {BIND_HOST}:{ports["otlp"]}
processors:
  batch:
    timeout: 200ms
exporters:
  jaeger_storage_exporter:
    trace_storage: {JAEGER_STORE}
"""


def _launch_jaeger(spec: ServiceSpec) -> int:
    """Launch a native Jaeger v2 from a generated config (per-worktree ports).

    The config is `storage/jaeger/config.yaml`, the traces `storage/jaeger/data/`
    (owner-only, like the rest of `storage/`; `abi dev nuke` deletes them)."""
    binary = shutil.which("jaeger")
    if binary is None:
        raise click.ClickException(
            "`jaeger` (v2) is not on PATH. Download the release for your platform "
            "from https://github.com/jaegertracing/jaeger/releases, put the `jaeger` "
            "binary on PATH and retry, or drop `--with-tracing`."
        )
    jaeger_dir = _jaeger_dir()
    data_dir = jaeger_dir / "data"
    for folder in (jaeger_dir, data_dir, data_dir / "keys", data_dir / "values"):
        private_directory(folder)
    config_path = jaeger_dir / "config.yaml"
    config_path.write_text(
        _jaeger_config(_jaeger_ports(spec.port), data_dir), encoding="utf-8"
    )
    env = os.environ.copy()
    # Jaeger would otherwise try to export its own spans to a default collector.
    env["OTEL_TRACES_EXPORTER"] = "none"
    return _spawn(spec, [binary, "--config", str(config_path)], _project_root(), env)


def _nats_server_config(passwords: dict[str, str], issuer: str) -> str:
    """Body of the nats.conf handed to nats-server with -c. Ports, bind
    address and JetStream stay on the command line (flags override the file),
    so this only carries what has no flag: max_payload, and the broker's
    authorization, as in the Docker stack:

    * `engine` (the engine's processes) may use everything but `$SYS`;
    * `auth` answers the auth callout and nothing else;
    * `sys`, in the system account, is the engine's connection warden: it ends
      the module connections an IAM change affects;
    * every other connection is asked of the engine (`auth_callout`, trusted
      account key `issuer`): a module logs in as `sa` with its service key and
      gets the subjects its approved policy allows.
    """
    engine = json.dumps(passwords["NATS_ENGINE_PASSWORD"])
    auth = json.dumps(passwords["NATS_AUTH_PASSWORD"])
    system = json.dumps(passwords["NATS_SYSTEM_PASSWORD"])
    return (
        f"max_payload: {NATS_MAX_PAYLOAD}\n\n"
        "authorization {\n"
        "  users = [\n"
        f"    {{ user: engine, password: {engine}, permissions: "
        '{ publish: { deny: ["$SYS.>"] }, subscribe: { deny: ["$SYS.>"] } } }\n'
        f"    {{ user: auth, password: {auth}, permissions: "
        '{ subscribe: "$SYS.REQ.USER.AUTH", allow_responses: true } }\n'
        "  ]\n"
        f"  auth_callout {{ issuer: {issuer}, auth_users: [engine, auth, sys] }}\n"
        "}\n"
        f"accounts {{ SYS: {{ users = [ {{ user: sys, password: {system} }} ] }} }}\n"
        "system_account: SYS\n"
    )


NATS_SERVER_MISSING = (
    "`nats-server` is not on PATH, and `abi dev up` runs the engine on NATS. "
    "Install it (`brew install nats-server` on macOS, `go install "
    "github.com/nats-io/nats-server/v2@latest`, or a binary from "
    "https://github.com/nats-io/nats-server/releases) and retry, or run the "
    "engine in-process with `abi dev up --without-nats`."
)


# Message schedules (module job triggers) need JetStream from nats-server 2.14;
# the Docker stacks pin the same release line (nats:2.14.7-alpine).
NATS_SERVER_MIN_VERSION = (2, 14)


def _nats_server_version(binary: str) -> tuple[int, int, int] | None:
    """`nats-server --version` ("nats-server: v2.14.7"), or None when it
    cannot be read."""
    try:
        result = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r"v?(\d+)\.(\d+)\.(\d+)", result.stdout + result.stderr)
    if found is None:
        return None
    major, minor, patch = (int(part) for part in found.groups())
    return major, minor, patch


def _nats_server_binary() -> str:
    """The `nats-server` binary; fails with an install hint rather than
    falling back to in-process mode, or when it is older than 2.14."""
    binary = shutil.which("nats-server")
    if binary is None:
        raise click.ClickException(NATS_SERVER_MISSING)
    version = _nats_server_version(binary)
    wanted = ".".join(map(str, NATS_SERVER_MIN_VERSION))
    if version is None:
        raise click.ClickException(
            f"Could not read the version of {binary} (`nats-server --version`). "
            f"`abi dev up` needs nats-server {wanted} or later."
        )
    if version[:2] < NATS_SERVER_MIN_VERSION:
        found = ".".join(map(str, version))
        raise click.ClickException(
            f"{binary} is nats-server {found}; `abi dev up` needs {wanted} or "
            "later (module job schedules use JetStream message schedules). "
            "Upgrade it, or run the engine in-process with "
            "`abi dev up --without-nats`."
        )
    return binary


def _launch_nats(spec: ServiceSpec) -> int:
    """Launch a native `nats-server` process with JetStream enabled.

    Unlike oxigraph (an embedded Python module via pyoxigraph), NATS has no
    pure-Python server -- this shells out to the real `nats-server` binary,
    the same one the docker-compose service and CI run. Not bundled or
    auto-installed; matches how nexus-web already requires `pnpm`/`npx` on
    PATH rather than vendoring Node.
    """
    binary = _nats_server_binary()
    store_path = _project_root() / "storage" / "nats"
    store_path.mkdir(parents=True, exist_ok=True)
    # Rewritten on every launch so a stale copy can never pin an old limit.
    # Holds the broker's passwords: owner-only.
    config_path = store_path / "nats.conf"
    config_path.touch(mode=0o600, exist_ok=True)
    config_path.chmod(0o600)
    env_path = _project_root() / ".env"
    passwords = ensure_nats_passwords(env_path)
    issuer = nats_callout_issuer(ensure_nats_callout_seed(env_path))
    config_path.write_text(_nats_server_config(passwords, issuer), encoding="utf-8")
    env = os.environ.copy()
    cmd = [
        binary,
        "-c",
        str(config_path),
        "-js",
        "-sd",
        str(store_path),
        "-a",
        BIND_HOST,
        "-p",
        str(spec.port),
        "-m",
        str(_nats_monitor_port(spec.port)),
    ]
    return _spawn(spec, cmd, _project_root(), env)


def _launch_api(
    spec: ServiceSpec,
    ports: dict[str, int],
    log_level: str | None = None,
    config_overlay: Path | None = None,
) -> int:
    env = os.environ.copy()
    if config_overlay is not None:
        env[CONFIG_OVERLAY_ENV] = str(config_overlay)
    # Engine boot phases (services → modules → ontologies) are DEBUG-level;
    # without this the long silence after "naas_abi_core imported" is opaque.
    env["LOG_LEVEL"] = _resolve_log_level(log_level)
    # Local development: the API restarts on edits, whatever the config's
    # api.reload (off by default, for deployed engines). An exported
    # ABI_API_RELOAD=false keeps it off.
    env["ABI_API_RELOAD"] = env.get("ABI_API_RELOAD") or "true"
    env["ABI_PORT"] = str(spec.port)
    env["ABI_HOST"] = env.get("ABI_HOST", BIND_HOST)
    # Point the triple-store adapter at the worktree-local oxigraph server.
    _point_at_oxigraph(env, ports)
    # We hand out BROWSER_HOST, but we can't know what the user actually typed
    # (or which host WSL forwarding put them on), and a wrong guess is a silent
    # CORS failure. Allow every spelling that can legitimately reach us.
    nexus_port = ports["nexus-web"]
    nexus_origins = [
        f"http://{host}:{nexus_port}"
        for host in dict.fromkeys([BROWSER_HOST, "localhost", "127.0.0.1"])
    ]
    extra = env.get("ABI_CORS_EXTRA_ORIGINS", "")
    extra_list = [o for o in extra.split(",") if o.strip()]
    for origin in nexus_origins:
        if origin not in extra_list:
            extra_list.append(origin)
    env["ABI_CORS_EXTRA_ORIGINS"] = ",".join(extra_list)
    _set_public_hosts(env, nexus_port, spec.port)
    cmd = ["uv", "run", "python", "-m", "naas_abi_core.apps.api.api"]
    return _spawn(spec, cmd, _project_root(), env)


def _set_public_hosts(env: dict[str, str], nexus_port: int, api_port: int) -> None:
    """The stack's public origins, for every engine process: configs render
    {{ secret.PUBLIC_WEB_HOST }} and {{ secret.PUBLIC_API_HOST }}, and a
    missing secret fails the config without a TTY."""
    # Ensure Nexus API builds links (invitations) against the dynamically
    # allocated local web port used by `abi dev up`.
    # Must match the origin the browser is actually on, or the link
    # lands on a second origin with no session.
    env["FRONTEND_URL"] = f"http://{BROWSER_HOST}:{nexus_port}"
    # Keep config-templated frontend URLs in sync when they reference
    # {{ secret.PUBLIC_WEB_HOST }}.
    env["PUBLIC_WEB_HOST"] = f"{BROWSER_HOST}:{nexus_port}"
    # Module asset URLs are built from public_api_host. The dotenv adapter
    # prefers .env over process env, so PUBLIC_API_HOST / NEXUS_API_URL here
    # only win when those keys are absent from .env. ABI_DEV_PUBLIC_API_ORIGIN
    # is read by public_api_host() from the process env and is never a secret.
    api_origin = f"http://{BROWSER_HOST}:{api_port}"
    env["ABI_DEV_PUBLIC_API_ORIGIN"] = api_origin
    env["PUBLIC_API_HOST"] = f"{BROWSER_HOST}:{api_port}"
    env["NEXUS_API_URL"] = api_origin
    # Nexus's own API URL, which the sign-in redirect URI is built from.
    env["API_URL"] = api_origin
    # The built-in IdP's issuer (config: `{{ secret.ABI_IDP_ISSUER }}`): Nexus
    # serves it at /idp on this origin. Like the origins above, only when the
    # .env does not say otherwise (the dotenv adapter reads .env first). Every
    # engine process loads the project's config, so every one gets it: without
    # it a config naming the issuer hard-fails (no TTY to ask).
    env[IDP_ISSUER_ENV] = f"{api_origin}/idp"


def _launch_dagster(
    spec: ServiceSpec,
    ports: dict[str, int],
    log_level: str | None = None,
    skip_ontology_loading: bool = True,
    config_overlay: Path | None = None,
) -> int:
    env = os.environ.copy()
    if config_overlay is not None:
        env[CONFIG_OVERLAY_ENV] = str(config_overlay)
    env.setdefault("DAGSTER_HOME", str(_project_root() / ".dagster"))
    Path(env["DAGSTER_HOME"]).mkdir(parents=True, exist_ok=True)
    # dagster and the api share this stack's single oxigraph, so the ontology
    # bootstrap only needs to happen once. Letting both do it doubles tens of
    # thousands of triple inserts and makes them contend for the same writes.
    # The api owns it — except when it isn't running, where dagster has to do
    # the bootstrap itself or the store stays empty.
    if skip_ontology_loading:
        env["ABI_SKIP_ONTOLOGY_LOADING"] = "true"
    # Dagster loads the same engine in its code server, so it goes silent in
    # the same way the api does. This is our loguru sink, not dagster's own
    # `--log-level` (left at its default so the daemon doesn't drown the pane).
    env["LOG_LEVEL"] = _resolve_log_level(log_level)
    _point_at_oxigraph(env, ports)
    _set_public_hosts(env, ports["nexus-web"], ports["api"])
    cmd = [
        "uv",
        "run",
        "dagster",
        "dev",
        "--host",
        BIND_HOST,
        "--port",
        str(spec.port),
        "-m",
        "naas_abi_core.apps.dagster.dagster",
    ]
    return _spawn(spec, cmd, _project_root(), env)


def _launch_nexus_web(spec: ServiceSpec, ports: dict[str, int]) -> int:
    root = _project_root()
    _ensure_nexus_web_sources(root)

    web_dir = root / NEXUS_WEB_DIR
    nexus_root = root / NEXUS_ROOT
    if not web_dir.exists():
        raise click.ClickException(
            f"Nexus web directory not found: {web_dir}. "
            "Check that the naas-abi package is checked out under "
            "`libs/naas-abi`."
        )

    runner = shutil.which("pnpm") or shutil.which("npx")
    if runner is None:
        raise click.ClickException(
            "Neither `pnpm` nor `npx` is on PATH. Install Node.js / pnpm "
            "to run the Nexus web dev server."
        )

    # Auto-install Nexus JS deps when missing. The monorepo uses pnpm
    # workspaces, so install must run from the Nexus root, not the web app.
    if not (web_dir / "node_modules").exists():
        pnpm = shutil.which("pnpm")
        if pnpm is None:
            raise click.ClickException(
                "nexus-web has no node_modules and `pnpm` is not on PATH. "
                "Install pnpm (https://pnpm.io/installation) and retry."
            )
        click.echo(
            "nexus-web: node_modules missing — running `pnpm install` "
            f"in {NEXUS_ROOT} (this can take a few minutes the first time)..."
        )
        result = subprocess.run([pnpm, "install"], cwd=str(nexus_root), check=False)
        if result.returncode != 0:
            raise click.ClickException(
                f"`pnpm install` failed (exit {result.returncode}). "
                "Inspect the output above and re-run `abi dev up` once fixed."
            )
        click.echo("nexus-web: dependencies installed.")

    env = os.environ.copy()
    env["PORT"] = str(spec.port)
    # NEXT_PUBLIC_* is inlined into the client bundle, so this is a URL the
    # browser dials directly — same origin family as the page it came from.
    env["NEXT_PUBLIC_API_URL"] = _service_url(ports["api"])
    env["NEXT_PUBLIC_NEXUS_ENV"] = env.get("NEXT_PUBLIC_NEXUS_ENV", "local")
    env["NODE_ENV"] = env.get("NODE_ENV", "development")

    # next dev listens on every interface unless told otherwise: BIND_HOST,
    # like every other `abi dev` service.
    args = ["next", "dev", "--hostname", BIND_HOST, "--port", str(spec.port)]
    cmd = [runner, "exec", *args] if runner.endswith("pnpm") else [runner, *args]
    return _spawn(spec, cmd, web_dir, env)


def _ensure_nexus_web_sources(project_root: Path) -> None:
    web_dir = project_root / NEXUS_WEB_DIR
    if web_dir.exists():
        return

    alt_web_dir = project_root / ALT_NEXUS_WEB_DIR
    if not alt_web_dir.exists():
        gitmodules_path = project_root / ".gitmodules"
        if gitmodules_path.exists():
            result = subprocess.run(
                ["git", "submodule", "update", "--init", "--recursive", ".abi"],
                cwd=str(project_root),
                check=False,
            )
            if result.returncode != 0:
                raise click.ClickException(
                    "Failed to initialize `.abi` submodule. "
                    "Run `git submodule update --init --recursive .abi` and retry."
                )

    alt_web_dir = project_root / ALT_NEXUS_WEB_DIR
    if not alt_web_dir.exists():
        return

    libs_dir = project_root / "libs"
    libs_dir.mkdir(parents=True, exist_ok=True)
    expected_link = project_root / "libs" / "naas-abi"
    alt_package_root = project_root / ".abi" / "libs" / "naas-abi"

    if expected_link.exists():
        return

    try:
        # `alt_package_root` is not a descendant of `expected_link.parent`
        # (it lives under `.abi/`), so `Path.relative_to` would raise. Use
        # os.path.relpath, which walks up via `..` to build the relative target.
        expected_link.symlink_to(
            os.path.relpath(alt_package_root, expected_link.parent)
        )
    except Exception as exc:
        raise click.ClickException(
            "Failed to create `libs/naas-abi` symlink to `.abi/libs/naas-abi`. "
            "Create it manually and retry."
        ) from exc


# Readiness paths per service. Empty string == skip probing.
SERVICE_READY_PATHS = {
    "oxigraph": "/health",
    "api": "/",
    "dagster": "/",
    "nexus-web": "/",
    "nats": "/healthz",  # probed against the derived monitor port, not ports["nats"] -- see _ready_probe_port
    "jaeger": "/",  # the query API / UI port
}


def _ready_probe_port(name: str, port: int) -> int:
    """Port to HTTP-probe for readiness -- usually `port`, except nats.

    `ports["nats"]` is the client (protocol) port, not an HTTP endpoint;
    the monitoring server nats-server also exposes lives on a derived port.
    """
    return _nats_monitor_port(port) if name == "nats" else port


def _start_service(
    name: str,
    ports: dict[str, int],
    log_level: str | None = None,
    selected: list[str] | None = None,
    config_overlay: Path | None = None,
) -> ServiceSpec:
    existing_spec = _service_spec(name, ports[name])

    existing_pid = _read_pid(existing_spec)
    if existing_pid and _pid_alive(existing_pid):
        click.echo(f"{name}: already running (pid {existing_pid})")
        return existing_spec

    # If our preferred port is busy (stale process, another worktree on
    # this machine, …), pick the next free port in the service's range
    # and persist it so subsequent commands stay aligned.
    preferred = ports[name]
    actual = _find_free_port(name, preferred)
    if actual != preferred:
        click.echo(
            f"{name}: port {preferred} busy, using {actual} instead",
        )
        ports[name] = actual
        # Update instance.json so `status`, `logs`, `down`, etc. see the
        # same port we actually bound.
        path = _instance_path()
        if path.exists():
            data = json.loads(path.read_text())
            data.setdefault("ports", {})[name] = actual
            path.write_text(json.dumps(data, indent=2) + "\n")

    spec = _service_spec(name, actual)

    if name == "oxigraph":
        pid = _launch_oxigraph(spec)
    elif name == "nats":
        pid = _launch_nats(spec)
    elif name == "jaeger":
        pid = _launch_jaeger(spec)
    elif name == "api":
        extra = {"config_overlay": config_overlay} if config_overlay else {}
        pid = _launch_api(spec, ports, log_level, **extra)
    elif name == "nexus-web":
        pid = _launch_nexus_web(spec, ports)
    elif name == "dagster":
        # No explicit selection == the default `abi dev up`, which starts the
        # api too, so it is the ontology owner.
        api_is_running = "api" in (selected if selected is not None else ALL_SERVICES)
        extra = {"config_overlay": config_overlay} if config_overlay else {}
        pid = _launch_dagster(
            spec, ports, log_level, skip_ontology_loading=api_is_running, **extra
        )
    else:
        raise click.ClickException(f"Unknown service: {name}")
    _pid_path(spec).write_text(f"{pid}\n")
    click.echo(f"{name}: started (pid {pid}) on {_service_url(spec.port)}")
    return spec


def _stop_service(name: str, port: int, force: bool = False) -> None:
    """Stop a service.

    Default: SIGTERM the process group, wait up to 10s, escalate to
    SIGKILL only if it doesn't die in time (graceful shutdown lets
    uvicorn/dagster flush logs and release sockets cleanly).

    With ``force=True``: send SIGKILL immediately. No grace period. Used
    by the `Q` hotkey when you want out *now*.
    """
    spec = _service_spec(name, port)
    pid = _read_pid(spec)
    if pid is None:
        return
    if not _pid_alive(pid):
        _pid_path(spec).unlink(missing_ok=True)
        return

    if force:
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except ProcessLookupError:
            pass
        _pid_path(spec).unlink(missing_ok=True)
        click.echo(f"{name}: killed (pid {pid}, SIGKILL)")
        return

    try:
        # Kept: children (uvicorn workers, next's node) outlive the leader briefly.
        pgid = os.getpgid(pid)
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        _pid_path(spec).unlink(missing_ok=True)
        return

    # Done when the leader is gone *and* the port is free; otherwise the next
    # `abi dev up` finds it busy and moves the service to another port, which
    # breaks the api <-> nexus-web wiring (URLs, CORS) set at their launch.
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if not _pid_alive(pid) and not _port_in_use(port):
            break
        time.sleep(0.2)
    else:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        release = time.monotonic() + 3.0
        while _port_in_use(port) and time.monotonic() < release:
            time.sleep(0.1)

    _pid_path(spec).unlink(missing_ok=True)
    click.echo(f"{name}: stopped (pid {pid})")


# =============================================================================
# dev.modules: SDK modules run next to the engine (dev_modules.py)
# =============================================================================


def _last_run_on_nats() -> bool:
    """Whether the last `abi dev up` ran in NATS mode (its overlay has a broker),
    as with `--with-nats` on a project config without a `nats:` block."""
    try:
        return bool(read_overlay(_dev_dir() / DEV_OVERLAY_FILENAME).get("nats"))
    except (OSError, ValueError):
        return False


def _dev_modules(strict: bool = True, *, with_nats: bool | None = None) -> dict:
    """The enabled `dev.modules` by name. ``strict=False`` (stopping, status)
    reports an invalid block and carries on without modules. ``with_nats``: the
    mode of the run (`abi dev up`); otherwise NATS mode is the project's own or
    the one the last run was in."""
    try:
        modules = load_dev_modules()
    except Exception as exc:
        if not strict:
            click.echo(f"⚠ ignoring dev.modules: {exc}", err=True)
            return {}
        raise click.ClickException(
            f"Invalid `dev.modules` in the project config: {exc}"
        ) from exc
    # The built-in IdP, unless the project declares it or has providers of its
    # own. It is a module over NATS: a run without NATS has none. The run's
    # mode, not the config's block, decides: `--with-nats` on a project without
    # one writes the IdP's issuer into the overlay, so it has to be served.
    if with_nats is None:
        with_nats = _project_declares_nats() or _last_run_on_nats()
    if with_nats:
        modules = with_builtin_idp(modules, _project_identity())
    clashes = sorted(set(modules) & set(KNOWN_SERVICES))
    if clashes:
        raise click.ClickException(
            f"dev.modules names clash with stack services: {', '.join(clashes)}"
        )
    return modules


def _module_spec(name: str) -> ServiceSpec:
    # No port: a module only dials out (to nats).
    return _service_spec(name, 0)


def _display_url(spec: ServiceSpec) -> str:
    return _service_url(spec.port) if spec.port else "dev module"


def _split_selection(
    services: tuple[str, ...], modules: dict
) -> tuple[tuple[str, ...], list[str]]:
    """`--service` names split into stack services and dev modules."""
    unknown = [s for s in services if s not in KNOWN_SERVICES and s not in modules]
    if unknown:
        raise click.BadParameter(
            f"Unknown service(s): {', '.join(unknown)}. "
            f"Choose from: {', '.join((*KNOWN_SERVICES, *modules))}.",
            param_hint="'--service'",
        )
    core = tuple(s for s in services if s in KNOWN_SERVICES)
    return core, [name for name in modules if name in services]


def _module_overlay(config_overlay: Path | None) -> dict:
    """The NATS dev stack modules connect to: this run's overlay or the last one."""
    path = config_overlay or _dev_dir() / DEV_OVERLAY_FILENAME
    overlay = read_overlay(path) if path.exists() else {}
    if not overlay.get("nats"):
        raise click.ClickException(
            "dev.modules run against the NATS dev stack: start it with "
            "`abi dev up` first (not `--without-nats`)."
        )
    return overlay


def _module_key(module, overlay: dict) -> str:
    """A fresh service key for the dev module's account, created when missing
    (``module/<project>/<module_id>``), in the project's IAM store."""
    from naas_abi_core.engine.call_context import as_service_account

    from naas_abi_cli.cli.iam import open_project_iam, provision_dev_modules

    project = overlay["nats"]["discovery"]["project"]
    try:
        # Tell the dev broker of this run, not the one the config names.
        iam, notify = open_project_iam(nats_url=overlay["nats"].get("nats_url"))
    except Exception as exc:
        raise click.ClickException(
            f"{module.name}: cannot open IAM for its key: {exc}"
        ) from exc
    try:
        with as_service_account("engine"):
            key = provision_dev_modules(iam, project, {module.name: module.identity})
        notify()
    finally:
        iam.close()
    return key[module.name]


def _start_module(module, overlay: dict) -> ServiceSpec:
    spec = _module_spec(module.name)
    existing = _read_pid(spec)
    if existing and _pid_alive(existing):
        click.echo(f"{module.name}: already running (pid {existing})")
        return spec
    base = dict(os.environ)
    if is_builtin_idp(module):
        # Only the IdP is told the secret of the client Nexus signs in with.
        ports = _load_or_create_instance()["ports"]
        signup = idp_signup_allowed(BIND_HOST, os.environ)
        if not signup and IDP_SIGNUP_ENV not in os.environ:
            click.echo(
                f"{module.name}: self-registration is off: abi dev listens on "
                f"{BIND_HOST}, beyond this machine. Invite people (abi user invite), "
                f"or set {IDP_SIGNUP_ENV}=1 to let any address register."
            )
        base.update(
            idp_environment(
                _api_origin(ports),
                ensure_idp_client_secret(_project_root() / ".env"),
                web_origin=(
                    f"http://{BROWSER_HOST}:{ports['nexus-web']}"
                    if "nexus-web" in ports
                    else None
                ),
                signup=signup,
            )
        )
    env = module_environment(
        module,
        overlay,
        _project_root(),
        base,
        service_key=_module_key(module, overlay),
    )
    pid = _spawn(spec, module_command(module), _project_root(), env)
    _pid_path(spec).write_text(f"{pid}\n")
    command = " ".join(["python -m", module.module, *module.args])
    click.echo(f"{module.name}: started (pid {pid}): {command}")
    return spec


def _stop_module(name: str, force: bool = False) -> None:
    """SIGTERM the module's group (its supervisor and the module, which drains),
    wait, then SIGKILL; ``force`` kills at once."""
    spec = _module_spec(name)
    pid = _read_pid(spec)
    if pid is None:
        return
    if not _pid_alive(pid):
        _pid_path(spec).unlink(missing_ok=True)
        return
    try:
        pgid = os.getpgid(pid)
        os.killpg(pgid, signal.SIGKILL if force else signal.SIGTERM)
    except ProcessLookupError:
        _pid_path(spec).unlink(missing_ok=True)
        return
    if not force:
        deadline = time.monotonic() + MODULE_STOP_SECONDS
        while _pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.2)
        if _pid_alive(pid):
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    _pid_path(spec).unlink(missing_ok=True)
    click.echo(f"{name}: stopped (pid {pid})")


def _stop_any(name: str, ports: dict[str, int], force: bool = False) -> None:
    if name in KNOWN_SERVICES:
        _stop_service(name, ports[name], force=force)
    else:
        _stop_module(name, force=force)


# =============================================================================
# Foreground log streaming
# =============================================================================

# Per-service color used in log prefixes and the status panel.
_SERVICE_STYLES = {
    "oxigraph": "cyan",
    "api": "green",
    "dagster": "blue",
    "nexus-web": "magenta",
    "nats": "yellow",
}


LOG_BUFFER_LINES = 2000  # per-service ring buffer cap


def _build_status_panel(
    started: list[ServiceSpec],
    ports: dict[str, int],
    focused: str,
    health_state: dict[str, dict],
) -> Table:
    """Render the status table from cached health state — no I/O here.

    `health_state[name]` should contain keys `pid`, `alive`, `ready`. The
    health probe loop refreshes it asynchronously so this stays instant.
    """
    table = Table(
        show_header=True,
        header_style="bold",
        expand=True,
        title=None,
    )
    table.add_column("#", width=3)
    table.add_column("Service")
    table.add_column("URL")
    table.add_column("PID")
    table.add_column("Health", justify="center")

    started_names = {spec.name for spec in started}
    visible = [name for name in KNOWN_SERVICES if name in started_names] + [
        spec.name for spec in started if spec.name not in KNOWN_SERVICES
    ]
    for idx, name in enumerate(visible, start=1):
        port = ports[name]
        style = _SERVICE_STYLES.get(name, "white")
        state = health_state.get(name, {})
        pid = state.get("pid")
        alive = state.get("alive", False)
        ready = state.get("ready", False)

        if pid is None:
            pid_cell = Text("-", style="dim")
        elif alive:
            pid_cell = Text(str(pid))
        else:
            pid_cell = Text(f"{pid} (dead)", style="red")

        if pid is not None and not alive:
            health = Text("● crashed", style="red")
        elif ready:
            health = Text("● ready", style="green")
        else:
            health = Text("● starting", style="yellow")

        is_focus = name == focused
        marker = f"[bold]›{idx}[/bold]" if is_focus else f" {idx}"
        name_text = Text(name, style=f"bold {style}" if is_focus else style)

        table.add_row(
            marker,
            name_text,
            _display_url(_service_spec(name, port)),
            pid_cell,
            health,
        )

    return table


def _health_probe_loop(
    started: list[ServiceSpec],
    ports: dict[str, int],
    health_state: dict[str, dict],
    lock: threading.Lock,
    stop_event: threading.Event,
) -> None:
    """Background refresh of pid liveness + HTTP readiness."""
    while not stop_event.is_set():
        for spec in started:
            port = ports[spec.name]
            spec_ref = _service_spec(spec.name, port)
            pid = _read_pid(spec_ref)
            alive = pid is not None and _pid_alive(pid)
            if spec.name not in KNOWN_SERVICES:  # a dev module: nothing to probe
                ready = alive
            else:
                ready = (
                    _http_ready(
                        _ready_probe_port(spec.name, port),
                        path=SERVICE_READY_PATHS.get(spec.name, "/"),
                        timeout=0.4,
                    )
                    if alive
                    else False
                )
            with lock:
                health_state[spec.name] = {
                    "pid": pid,
                    "alive": alive,
                    "ready": ready,
                }
            if stop_event.is_set():
                return
        # Probe cadence — short enough to feel live, long enough not to
        # hammer the API for /-route logs.
        stop_event.wait(timeout=1.5)


def _format_log_line(service_name: str, line: str) -> Text:
    """Render `[service ] line` with the service-color prefix."""
    style = _SERVICE_STYLES.get(service_name, "white")
    out = Text()
    out.append(f"[{service_name:<9}] ", style=style)
    out.append(line)
    return out


class _KeyboardReader:
    """Reads single chars in raw mode without echo. macOS / Linux only.

    Intentionally does NOT enable xterm mouse reporting — we want the
    terminal's native scrollback / text selection to keep working.
    """

    def __init__(self, on_key) -> None:
        self._on_key = on_key
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._old_settings: list | None = None
        self._fd = sys.stdin.fileno() if sys.stdin.isatty() else None

    def start(self) -> None:
        if self._fd is None:
            return
        self._old_settings = termios.tcgetattr(self._fd)
        tty.setcbreak(self._fd)
        self._thread = threading.Thread(target=self._run, daemon=True, name="keyboard")
        self._thread.start()

    def _read_csi(self) -> bytes | None:
        """Read the rest of a CSI sequence after ESC [.

        Returns the full payload after `[` (excluding the introducer), ending
        with the final byte (in the range 0x40-0x7E). Returns None on EOF or
        if the sequence doesn't arrive in time.
        """
        import select

        assert self._fd is not None
        payload = b""
        deadline = time.monotonic() + 0.1
        while time.monotonic() < deadline and len(payload) < 64:
            timeout = max(0.0, deadline - time.monotonic())
            ready, _, _ = select.select([self._fd], [], [], timeout)
            if not ready:
                if payload:
                    deadline += 0.02  # tiny grace for slow terminals
                    continue
                return None
            try:
                b = os.read(self._fd, 1)
            except OSError:
                return None
            if not b:
                return None
            payload += b
            # CSI final byte.
            if 0x40 <= b[0] <= 0x7E:
                return payload
        return payload or None

    def _decode_csi(self, payload: bytes) -> str | None:
        """Map a CSI payload (without the leading ESC [) to a logical key."""
        if payload in (b"A",):
            return "UP"
        if payload in (b"B",):
            return "DOWN"
        if payload == b"5~":
            return "PGUP"
        if payload == b"6~":
            return "PGDN"
        # SGR mouse: <btn>;<x>;<y>M|m  (we only care about press = M).
        if payload.startswith(b"<") and payload[-1:] in (b"M", b"m"):
            try:
                body = payload[1:-1].decode("ascii")
                parts = body.split(";")
                btn = int(parts[0])
            except (ValueError, IndexError):
                return None
            if payload[-1:] == b"M":
                # Buttons 64 / 65 are wheel up / wheel down. Shift/Ctrl
                # variants set the modifier bits — strip them.
                base = btn & ~0x1C  # clear shift/meta/ctrl bits
                if base == 64:
                    return "WHEELUP"
                if base == 65:
                    return "WHEELDOWN"
        return None

    def _run(self) -> None:
        import select

        assert self._fd is not None
        while not self._stop.is_set():
            ready, _, _ = select.select([self._fd], [], [], 0.2)
            if not ready:
                continue
            try:
                ch = os.read(self._fd, 1)
            except OSError:
                return
            if not ch:
                return

            if ch == b"\x1b":
                # Expect CSI introducer next.
                ready2, _, _ = select.select([self._fd], [], [], 0.05)
                if not ready2:
                    # Bare ESC — ignore.
                    continue
                try:
                    nxt = os.read(self._fd, 1)
                except OSError:
                    return
                if nxt != b"[":
                    continue
                payload = self._read_csi()
                if payload is None:
                    continue
                mapped = self._decode_csi(payload)
                if mapped is None:
                    continue
                try:
                    self._on_key(mapped)
                except Exception:  # noqa: BLE001,S110
                    pass
                continue

            try:
                self._on_key(ch.decode("utf-8", errors="replace"))
            except Exception:  # noqa: BLE001,S110
                pass

    def stop(self) -> None:
        self._stop.set()
        if self._fd is not None and self._old_settings is not None:
            try:
                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old_settings)
            except termios.error:
                pass
        if self._thread is not None:
            self._thread.join(timeout=0.5)


RECENT_DUMP_LINES = 30


def _admin_address() -> str:
    """The platform administrator of the project's config.yaml (the first
    superadmin), read from .env when the config names it as a secret."""
    config = _project_root() / "config.yaml"
    admins = configured_superadmins(config.read_text()) if config.exists() else []
    for email in admins:
        if email.startswith("secret:"):
            env = _project_root() / ".env"
            for line in env.read_text().splitlines() if env.exists() else []:
                if line.startswith(email[len("secret:") :] + "="):
                    return line.split("=", 1)[1].strip()
            continue
        return email
    return ADMIN_EMAIL


def _sign_in_hint(ports: dict[str, int]) -> list[str]:
    """How to sign in to a fresh stack: Nexus has no password. The built-in
    identity provider mails a code to the address, and in dev the mail is a file."""
    web = ports.get("nexus-web")
    where = f"http://{BROWSER_HOST}:{web}" if web else _api_origin(ports)
    return [
        (
            f"Sign in: {where} as {_admin_address()}. The identity provider mails a sign-in "
            "code to that address; in dev the mail is a file in storage/email."
        ),
        "Print the code: `abi dev code`",
    ]


def _ensure_project_nats_env() -> None:
    """Generate the secrets a project config's `nats:` block names into `.env`
    (the broker's passwords, the auth callout's seed).

    The engine renders the whole config before it merges the dev overlay, and
    a missing ``{{ secret.X }}`` fails without a TTY: needed in NATS mode, and
    with `--without-nats` too, whose overlay only turns the block off.
    """
    if not _project_declares_nats():
        return
    env_path = _project_root() / ".env"
    ensure_nats_passwords(env_path)
    ensure_nats_callout_seed(env_path)


def _stream_log_to_console(
    spec: ServiceSpec,
    buffer: collections.deque,
    focus_state: dict,
    focus_lock: threading.Lock,
    console: Console,
    stop_event: threading.Event,
) -> None:
    """Tail a service's log file, buffer every line, and print it via the
    rich Console if the current filter accepts this service.

    Printing through `console.print` while a `Live` is active makes Rich
    insert the line ABOVE the pinned region — so logs scroll naturally in
    the terminal and native scrollback / selection keep working.
    """
    log_file = _log_path(spec)
    for _ in range(50):
        if log_file.exists():
            break
        if stop_event.is_set():
            return
        time.sleep(0.1)
    try:
        fh = open(log_file, "rb")
    except OSError:
        return
    try:
        pending = b""
        while not stop_event.is_set():
            chunk = fh.read(4096)
            if not chunk:
                time.sleep(0.15)
                continue
            pending += chunk
            while b"\n" in pending:
                line_bytes, pending = pending.split(b"\n", 1)
                line = line_bytes.decode("utf-8", errors="replace")
                buffer.append(line)
                with focus_lock:
                    focused = focus_state["value"]
                if focused == "all" or focused == spec.name:
                    console.print(_format_log_line(spec.name, line), soft_wrap=False)
    finally:
        fh.close()


def _open_letter_map(started: list[ServiceSpec]) -> dict[str, str]:
    """Map first-letter shortcut → service name, skipping collisions.

    Two services starting with the same letter would race for the key, so
    drop both rather than silently bind to one of them.
    """
    seen: dict[str, str | None] = {}
    for spec in started:
        if not spec.port:  # a dev module: nothing to open
            continue
        if spec.name == "nats":  # a client port, no web page: keeps `n` for nexus-web
            continue
        first = spec.name[:1].lower()
        if not first.isalpha():
            continue
        if first in seen:
            seen[first] = None  # mark as collision
        else:
            seen[first] = spec.name
    return {k: v for k, v in seen.items() if v is not None}


def _build_hint(
    started: list[ServiceSpec],
    focused: str,
) -> Text:
    """The keybind helper line that lives right under the status table."""
    out = Text()
    out.append("Filter:  ", style="dim")
    for i, spec in enumerate(started, start=1):
        style = _SERVICE_STYLES.get(spec.name, "white")
        active = focused == spec.name
        prefix = "[" if active else " "
        suffix = "]" if active else " "
        out.append(
            f"{prefix}{i}={spec.name}{suffix}",
            style=f"bold {style}" if active else style,
        )
        out.append(" ")
    all_active = focused == "all"
    out.append(
        " [0=all] " if all_active else "  0=all  ",
        style="bold" if all_active else "dim",
    )

    open_map = _open_letter_map(started)
    if open_map:
        out.append("    open:", style="dim")
        for letter, name in open_map.items():
            style = _SERVICE_STYLES.get(name, "white")
            out.append(f" {letter}={name}", style=style)
    out.append("    r=restart  •  q=stop  •  Q=kill (SIGKILL)", style="dim")
    return out


def _follow_until_interrupt(
    started: list[ServiceSpec],
    ports: dict[str, int],
    log_level: str | None = None,
    start_module=None,
) -> None:
    """Live status bar + hint pinned at the bottom; logs scroll above them.

    The terminal's own scrollback works (no alt-screen). Hotkeys 1/2/3 filter
    which service streams; 0 returns to interleaved.
    """
    console = Console()
    outer_stop_event = threading.Event()  # keyboard + probe + main loop
    threads: list[threading.Thread] = []  # health probe
    log_threads: list[threading.Thread] = []  # streamer threads (per session)
    # Streamers share this event; restarting the stack swaps it for a fresh one
    # so the new generation of streamers doesn't inherit a set() event.
    session_stop_holder: dict[str, threading.Event] = {"value": threading.Event()}

    buffers: dict[str, collections.deque] = {
        spec.name: collections.deque(maxlen=LOG_BUFFER_LINES) for spec in started
    }
    health_state: dict[str, dict] = {
        spec.name: {"pid": None, "alive": False, "ready": False} for spec in started
    }
    health_lock = threading.Lock()

    # Filter state: "all" or a service name.
    focus_state = {"value": "all"}
    focus_lock = threading.Lock()
    index_to_name = {i + 1: spec.name for i, spec in enumerate(started)}
    open_letters = _open_letter_map(started)

    # Remember which services this session manages so restart can re-spawn
    # the exact same set after stopping them all.
    selected_names = [spec.name for spec in started]

    # Restart guard: hitting `r` rapidly should not start parallel restarts.
    restart_lock = threading.Lock()
    restart_in_progress = {"value": False}

    # Set by the `Q` hotkey to ask the finally cleanup for SIGKILL instead
    # of the default SIGTERM-then-wait. Plain `q` (lowercase) leaves this
    # False and gets the graceful shutdown.
    force_quit = {"value": False}

    live_holder: dict[str, Live | None] = {"value": None}

    def render() -> Group:
        with focus_lock:
            focused = focus_state["value"]
        with health_lock:
            snapshot = {k: dict(v) for k, v in health_state.items()}
        status = _build_status_panel(started, ports, focused, snapshot)
        hint = _build_hint(started, focused)
        return Group(status, hint)

    def force_refresh() -> None:
        live = live_holder["value"]
        if live is not None:
            try:
                live.update(render(), refresh=True)
            except Exception:  # noqa: BLE001,S110
                pass

    def dump_recent(name: str) -> None:
        """Print the last RECENT_DUMP_LINES of a service to give context."""
        recent = list(buffers[name])[-RECENT_DUMP_LINES:]
        if not recent:
            return
        style = _SERVICE_STYLES.get(name, "white")
        console.print(
            Text.assemble(
                ("── recent ", "dim"),
                (name, style),
                (f" ({len(recent)} lines) ──", "dim"),
            )
        )
        for line in recent:
            console.print(_format_log_line(name, line), soft_wrap=False)

    def open_service(name: str) -> None:
        port = ports[name]
        url = _service_url(port)
        style = _SERVICE_STYLES.get(name, "white")
        console.print(
            Text.assemble(
                ("── opening ", "dim"),
                (name, f"bold {style}"),
                (f" at {url} ──", "dim"),
            )
        )
        try:
            webbrowser.open(url)
        except Exception as exc:  # pragma: no cover - best-effort  # noqa: BLE001
            console.print(Text(f"   failed to open browser: {exc}", style="red"))

    def _spawn_streamers() -> None:
        """Start one log streamer per currently-started service.

        Uses the current `session_stop_holder["value"]` event so restart can
        atomically kill the previous generation by `set()`ing its event then
        installing a fresh one before this call.
        """
        event = session_stop_holder["value"]
        for spec in started:
            t = threading.Thread(
                target=_stream_log_to_console,
                args=(
                    spec,
                    buffers[spec.name],
                    focus_state,
                    focus_lock,
                    console,
                    event,
                ),
                daemon=True,
                name=f"log-{spec.name}",
            )
            t.start()
            log_threads.append(t)

    def restart_services() -> None:
        """Stop everything and start it back up. Meant to run in a thread."""
        with restart_lock:
            if restart_in_progress["value"]:
                return
            restart_in_progress["value"] = True
        try:
            console.print(Text("── restarting services... ──", style="bold yellow"))

            # 1. Kill streamer threads. New event will be installed below so
            #    later streamers don't inherit this one (already set).
            session_stop_holder["value"].set()
            for t in log_threads:
                t.join(timeout=1.5)
            log_threads.clear()

            # 2. Stop the service processes (reverse order: api/dagster
            #    before oxigraph so they don't get cranky losing the store).
            for spec in reversed(started):
                _stop_any(spec.name, ports)

            # 3. Reset per-service state.
            for buf in buffers.values():
                buf.clear()
            with health_lock:
                for name in health_state:
                    health_state[name] = {
                        "pid": None,
                        "alive": False,
                        "ready": False,
                    }

            # 4. Re-spawn services in the original order.
            started.clear()
            for name in selected_names:
                if name not in KNOWN_SERVICES:
                    started.append(start_module(name))
                    continue
                spec = _start_service(name, ports, log_level, selected_names)
                started.append(spec)
                # Same boot-dependency wait as the initial `dev_up`.
                if (
                    name == "oxigraph"
                    and any(n in selected_names for n in ("api", "dagster"))
                    and not _wait_until_ready(spec.port, max_wait=15.0, path="/health")
                ):
                    console.print(
                        Text(
                            "⚠ oxigraph not ready in 15s; continuing anyway",
                            style="yellow",
                        )
                    )

            # 5. Fresh event, fresh streamers.
            session_stop_holder["value"] = threading.Event()
            _spawn_streamers()

            console.print(Text("── restart complete ──", style="bold green"))
        except Exception as exc:  # pragma: no cover - defensive  # noqa: BLE001
            console.print(Text(f"restart failed: {exc}", style="red"))
        finally:
            restart_in_progress["value"] = False

    def on_key(ch: str) -> None:
        if ch in ("q", "\x03"):
            # Graceful: SIGTERM, wait 10s, escalate to SIGKILL on holdouts.
            os.kill(os.getpid(), signal.SIGINT)
            return
        if ch == "Q":
            # Forceful: SIGKILL the whole tree immediately. For when you're
            # done waiting.
            force_quit["value"] = True
            console.print(
                Text(
                    "── Q pressed: killing services immediately (SIGKILL) ──",
                    style="bold red",
                )
            )
            os.kill(os.getpid(), signal.SIGINT)
            return
        if ch in ("r", "R"):
            # Restart in a worker thread so the UI / keyboard stays live
            # during the (~few-second) stop-start cycle.
            threading.Thread(
                target=restart_services, daemon=True, name="restart"
            ).start()
            return
        lower = ch.lower()
        # Reserve r/q (already handled above) from the open-letter map so
        # a service whose name happens to start with those letters can't
        # shadow the global hotkey.
        if lower in open_letters and lower not in ("q", "r"):
            open_service(open_letters[lower])
            return
        if ch == "0":
            with focus_lock:
                if focus_state["value"] != "all":
                    focus_state["value"] = "all"
                    console.print(
                        Text("── filter cleared: showing all services ──", style="dim")
                    )
            force_refresh()
            return
        if ch.isdigit():
            idx = int(ch)
            if idx in index_to_name:
                new_focus = index_to_name[idx]
                with focus_lock:
                    if focus_state["value"] != new_focus:
                        focus_state["value"] = new_focus
                        style = _SERVICE_STYLES.get(new_focus, "white")
                        console.print(
                            Text.assemble(
                                ("── focused on ", "dim"),
                                (new_focus, f"bold {style}"),
                                (" — only its logs will follow ──", "dim"),
                            )
                        )
                        dump_recent(new_focus)
                force_refresh()
                return

    keyboard = _KeyboardReader(on_key=on_key)

    keyboard.start()
    try:
        with Live(
            render(),
            console=console,
            refresh_per_second=4,
            transient=False,
            screen=False,  # native scrollback works
        ) as live:
            live_holder["value"] = live

            _spawn_streamers()

            probe_thread = threading.Thread(
                target=_health_probe_loop,
                args=(started, ports, health_state, health_lock, outer_stop_event),
                daemon=True,
                name="health-probe",
            )
            probe_thread.start()
            threads.append(probe_thread)

            try:
                while True:
                    time.sleep(0.25)
                    live.update(render())
                    # Don't auto-exit if a restart is in flight — health
                    # legitimately drops to all-dead between stop and spawn.
                    if restart_in_progress["value"]:
                        continue
                    with health_lock:
                        any_alive = any(
                            v.get("alive", False) for v in health_state.values()
                        )
                        all_started = all(
                            v.get("pid") is not None for v in health_state.values()
                        )
                    if all_started and not any_alive:
                        break
            except KeyboardInterrupt:
                pass
    finally:
        live_holder["value"] = None
        keyboard.stop()
        outer_stop_event.set()
        session_stop_holder["value"].set()
        force = force_quit["value"]
        if force:
            console.print(Text("── force-killing services ──", style="bold red"))
        else:
            console.print(Text("── stopping services ──", style="dim"))
        for spec in reversed(started):
            _stop_any(spec.name, ports, force=force)
        for t in threads + log_threads:
            t.join(timeout=0.5 if force else 1.0)


# =============================================================================
# CLI
# =============================================================================


def _validate_services(selected: tuple[str, ...]) -> list[str]:
    if not selected:
        return list(ALL_SERVICES)
    unknown = [s for s in selected if s not in KNOWN_SERVICES]
    if unknown:
        raise click.BadParameter(
            f"Unknown service(s): {', '.join(unknown)}. "
            f"Choose from: {', '.join(KNOWN_SERVICES)}."
        )
    return [s for s in START_ORDER if s in selected]


def _services_for(
    services: tuple[str, ...], *, with_nats: bool, with_tracing: bool = False
) -> list[str]:
    """Services `abi dev up` starts. With NATS, dagster is left out unless asked
    for: a second engine would compete for the serving lease and for discovery,
    and module jobs replace its schedules. nats comes with an engine (api,
    dagster): a selection without one, such as nexus-web, needs no broker.
    With tracing, jaeger is added."""
    engine = not services or any(s in ("api", "dagster") for s in services)
    extra = (("nats",) if with_nats and engine else ()) + (
        ("jaeger",) if with_tracing else ()
    )
    if services:
        return _validate_services((*services, *extra))
    defaults = [s for s in ALL_SERVICES if not (with_nats and s == "dagster")]
    return _validate_services((*defaults, *extra))


def _services_to_stop(services: tuple[str, ...]) -> list[str]:
    """Everything (nats included) unless a selection is given, consumers first."""
    selected = _validate_services(services) if services else list(START_ORDER)
    return list(reversed(selected))


@click.group("dev")
def dev() -> None:
    """Run ABI services natively for development (no Docker)."""


@dev.command("up")
@click.option(
    "--service",
    "services",
    multiple=True,
    help=(
        "Limit to the given service(s) or dev module(s). Repeat the flag. "
        "Default in NATS mode: oxigraph, nats, api, nexus-web, then every "
        "`dev.modules` entry; in-process (legacy): oxigraph, api, dagster "
        "(legacy), nexus-web."
    ),
)
@click.option(
    "-d",
    "--detach",
    is_flag=True,
    default=False,
    help="Run in the background and return to the shell immediately.",
)
@click.option(
    "--log-level",
    "log_level",
    type=click.Choice(LOG_LEVELS, case_sensitive=False),
    default=None,
    help=(
        "LOG_LEVEL for the api and (legacy) dagster processes. "
        f"Default: $LOG_LEVEL, else {DEFAULT_LOG_LEVEL} "
        "(engine boot phases are logged at DEBUG)."
    ),
)
@click.option(
    "--with-nats/--without-nats",
    "with_nats",
    default=None,
    help=(
        "NATS mode: start nats first and give the api the project "
        "config plus a generated `nats:` overlay (discovery, monitoring, jobs), "
        "then the SDK modules of `dev.modules`; dagster is left out unless "
        "selected with --service. Needs `nats-server` on PATH. "
        "--without-nats (legacy, to be removed in the next major) runs the "
        "engine in-process, as before NATS, even when the project config has a "
        "`nats:` block, with dagster when the project installs the legacy "
        "naas-abi-core[dagster] extra. "
        "Default: NATS mode when the project config has a `nats:` block, "
        "in-process otherwise."
    ),
)
@click.option(
    "--with-tracing",
    "with_tracing",
    is_flag=True,
    default=False,
    help=(
        "Start a native Jaeger (`jaeger` v2 on PATH) and have the engine export "
        "OpenTelemetry spans to it; the System app's live traffic then reads them."
    ),
)
def dev_up(
    services: tuple[str, ...],
    detach: bool,
    log_level: str | None,
    with_nats: bool | None,
    with_tracing: bool,
) -> None:
    """Start the selected dev services.

    By default this stays in the foreground and streams interleaved logs from
    every started service until you hit Ctrl+C (which stops them cleanly).
    Pass `-d/--detach` to spawn them in the background instead.

    The api and dagster processes run at LOG_LEVEL=DEBUG so engine boot
    narrates itself; pass `--log-level INFO` (or lower) to quieten them.
    """
    if with_nats is None:
        # The project's own mode: NATS only when its config enables it.
        with_nats = _project_declares_nats()
    modules = _dev_modules(with_nats=with_nats)
    core, named_modules = _split_selection(services, modules)
    if services:
        # Only what was named, plus nats/jaeger when the mode asks for them.
        # Modules named alone join the running stack: no broker of their own.
        selected = (
            _services_for(core, with_nats=with_nats, with_tracing=with_tracing)
            if core
            else (["jaeger"] if with_tracing else [])
        )
        to_run = named_modules
    else:
        selected = _services_for((), with_nats=with_nats, with_tracing=with_tracing)
        to_run = list(modules) if with_nats else []
    if "dagster" in selected and _project_lacks_dagster():
        if "dagster" in core:
            raise click.ClickException(DAGSTER_MISSING)
        click.echo(f"{DAGSTER_MISSING} Starting without it.")
        selected.remove("dagster")
    if "nats" in selected:
        _nats_server_binary()  # before anything starts
    # --without-nats on a project whose config enables NATS: turn it off too.
    nats_off = not with_nats and _project_declares_nats()
    instance = _load_or_create_instance()
    ports: dict[str, int] = instance["ports"]
    _ensure_storage_layout()
    config_overlay: Path | None = None
    _ensure_project_nats_env()
    # A config that reads its platform administrator from .env (the ABI
    # repository's own): asked for once, kept there.
    config = _project_root() / "config.yaml"
    if config.exists() and f"secret.{ADMIN_ADDRESS_ENV}" in config.read_text():
        ensure_admin_email(_project_root() / ".env")
    # The built-in IdP, the default identity provider in NATS mode: its client
    # secret is generated into .env (the engine's config reads it from there),
    # and a project that names no provider gets it through the overlay.
    identity = _project_identity()
    builtin_idp = with_nats and wants_builtin_idp(identity)
    if builtin_idp:
        ensure_idp_client_secret(_project_root() / ".env")

    started: list[ServiceSpec] = []
    try:
        for name in selected:
            if (
                (with_nats or with_tracing or nats_off)
                and name in ("api", "dagster")
                and config_overlay is None
            ):
                # Written once nats/jaeger are up, with the ports they actually bound.
                env_path = _project_root() / ".env"
                config_overlay = _write_dev_overlay(
                    ports,
                    nats_passwords=ensure_nats_passwords(env_path)
                    if with_nats
                    else None,
                    callout_seed=ensure_nats_callout_seed(env_path)
                    if with_nats
                    else None,
                    tracing=with_tracing,
                    nats_off=nats_off,
                    identity=builtin_identity(
                        f"{_api_origin(ports)}/idp",
                        ensure_idp_client_secret(env_path),
                    )
                    if builtin_idp and not has_identity_providers(identity)
                    else None,
                )
            spec = _start_service(name, ports, log_level, selected, config_overlay)
            started.append(spec)
            if name == "nats":
                monitor = _nats_monitor_port(spec.port)
                click.echo("nats: waiting for readiness...")
                if not _wait_until_ready(monitor, max_wait=15.0, path="/healthz"):
                    raise click.ClickException(
                        "nats did not become ready in 15s; see `.abi/dev/logs/nats.log`."
                    )
            if name == "jaeger":
                click.echo("jaeger: waiting for readiness...")
                if not _wait_until_ready(spec.port, max_wait=30.0, path="/"):
                    raise click.ClickException(
                        "jaeger did not become ready in 30s; see `.abi/dev/logs/jaeger.log`. "
                        "If the log names the trace store (a Badger lock held by "
                        "another jaeger, or a store damaged by a kill), stop that "
                        "jaeger or delete `storage/jaeger/data` (the traces only), "
                        "not all of storage/ with `abi dev nuke`."
                    )
            # api & dagster connect to the oxigraph HTTP endpoint at engine
            # boot; block briefly until it answers so they don't race-crash.
            if name == "oxigraph" and any(n in selected for n in ("api", "dagster")):
                click.echo("oxigraph: waiting for readiness...")
                if not _wait_until_ready(spec.port, max_wait=15.0, path="/health"):
                    click.echo(
                        "⚠ oxigraph did not become ready in 15s — "
                        "downstream services may fail to start. "
                        "Check `.abi/dev/logs/oxigraph.log`.",
                        err=True,
                    )
        if to_run:
            overlay = _module_overlay(config_overlay)
            if "api" in selected:
                # Modules call kernel services from their first second.
                click.echo("api: waiting for readiness before the dev modules...")
                if not _wait_until_ready(
                    ports["api"], max_wait=MODULE_API_WAIT_SECONDS
                ):
                    click.echo(
                        "⚠ api not ready yet; starting the dev modules anyway "
                        "(they restart until it is).",
                        err=True,
                    )
            for name in to_run:
                started.append(_start_module(modules[name], overlay))
                ports[name] = 0
    except Exception:
        if started:
            click.echo(
                "Startup failed; stopping services that did come up...",
                err=True,
            )
            for spec in reversed(started):
                _stop_any(spec.name, ports)
        raise

    if config_overlay is not None:
        click.echo(f"Engine config + {config_overlay.relative_to(_project_root())}:")
        if with_nats:
            click.echo(
                f"  NATS mode (discovery project {_discovery_project()!r}, "
                f"monitoring http://{BROWSER_HOST}:{_nats_monitor_port(ports['nats'])})"
            )
        if nats_off:
            click.echo(
                "  in-process: the config's `nats:` block is off (--without-nats)"
            )
        if with_tracing:
            click.echo(f"  tracing to Jaeger: http://{BROWSER_HOST}:{ports['jaeger']}")

    if detach:
        click.echo()
        click.echo("ABI dev services:")
        for spec in started:
            click.echo(f"  {spec.name:<10} {_display_url(spec)}")
        click.echo()
        for line in _sign_in_hint(ports):
            click.echo(line)
        click.echo("Logs: `abi dev logs <service> -f`   Stop: `abi dev down`")
        return

    # Print the dev login one-liner before handing control to the live UI
    # so it survives in the terminal scrollback after the pinned panel
    # erases (on Ctrl+C / q).
    for line in _sign_in_hint(ports):
        Console().print(Text(line, style="dim"))

    _follow_until_interrupt(
        started,
        ports,
        log_level,
        # Only called to restart a module this run started (the `r` hotkey).
        start_module=lambda name: _start_module(
            modules[name], _module_overlay(config_overlay)
        ),
    )


@dev.command("code")
@click.option(
    "--email",
    default=None,
    help="The address the code was mailed to (default: the config's platform "
    "administrator); empty for anyone's.",
)
def dev_code(email: str | None) -> None:
    """Print the newest sign-in code the identity provider mailed (dev mail is a file)."""
    from naas_abi_cli.cli.dev_mail import latest_sign_in_code

    if email is None:
        email = _admin_address()

    directory = _project_root() / "storage" / "email"
    found = latest_sign_in_code(directory, email or None)
    if found is None:
        raise click.ClickException(
            f"No sign-in code in {directory}: ask the login page for one first "
            f"(sign in as {email or 'someone'})."
        )
    click.echo(found.code)
    click.echo(f"mailed to {found.to}: {found.subject}", err=True)


@dev.command("down")
@click.option(
    "--service",
    "services",
    multiple=True,
    help="Limit to the given service(s) or dev module(s). Default: stop all.",
)
def dev_down(services: tuple[str, ...]) -> None:
    """Stop the selected dev services (dev modules first)."""
    modules = _dev_modules(strict=False)
    core, named_modules = _split_selection(services, modules)
    if services:
        selected = _services_to_stop(core) if core else []
        module_names = named_modules
    else:
        selected = _services_to_stop(())
        module_names = list(modules)
    if not _instance_path().exists():
        click.echo("No dev instance allocated — nothing to stop.")
        return
    # _load_or_create_instance (not a raw json.loads) so an instance.json
    # from before "nats" existed gets it backfilled rather than KeyError-ing.
    instance = _load_or_create_instance()
    ports: dict[str, int] = instance["ports"]
    # Modules call the engine, so they go first; then consumers (api) before
    # their dependencies (nats, oxigraph).
    for name in reversed(module_names):
        _stop_module(name)
    for name in selected:
        _stop_service(name, ports[name])
    click.echo("Done.")


@dev.command("status")
def dev_status() -> None:
    """Show the current dev instance state."""
    if not _instance_path().exists():
        click.echo("No dev instance allocated yet. Run `abi dev up`.")
        return
    instance = _load_or_create_instance()
    click.echo(f"Project: {instance['project_root']}")
    click.echo(f"Offset:  {instance['offset']}")
    click.echo()
    click.echo(f"{'Service':<12} {'Port':<7} {'PID':<10} {'HTTP':<13} URL")
    for name in KNOWN_SERVICES:
        port = instance["ports"][name]
        spec = _service_spec(name, port)
        pid = _read_pid(spec)
        if pid is None:
            pid_status = "-"
        elif _pid_alive(pid):
            pid_status = f"{pid} (alive)"
        else:
            pid_status = f"{pid} (dead)"
        ready_port = _ready_probe_port(name, port)
        http = (
            "ready"
            if _http_ready(ready_port, path=SERVICE_READY_PATHS.get(name, "/"))
            else "down"
        )
        click.echo(
            f"{name:<12} {port:<7} {pid_status:<10} {http:<13} {_service_url(port)}"
        )
    modules = _dev_modules(strict=False)
    if modules:
        click.echo()
        click.echo(f"{'Dev module':<28} {'PID':<16} Command")
        for name, module in modules.items():
            pid = _read_pid(_module_spec(name))
            if pid is None:
                pid_status = "-"
            elif _pid_alive(pid):
                pid_status = f"{pid} (alive)"
            else:
                pid_status = f"{pid} (dead)"
            command = " ".join(["python -m", module.module, *module.args])
            click.echo(f"{name:<28} {pid_status:<16} {command}")


@dev.command("logs")
@click.argument("service", required=True)
@click.option("-f", "--follow", is_flag=True, default=False, help="Tail follow.")
@click.option(
    "-n",
    "--lines",
    type=int,
    default=100,
    show_default=True,
    help="Number of trailing lines to print.",
)
def dev_logs(service: str, follow: bool, lines: int) -> None:
    """Print (and optionally follow) a service's log file."""
    if not _instance_path().exists():
        click.echo("No dev instance allocated yet. Run `abi dev up`.")
        return
    # _load_or_create_instance (not a raw json.loads) so an instance.json
    # from before "nats" existed gets it backfilled rather than KeyError-ing.
    instance = _load_or_create_instance()
    if service in KNOWN_SERVICES:
        spec = _service_spec(service, instance["ports"][service])
    elif service in _dev_modules(strict=False):
        spec = _module_spec(service)
    else:
        raise click.BadParameter(
            f"Unknown service: {service}. "
            f"Choose from: {', '.join((*KNOWN_SERVICES, *_dev_modules(strict=False)))}.",
            param_hint="'SERVICE'",
        )
    log_file = _log_path(spec)
    if not log_file.exists():
        click.echo(f"No log file yet for {service}.")
        return

    if follow:
        os.execvp("tail", ["tail", "-n", str(lines), "-f", str(log_file)])
    else:
        os.execvp("tail", ["tail", "-n", str(lines), str(log_file)])


@dev.command("ports")
def dev_ports() -> None:
    """Print the ports allocated to this worktree."""
    instance = _load_or_create_instance()
    for name in KNOWN_SERVICES:
        click.echo(f"{name:<12} {instance['ports'][name]}")


# =============================================================================
# nuke — wipe all dev runtime state for this worktree
# =============================================================================

# What `abi dev nuke` removes. Paths are relative to project root.
_NUKE_TARGETS: tuple[str, ...] = (
    "storage",  # SQLite DBs, oxigraph store, vector store, kv, bus, email, traces
    ".dagster",  # Dagster home (run history, logs)
    ".abi/dev/logs",  # Per-session log files
)


def _running_services(ports: dict[str, int]) -> list[str]:
    """Names of services and dev modules with a live PID."""
    alive: list[str] = []
    for name in KNOWN_SERVICES:
        port = ports.get(name)
        if port is None:
            continue
        spec = _service_spec(name, port)
        pid = _read_pid(spec)
        if pid is not None and _pid_alive(pid):
            alive.append(name)
    for name in _dev_modules(strict=False):
        pid = _read_pid(_module_spec(name))
        if pid is not None and _pid_alive(pid):
            alive.append(name)
    return alive


# Commands that do not load the engine's configuration, or that start it
# themselves with their own overlay.
_NO_DEV_OVERLAY_COMMANDS = frozenset(
    {"dev", "stack", "start", "stop", "logs", "new", "init", "deploy", "docs"}
)


def use_running_dev_overlay(argv: list[str]) -> None:
    """Make a command that loads the engine reach the one `abi dev up` runs.

    `abi dev up` starts its own broker on an offset port and hands the API its
    URL through `.abi/dev/dev.overlay.yaml`; the config the other commands read
    names the Docker stack's broker (127.0.0.1:4222). While a dev service is
    alive, those commands read the overlay too, unless the caller set
    ABI_CONFIG_OVERLAY.
    """
    if os.environ.get(CONFIG_OVERLAY_ENV):
        return
    if argv and argv[0] in _NO_DEV_OVERLAY_COMMANDS:
        return
    from naas_abi_cli.cli.bootstrap import find_abi_project_root

    root = find_abi_project_root()
    if root is None:
        return
    overlay = root / DEV_DIR_NAME / DEV_OVERLAY_FILENAME
    if not overlay.is_file() or not (root / DEV_DIR_NAME / INSTANCE_FILENAME).is_file():
        return
    # The dev helpers read the project root from the working directory.
    invoked_from = Path.cwd()
    os.chdir(root)
    try:
        alive = _running_services(_load_or_create_instance()["ports"])
    except (ValueError, KeyError, OSError):
        return
    finally:
        os.chdir(invoked_from)
    if alive:
        os.environ[CONFIG_OVERLAY_ENV] = str(overlay)


@dev.command("nuke")
@click.option(
    "-y",
    "--yes",
    is_flag=True,
    default=False,
    help="Skip the confirmation prompt.",
)
@click.option(
    "--start",
    is_flag=True,
    default=False,
    help="After wiping, immediately `abi dev up` again.",
)
@click.option(
    "--reset-env",
    is_flag=True,
    default=False,
    help=(
        "Also remove the admin credential lines older versions wrote to .env "
        "(there is no password any more: the admin signs in with a mailed code)."
    ),
)
def dev_nuke(yes: bool, start: bool, reset_env: bool) -> None:
    """Wipe all persistent dev state for this worktree.

    Removes the SQLite databases (nexus, kv, bus, vector store), the
    oxigraph triple store, the Jaeger traces, Dagster's run history, and
    stale log files.
    Refuses to run while any managed service is alive — stop first with
    `abi dev down`.

    Preserved by default:
      • `.abi/dev/instance.json`   (so allocated ports stay stable)
      • `.env`                     (your secrets)
      • `node_modules`             (expensive to reinstall)
    """
    root = _project_root()

    # Refuse to wipe state out from under live processes.
    instance_file = _instance_path()
    if instance_file.exists():
        ports = json.loads(instance_file.read_text()).get("ports", {})
        alive = _running_services(ports)
        if alive:
            raise click.ClickException(
                f"Services still running: {', '.join(alive)}. "
                "Stop them first with `abi dev down`."
            )

    targets: list[Path] = []
    for rel in _NUKE_TARGETS:
        path = root / rel
        if path.exists():
            targets.append(path)

    env_admin_lines: list[str] = []
    env_path = root / ".env"
    if reset_env and env_path.exists():
        # Find any NEXUS_USER_*_{EMAIL,PASSWORD} lines and the comment we
        # appended by older `_ensure_default_admin_env` versions.
        kept: list[str] = []
        drop_marker = "# `abi dev` default admin credentials"
        dropping = False
        for raw in env_path.read_text().splitlines():
            stripped = raw.strip()
            if drop_marker in stripped:
                dropping = True
                env_admin_lines.append(raw)
                continue
            if dropping and stripped == "":
                # Blank line after the comment ends the block.
                dropping = False
                continue
            if dropping or re.match(
                r"NEXUS_USER_[A-Z0-9_]+_(EMAIL|PASSWORD)=", stripped
            ):
                env_admin_lines.append(raw)
                continue
            kept.append(raw)
        if env_admin_lines:
            # Stage but don't write yet — actual write below after confirm.
            pass
        else:
            env_path = None  # type: ignore[assignment]

    if not targets and not env_admin_lines:
        click.echo("Nothing to nuke — state is already clean.")
        if start:
            click.echo("Starting services...")
            ctx = click.get_current_context()
            ctx.invoke(dev_up, services=(), detach=False)
        return

    click.echo("About to remove:")
    for path in targets:
        click.echo(f"  - {path.relative_to(root)}")
    if env_admin_lines:
        click.echo(f"  - admin credential lines in {env_path.relative_to(root)}")
    click.echo()

    if not yes and not click.confirm("Continue?", default=False):
        click.echo("Aborted.")
        return

    for path in targets:
        shutil.rmtree(path, ignore_errors=True)
        click.echo(f"removed {path.relative_to(root)}")

    if env_admin_lines and env_path is not None:
        # Re-read kept (in case the file changed between scan and write).
        new_body = (
            "\n".join(
                line
                for line in env_path.read_text().splitlines()
                if line not in env_admin_lines
            ).rstrip()
            + "\n"
        )
        env_path.write_text(new_body)
        click.echo(f"removed admin credentials from {env_path.relative_to(root)}")

    click.echo("Done.")

    if start:
        click.echo()
        ctx = click.get_current_context()
        ctx.invoke(dev_up, services=(), detach=False)
