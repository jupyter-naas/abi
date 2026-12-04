"""The machine's own OpenShell gateway, in Docker.

With stock OpenShell 0.1.10 a sandbox cannot join a gateway on another host,
so each enrolled machine runs its own: the gateway image pinned by digest,
with the Docker driver (it needs the Docker socket; the sandboxes' supervisors
use the host network). The node starts it at ``up`` and talks to it over mTLS
on the loopback address only:

* the PKI is made once by the image's ``generate-certs`` into
  ``<state>/gateway/tls`` (mode 0600 files): a CA, the server's certificate
  (for ``127.0.0.1``, ``localhost`` and ``host.openshell.internal``), the
  node's client certificate and the key that signs the sandboxes' tokens;
* the configuration is ``<state>/gateway/gateway.toml``, mounted read-only
  at the same path (the Docker driver gives the CA's host path to each
  supervisor);
* the gateway's SQLite database (and the key that encrypts the provider
  credentials in it) is on a named volume, so sandboxes and providers stay
  across restarts of the node and of the gateway;
* telemetry is off (``OPENSHELL_TELEMETRY_ENABLED=false``, given to the
  supervisors too); the port is published on ``127.0.0.1`` only.

The gateway runs as root in its container: no folder of the image fits a
volume for another user, and the Docker socket it holds is root on the host
anyway. Names: ``<prefix>gateway`` (container), ``<prefix>gateway-state``
(volume), ``<prefix>sandbox`` (the sandboxes' namespace label); the prefix is
``abi-node-``, or ``ABI_NODE_DOCKER_PREFIX``.
"""

from __future__ import annotations

import json
import os
import re
import subprocess  # nosec B404 - the docker CLI, with fixed arguments
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from naas_abi_sdk.node.state import NodePaths, check_private, private_dir

# OpenShell 0.1.10, by digest (multi-arch indexes: amd64 and arm64).
GATEWAY_IMAGE = (
    "quay.io/ai-openshell/gateway@sha256:"
    "9ee945079d1f9b784d59232ba38e133b9b2797b821dc5cadb4abfccb51902f1d"
)
SUPERVISOR_IMAGE = (
    "quay.io/ai-openshell/supervisor@sha256:"
    "3bfb2f5a145a9e93495870682bf5fda242df76e0f3017a9279355e7606fbf3f2"
)
SANDBOX_RUNTIME_IMAGE = (
    "quay.io/ai-openshell/sandbox@sha256:"
    "32464032861d3efa30259099a6a9c5541f6b3a5b6bef4eb273d70a7e5d7e994d"
)
# Used only by a request that names no image: the node always names one.
DEFAULT_SANDBOX_IMAGE = (
    "nvcr.io/nvidia/base/ubuntu@sha256:"
    "8b39ffabffe34dbd03644f0d92e82587681bca5ced1cf762a9c9d6523e177b17"
)
DEFAULT_PORT = 17680
PREFIX_ENV = "ABI_NODE_DOCKER_PREFIX"
DEFAULT_PREFIX = "abi-node-"
LABEL_NODE = "abi.node"
LABEL_MACHINE = "abi.node.machine"
# Where the gateway keeps its state, in its container (the volume).
STATE_IN_CONTAINER = "/var/lib/abi-node"
SERVER_NAME = "127.0.0.1"
_PREFIX = re.compile(r"[a-z0-9][a-z0-9_.-]{0,40}")

HOST_NETWORKING_HELP = (
    "Docker Desktop's host networking is off. OpenShell's sandboxes use the "
    "host network. Turn it on: Docker Desktop > Settings > Resources > Network "
    "> 'Enable host networking' (Docker Desktop 4.34 or later), then Apply & "
    "restart, and run abi-node up again."
)
# Docker Desktop's settings on macOS, newest first.
DESKTOP_SETTINGS = (
    "Library/Group Containers/group.com.docker/settings-store.json",
    "Library/Group Containers/group.com.docker/settings.json",
)

Run = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]


class GatewayError(Exception):
    """The gateway cannot start, or Docker cannot run it (the message says why)."""


def _docker(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(  # nosec B603 B607 - docker, fixed arguments
            ["docker", *args], check=False, capture_output=True, text=True, timeout=600
        )
    except FileNotFoundError:
        raise GatewayError(
            "The docker command is not on PATH: install Docker (Docker Desktop on "
            "macOS) and start it"
        ) from None


def docker_prefix(environ: dict[str, str] | None = None) -> str:
    prefix = (os.environ if environ is None else environ).get(
        PREFIX_ENV
    ) or DEFAULT_PREFIX
    if not _PREFIX.fullmatch(prefix):
        raise GatewayError(f"{PREFIX_ENV} is lowercase letters, digits, '-', '_', '.'")
    return prefix


def host_networking_enabled(home: Path) -> bool | None:
    """Docker Desktop's "Enable host networking" (macOS): True, False, or None
    when its settings cannot be read."""
    for relative in DESKTOP_SETTINGS:
        path = home / relative
        try:
            settings = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        for key, value in settings.items():
            if key.lower() == "hostnetworkingenabled":
                return bool(value)
        return False  # a settings file without the key: never turned on
    return None


@dataclass
class LocalGateway:
    """The gateway of one machine (see the module docstring)."""

    paths: NodePaths
    machine_id: str
    port: int = DEFAULT_PORT
    prefix: str = field(default_factory=docker_prefix)
    run: Run = _docker
    platform: str = sys.platform
    home: Path = field(default_factory=Path.home)
    sleep: Callable[[float], None] = time.sleep

    @property
    def container(self) -> str:
        return f"{self.prefix}gateway"

    @property
    def volume(self) -> str:
        return f"{self.prefix}gateway-state"

    @property
    def sandbox_label(self) -> str:
        return f"{self.prefix}sandbox"

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.port}"

    @property
    def tls_dir(self) -> Path:
        return self.paths.gateway_dir / "tls"

    @property
    def config_file(self) -> Path:
        return self.paths.gateway_dir / "gateway.toml"

    def _docker(self, *args: str, check: bool = True) -> str:
        result = self.run(list(args))
        if check and result.returncode != 0:
            raise GatewayError(
                f"docker {args[0]} failed: {(result.stderr or result.stdout).strip()[:400]}"
            )
        return result.stdout.strip()

    # -- checks ---------------------------------------------------------------------

    def check_docker(self) -> str:
        """Docker's server version; a ``GatewayError`` when Docker does not answer."""
        result = self.run(["version", "--format", "{{.Server.Version}}"])
        if result.returncode != 0 or not result.stdout.strip():
            raise GatewayError(
                "Docker does not answer: start Docker (Docker Desktop on macOS). "
                + (result.stderr or "").strip()[:200]
            )
        return result.stdout.strip()

    def check_host_networking(self) -> str | None:
        """On macOS, stop when Docker Desktop's host networking is off; a
        warning (returned) when its settings cannot be read."""
        if self.platform != "darwin":
            return None
        if os.environ.get("ABI_NODE_SKIP_HOST_NETWORK_CHECK") == "1":
            return "Docker Desktop's host networking is not checked (ABI_NODE_SKIP_HOST_NETWORK_CHECK=1)"
        enabled = host_networking_enabled(self.home)
        if enabled is False:
            raise GatewayError(HOST_NETWORKING_HELP)
        if enabled is None:
            return (
                "Cannot read Docker Desktop's settings: check that 'Enable host "
                "networking' is on (Settings > Resources > Network)"
            )
        return None

    # -- the PKI and the configuration -------------------------------------------

    def ensure_tls(self) -> bool:
        """Make the PKI once (the image's ``generate-certs``). True when it
        was made now."""
        private_dir(self.paths.state_dir)
        private_dir(self.paths.gateway_dir)
        if (self.tls_dir / "ca.crt").exists() and (
            self.tls_dir / "client" / "tls.key"
        ).exists():
            self._check_tls_modes()
            return False
        folder = str(self.paths.gateway_dir)
        user = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "0:0"
        self._docker(
            "run",
            "--rm",
            "--label",
            f"{LABEL_NODE}=true",
            "-u",
            user,
            "-e",
            f"HOME={folder}",
            "-v",
            f"{folder}:{folder}",
            GATEWAY_IMAGE,
            "generate-certs",
            "--output-dir",
            str(self.tls_dir),
            "--server-san",
            "127.0.0.1",
            "--server-san",
            "localhost",
            "--server-san",
            "host.openshell.internal",
        )
        for path in [self.tls_dir, *self.tls_dir.rglob("*")]:
            os.chmod(path, 0o700 if path.is_dir() else 0o600)
        # generate-certs also copies the client bundle for OpenShell's CLI.
        cli_copy = self.paths.gateway_dir / ".config"
        if cli_copy.exists():
            import shutil

            shutil.rmtree(cli_copy, ignore_errors=True)
        self._check_tls_modes()
        return True

    def _check_tls_modes(self) -> None:
        for path in [self.tls_dir, *self.tls_dir.rglob("*")]:
            check_private(path)

    def tls_material(self) -> tuple[bytes, bytes, bytes]:
        """The CA, the node's client certificate and its key."""
        self._check_tls_modes()
        return (
            (self.tls_dir / "ca.crt").read_bytes(),
            (self.tls_dir / "client" / "tls.crt").read_bytes(),
            (self.tls_dir / "client" / "tls.key").read_bytes(),
        )

    def config_text(self) -> str:
        tls = self.tls_dir
        return f"""# Made by abi-node: the gateway of this machine. Do not edit.
[openshell]
version = 2

[openshell.gateway]
name = "abi-node"
bind_address = "0.0.0.0:{self.port}"
log_level = "info"
compute_driver = "docker"
guest_tls_ca = "{tls}/ca.crt"

[openshell.gateway.tls]
cert_path = "{tls}/server/tls.crt"
key_path = "{tls}/server/tls.key"
client_ca_path = "{tls}/ca.crt"

[openshell.gateway.gateway_jwt]
signing_key_path = "{tls}/jwt/signing.pem"
public_key_path = "{tls}/jwt/public.pem"
kid_path = "{tls}/jwt/kid"
gateway_id = "abi-node"

[openshell.gateway.mtls_auth]
enabled = true

[openshell.drivers.docker]
default_image = "{DEFAULT_SANDBOX_IMAGE}"
sandbox_runtime_image = "{SANDBOX_RUNTIME_IMAGE}"
supervisor_image = "{SUPERVISOR_IMAGE}"
image_pull_policy = "if_not_present"
sandbox_label = "{self.sandbox_label}"
app_armor_profile = "Unconfined"
"""

    def write_config(self) -> bool:
        """Write the configuration; True when it changed."""
        from naas_abi_sdk.node.state import read_private, write_private

        text = self.config_text().encode()
        if self.config_file.exists() and read_private(self.config_file) == text:
            return False
        write_private(self.config_file, text)
        return True

    # -- the container ------------------------------------------------------------

    def docker_socket(self) -> str:
        """The Docker socket to hand the gateway, as the Docker host sees it."""
        host = os.environ.get("DOCKER_HOST", "")
        if self.platform != "darwin" and host.startswith("unix://"):
            return host.removeprefix("unix://")
        return "/var/run/docker.sock"

    def running(self) -> bool:
        result = self.run(["inspect", "-f", "{{.State.Running}}", self.container])
        return result.returncode == 0 and result.stdout.strip() == "true"

    def exists(self) -> bool:
        return self.run(["inspect", "-f", "{{.Id}}", self.container]).returncode == 0

    def start(self) -> bool:
        """Start the gateway (made when missing). True when it was started now.
        A running gateway is started again when its TLS material or its
        configuration changed (the node's state folder was made again)."""
        changed = self.ensure_tls()
        changed = self.write_config() or changed
        if self.running() and not changed:
            return False
        if self.exists():
            self._docker("rm", "-f", self.container)
        if self.run(["volume", "inspect", self.volume]).returncode != 0:
            self._docker(
                "volume",
                "create",
                "--label",
                f"{LABEL_NODE}=true",
                "--label",
                f"{LABEL_MACHINE}={self.machine_id}",
                self.volume,
            )
        folder = str(self.paths.gateway_dir)
        self._docker(
            "run",
            "-d",
            "--name",
            self.container,
            "--label",
            f"{LABEL_NODE}=true",
            "--label",
            f"{LABEL_MACHINE}={self.machine_id}",
            "-u",
            "0:0",
            "-p",
            f"127.0.0.1:{self.port}:{self.port}",
            "-v",
            f"{self.docker_socket()}:/var/run/docker.sock",
            "-v",
            f"{folder}:{folder}:ro",
            "-v",
            f"{self.volume}:{STATE_IN_CONTAINER}",
            "-e",
            f"HOME={STATE_IN_CONTAINER}",
            "-e",
            f"XDG_STATE_HOME={STATE_IN_CONTAINER}/state",
            "-e",
            "OPENSHELL_TELEMETRY_ENABLED=false",
            GATEWAY_IMAGE,
            "--config",
            str(self.config_file),
        )
        return True

    def logs(self, lines: int = 40) -> str:
        result = self.run(["logs", "--tail", str(lines), self.container])
        return ((result.stdout or "") + (result.stderr or "")).strip()

    def stop(self) -> bool:
        """Stop and remove the container (the volume stays). True when one was there."""
        if not self.exists():
            return False
        self._docker("rm", "-f", self.container)
        return True

    def remove(self, used: Sequence[str] = ()) -> str:
        """The container, its volume, every container and volume of its
        sandboxes that the gateway left, and the images they ran, the
        gateway's and ``used`` (an image that another container uses
        stays). Returns what went."""
        namespace = f"label=openshell.ai/sandbox-namespace={self.sandbox_label}"
        left = self._docker("ps", "-aq", "--filter", namespace, check=False).split()
        images = {GATEWAY_IMAGE, SUPERVISOR_IMAGE, SANDBOX_RUNTIME_IMAGE, *used}
        if left:
            used = self._docker("inspect", "-f", "{{.Image}}", *left, check=False)
            images.update(line for line in used.split() if line)
        self.stop()
        if left:
            self._docker("rm", "-f", *left, check=False)
        volumes = self._docker(
            "volume", "ls", "-q", "--filter", namespace, check=False
        ).split()
        if self.run(["volume", "inspect", self.volume]).returncode == 0:
            volumes.append(self.volume)
        if volumes:
            self._docker("volume", "rm", "-f", *volumes)
        gone = [i for i in sorted(images) if self.run(["rmi", i]).returncode == 0]
        return (
            f"{len(left)} sandbox container(s), {len(volumes)} volume(s), "
            f"{len(gone)} image(s)"
        )
