"""OpenShell sandboxes for ``coding_environment`` (adapter key ``openshell``).

Each environment is one OpenShell sandbox, from an image pinned by digest, in
the OpenShell workspace of its ABI workspace. ABI writes the sandbox's whole
policy: files read-write on ``/sandbox`` and ``/tmp`` only, no network except
the configured allow-list, the forge for ``git``, and the endpoints of the
providers attached to it. A credential reaches a sandbox as an OpenShell
provider: its processes see a placeholder (``openshell:resolve:env:...``) that
the sandbox proxy replaces on the way out, at the provider's endpoints only.

The adapter talks gRPC to the gateway through the ``openshell`` package (the
``openshell`` extra of ``naas-abi-core``, pinned exactly: its stubs are the
private module ``openshell._proto``), imported on first use. Its identity is
one mTLS client certificate; the CA, the certificate and the key are secrets,
read by name from the secret service (``use_secrets``) and never kept in the
configuration. Ownership and lists are read from the gateway (labels and
annotations), so another process or a restart finds them.

See ``coding_environment/AGENTS.md``, "OpenShell sandboxes".
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from naas_abi_core import logger
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    DEFAULT_PROCESS_ENVIRONMENT,
    PHASE_ERROR,
    PHASE_PROVISIONING,
    PHASE_RUNNING,
    PHASE_STOPPED,
    AccessDeniedError,
    CodingEnvironmentError,
    CredentialGrant,
    InvalidRequestError,
    ISandboxAdapter,
    ProcessOutput,
    ProvisionFailedError,
    ProvisionTimeoutError,
    SandboxProcess,
    SandboxRequest,
    TemplateNotFoundError,
    WorkspaceAccess,
    WorkspaceNameConflictError,
    WorkspaceNotFoundError,
    WorkspaceStatus,
    WorkspaceTemplate,
    env_name_ok,
)
from naas_abi_core.services.secret.SecretPorts import SECRET_KEY_PATTERN

PROFILES_DIR = Path(__file__).with_name("openshell_profiles")

#: Provider profile of the forge's git credential, and the variable that holds
#: its placeholder in the sandbox.
GIT_PROFILE = "abi-forgejo-git"
GIT_TOKEN_ENV = "ABI_GIT_TOKEN"
#: Every process that ``open_process`` starts, and its children, carry this
#: variable with a value of their own: its wrapper finds them by it.
PROCESS_MARKER_ENV = "ABI_PROCESS_ID"
SANDBOX_HOME = "/sandbox"

# Labels select (their values are label-safe, or a hash); annotations keep
# the raw ABI values.
LABEL_MANAGED = "abi.managed"
LABEL_ORG = "abi.org"
LABEL_WORKSPACE = "abi.workspace"
LABEL_OWNER = "abi.owner"
LABEL_ENVIRONMENT = "abi.environment"
LABEL_SANDBOX = "abi.sandbox"
LABEL_KIND = "abi.kind"
ANNOTATION_OWNER = "abi.owner"
ANNOTATION_ORG = "abi.org"
ANNOTATION_WORKSPACE = "abi.workspace"
ANNOTATION_ENVIRONMENT = "abi.environment"
ANNOTATION_TEMPLATE = "abi.template"
ANNOTATION_REPOSITORY = "abi.repository"
ANNOTATION_GIT_TOKEN = "abi.git-token"
ANNOTATION_SECRET = "abi.secret"
ANNOTATION_PROFILE = "abi.profile"
ANNOTATION_ENV_VAR = "abi.env-var"

_DIGEST_REF = re.compile(r"[^\s@]+@sha256:[0-9a-f]{64}")
# OpenShell names a workspace, a sandbox and a provider with a DNS label of
# at most 19 characters.
_SHORT_NAME = re.compile(r"[a-z][a-z0-9]{18}")
_LABEL_VALUE = re.compile(r"[A-Za-z0-9]([A-Za-z0-9._-]{0,61}[A-Za-z0-9])?")
_HOST = re.compile(r"[A-Za-z0-9.-]{1,253}")
_GIT_USER = re.compile(r"[A-Za-z0-9._-]{1,64}")

# Every process runs under this wrapper, in the same exec: a process of one
# exec cannot read the environment of another exec's processes (it can signal
# them). The wrapper marks the command and its children with
# ABI_PROCESS_ID=<marker> and kills every marked process when the command
# ends, and on TERM, HUP or INT. A child that left the process group (setsid)
# carries the mark too. When the stream is lost, the gateway kills the
# wrapper's process group with no warning: a guardian in a session of its own,
# started by the wrapper (so it may read the marks), waits for the wrapper to
# end and then kills what is left. The pid file lets another exec send the
# wrapper TERM (kill).
_REAP = r"""reap() {
  for d in /proc/[0-9]*; do
    p=${d#/proc/}
    [ "$p" = "$$" ] && continue
    if tr '\0' '\n' < "$d/environ" | grep -qxF "ABI_PROCESS_ID=$marker"; then
      kill -KILL "$p"
    fi
  done 2>/dev/null
  rm -f "/tmp/.abi-process-$marker"
}
"""
_GUARD_SCRIPT = (
    r"""marker=$1; wrapper=$2
trap '' HUP INT TERM
"""
    + _REAP
    + r"""while kill -0 "$wrapper" 2>/dev/null; do sleep 1; done
reap
"""
)
_RUN_SCRIPT = (
    r"""marker=$1; guard=$2; shift 2
"""
    + _REAP
    + r"""trap 'reap; exit 143' TERM HUP INT
echo "$$" > "/tmp/.abi-process-$marker"
if command -v setsid >/dev/null 2>&1; then
  setsid sh -c "$guard" abi-guard "$marker" "$$" </dev/null >/dev/null 2>&1 &
else
  sh -c "$guard" abi-guard "$marker" "$$" </dev/null >/dev/null 2>&1 &
fi
exec 3<&0
ABI_PROCESS_ID=$marker "$@" <&3 &
child=$!
exec 3<&-
wait "$child"
code=$?
reap
exit "$code"
"""
)

# Sends TERM to the wrapper of one process (its marker is $1).
_STOP_SCRIPT = r"""p=$(cat "/tmp/.abi-process-$1" 2>/dev/null) && kill -TERM "$p" 2>/dev/null
exit 0
"""

# Clone with the git credential's placeholder: a credential helper gives it
# as the password; git never has the token, and no file holds the token or
# its placeholder.
_CLONE_SCRIPT = r"""set -e
git config --global "credential.$1.helper" "$2"
git config --global "credential.$1.useHttpPath" false
# A link that stays silent for a minute fails the clone.
git -c http.lowSpeedLimit=1 -c http.lowSpeedTime=60 clone --quiet -- "$3" "$4"
"""

_PHASES = {
    "SANDBOX_PHASE_READY": PHASE_RUNNING,
    "SANDBOX_PHASE_ERROR": PHASE_ERROR,
    "SANDBOX_PHASE_STOPPING": "stopping",
    "SANDBOX_PHASE_STOPPED": PHASE_STOPPED,
    "SANDBOX_PHASE_SUSPENDING": "stopping",
    "SANDBOX_PHASE_SUSPENDED": PHASE_STOPPED,
    "SANDBOX_PHASE_COMPLETED": PHASE_STOPPED,
    "SANDBOX_PHASE_DELETING": "deleting",
}


def _openshell() -> tuple[Any, Any, Any, Any, Any]:
    """``grpc`` and the OpenShell stubs, imported on first use."""
    try:
        import grpc
        from openshell._proto import (
            datamodel_pb2,
            openshell_pb2,
            openshell_pb2_grpc,
            sandbox_pb2,
        )
    except ImportError as exc:  # pragma: no cover - depends on the install
        raise CodingEnvironmentError(
            "The openshell adapter needs the openshell extra: "
            "pip install 'naas-abi-core[openshell]'"
        ) from exc
    return grpc, openshell_pb2, openshell_pb2_grpc, datamodel_pb2, sandbox_pb2


def _short(prefix: str, *parts: str) -> str:
    """A stable OpenShell name of 19 characters for ``parts``."""
    digest = hashlib.sha256("\x1f".join(parts).encode()).hexdigest()
    return prefix + digest[:18]


def _random_name(prefix: str) -> str:
    return prefix + secrets.token_hex(9)


def _label(value: str) -> str:
    """``value`` as a label value: itself when it is label-safe, else a hash
    (the annotation keeps the value)."""
    if value and _LABEL_VALUE.fullmatch(value):
        return value
    return "h" + hashlib.sha256(value.encode()).hexdigest()[:40]


def image_reference_ok(image: object) -> bool:
    """An image reference pinned by digest: ``<name>@sha256:<64 hex>``."""
    return isinstance(image, str) and bool(_DIGEST_REF.fullmatch(image))


@dataclass(frozen=True)
class OpenShellTemplate:
    """A template: an image of ABI's sandboxes, pinned by digest."""

    id: str
    image: str
    name: str = ""


@dataclass(frozen=True)
class OpenShellEgressRule:
    """One host of the allow-list, for the binaries named (absolute paths)."""

    host: str
    port: int = 443
    binaries: tuple[str, ...] = ()
    protocol: str = "rest"  # rest (inspected HTTP) or tcp
    access: str = "read-write"  # read-only, read-write or full (rest only)
    name: str = ""


def _templates(
    items: Sequence[OpenShellTemplate | Mapping[str, Any]],
) -> dict[str, OpenShellTemplate]:
    found: dict[str, OpenShellTemplate] = {}
    for item in items:
        template = (
            item
            if isinstance(item, OpenShellTemplate)
            else OpenShellTemplate(
                id=str(item["id"]),
                image=str(item["image"]),
                name=str(item.get("name") or ""),
            )
        )
        if not image_reference_ok(template.image):
            raise InvalidRequestError(
                f"Template {template.id}: the image must be pinned by digest "
                "(<name>@sha256:<digest>)"
            )
        found[template.id] = template
    if not found:
        raise InvalidRequestError("The openshell adapter needs at least one template")
    return found


def _egress(
    items: Sequence[OpenShellEgressRule | Mapping[str, Any]],
) -> list[OpenShellEgressRule]:
    rules = []
    for item in items:
        rule = (
            item
            if isinstance(item, OpenShellEgressRule)
            else OpenShellEgressRule(
                host=str(item["host"]),
                port=int(item.get("port", 443)),
                binaries=tuple(str(b) for b in item.get("binaries") or ()),
                protocol=str(item.get("protocol") or "rest"),
                access=str(item.get("access") or "read-write"),
                name=str(item.get("name") or ""),
            )
        )
        if not _HOST.fullmatch(rule.host) or not 0 < rule.port < 65536:
            raise InvalidRequestError(
                f"Egress rule: bad host or port {rule.host}:{rule.port}"
            )
        if not rule.binaries or not all(b.startswith("/") for b in rule.binaries):
            raise InvalidRequestError(
                f"Egress rule {rule.host}: name the binaries by absolute path"
            )
        if rule.protocol not in ("rest", "tcp") or rule.access not in (
            "read-only",
            "read-write",
            "full",
        ):
            raise InvalidRequestError(
                f"Egress rule {rule.host}: bad protocol or access"
            )
        rules.append(rule)
    return rules


def _git_target(git_url: str | None) -> tuple[str, int, str] | None:
    """The forge's host, port and base URL (``scheme://host[:port]``)."""
    if not git_url:
        return None
    parts = urlsplit(git_url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise InvalidRequestError("git_url is http(s)://host[:port]")
    if parts.username or parts.password:
        raise InvalidRequestError("git_url holds no credential")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise InvalidRequestError(
            "git_url is the forge's root (http(s)://host[:port]): a forge on a "
            "sub-path is not supported"
        )
    port = parts.port or (443 if parts.scheme == "https" else 80)
    base = f"{parts.scheme}://{parts.hostname}" + (
        f":{parts.port}" if parts.port else ""
    )
    return parts.hostname, port, base


def load_profiles(
    git: tuple[str, int, str] | None, directory: Path = PROFILES_DIR
) -> list[dict[str, Any]]:
    """ABI's provider profiles (YAML), the forge's with its host and port. The
    forge's profile is left out without a forge."""
    profiles = []
    for path in sorted(directory.glob("*.yaml")):
        text = path.read_text()
        if "${GIT_HOST}" in text:
            if git is None:
                continue
            text = text.replace("${GIT_HOST}", git[0]).replace(
                "${GIT_PORT}", str(git[1])
            )
        profiles.append(yaml.safe_load(text))
    return profiles


def profile_message(pb: Any, spb: Any, data: Mapping[str, Any]) -> Any:
    """A provider profile (the YAML form of OpenShell's CLI) as its proto."""
    credentials = [
        pb.ProviderProfileCredential(
            name=c["name"],
            description=c.get("description", ""),
            env_vars=list(c.get("env_vars") or ()),
            required=bool(c.get("required", False)),
            auth_style=c.get("auth_style", ""),
            header_name=c.get("header_name", ""),
            query_param=c.get("query_param", ""),
        )
        for c in data.get("credentials") or ()
    ]
    return pb.ProviderProfile(
        id=data["id"],
        display_name=data.get("display_name", ""),
        description=data.get("description", ""),
        category=pb.ProviderProfileCategory.Value(
            "PROVIDER_PROFILE_CATEGORY_" + str(data.get("category", "other")).upper()
        ),
        credentials=credentials,
        endpoints=[endpoint_message(spb, e) for e in data.get("endpoints") or ()],
        binaries=[spb.NetworkBinary(path=b) for b in data.get("binaries") or ()],
        inference_capable=bool(data.get("inference_capable", False)),
        discovery=pb.ProviderProfileDiscovery(
            credentials=list((data.get("discovery") or {}).get("credentials") or ())
        ),
    )


def endpoint_message(spb: Any, data: Mapping[str, Any]) -> Any:
    endpoint = spb.NetworkEndpoint(
        host=str(data["host"]),
        port=int(data.get("port", 443)),
        protocol=str(data.get("protocol", "")),
        path=str(data.get("path", "")),
    )
    if data.get("access"):
        endpoint.access = spb.NetworkAccessPreset.Value(
            "NETWORK_ACCESS_PRESET_" + str(data["access"]).upper().replace("-", "_")
        )
    if data.get("enforcement"):
        endpoint.enforcement = spb.NetworkEnforcementMode.Value(
            "NETWORK_ENFORCEMENT_MODE_" + str(data["enforcement"]).upper()
        )
    for rule in data.get("rules") or ():
        allow = rule["allow"]
        endpoint.rules.append(
            spb.L7Rule(
                allow=spb.L7Allow(method=allow["method"], path=allow.get("path", ""))
            )
        )
    return endpoint


@dataclass
class _Workspaces:
    """The OpenShell workspaces this process made ready (created, joined,
    profiles imported). A cache only: each step is safe to repeat."""

    ready: set[str] = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock)


class OpenShellAdapter(ISandboxAdapter):
    """Coding environments as OpenShell sandboxes (see the module docstring)."""

    def __init__(
        self,
        *,
        gateway: str,
        ca_cert_secret: str,
        client_cert_secret: str,
        client_key_secret: str,
        templates: Sequence[OpenShellTemplate | Mapping[str, Any]],
        egress: Sequence[OpenShellEgressRule | Mapping[str, Any]] = (),
        git_url: str | None = None,
        server_name: str | None = None,
        ready_timeout_seconds: float = 120.0,
        timeout_seconds: float = 30.0,
        clone_timeout_seconds: float = 600.0,
        secret_reader: Callable[[str], str | None] | None = None,
        channel_factory: Callable[[], Any] | None = None,
        aio_channel_factory: Callable[[], Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        for key in (ca_cert_secret, client_cert_secret, client_key_secret):
            if not SECRET_KEY_PATTERN.fullmatch(key):
                raise InvalidRequestError(
                    "The gateway's TLS material is named by secret keys, never given"
                )
        self._gateway = gateway
        self._tls_keys = (ca_cert_secret, client_cert_secret, client_key_secret)
        self._server_name = server_name
        self._templates = _templates(templates)
        self._egress = _egress(egress)
        self._git = _git_target(git_url)
        self._ready_timeout = ready_timeout_seconds
        self._timeout = timeout_seconds
        self._clone_timeout = clone_timeout_seconds
        self._secret_reader = secret_reader
        self._channel_factory = channel_factory
        self._aio_channel_factory = aio_channel_factory
        self._sleep = sleep
        self._channel: Any = None
        self._tls: Any = None
        self._channel_lock = threading.RLock()
        self._identity: Any = None
        self._workspaces = _Workspaces()
        self._profiles = load_profiles(self._git)

    # -- connection -------------------------------------------------------------

    def use_secrets(self, reader: Callable[[str], str | None]) -> None:
        """Where the gateway's TLS material is read, by its keys (the engine
        wires the secret service)."""
        self._secret_reader = reader

    def _pem(self, key: str) -> bytes:
        if self._secret_reader is None:
            raise CodingEnvironmentError(
                "The openshell adapter has no secret service for its TLS material"
            )
        value = self._secret_reader(key)
        if not value:
            raise CodingEnvironmentError(f"Secret {key} is missing")
        text = value.strip()
        if not text.startswith("-----BEGIN"):
            # A .env line holds one line: base64 of the PEM.
            try:
                text = base64.b64decode(text, validate=True).decode().strip()
            except ValueError:
                text = ""
            if not text.startswith("-----BEGIN"):
                raise CodingEnvironmentError(
                    f"Secret {key} is not PEM or base64 of PEM"
                )
        return text.encode()

    def _credentials(self) -> Any:
        """The channel credentials, read from the secrets once per adapter (a
        new certificate needs a restart of the engine)."""
        with self._channel_lock:
            if self._tls is None:
                grpc = _openshell()[0]
                ca, cert, key = (self._pem(name) for name in self._tls_keys)
                self._tls = grpc.ssl_channel_credentials(
                    root_certificates=ca, private_key=key, certificate_chain=cert
                )
            return self._tls

    def _options(self) -> list[tuple[str, str]]:
        if self._server_name:
            return [("grpc.ssl_target_name_override", self._server_name)]
        return []

    def _stub(self) -> Any:
        grpc, _pb, pb_grpc, _d, _s = _openshell()
        with self._channel_lock:
            if self._channel is None:
                self._channel = (
                    self._channel_factory()
                    if self._channel_factory is not None
                    else grpc.secure_channel(
                        self._gateway, self._credentials(), options=self._options()
                    )
                )
            return pb_grpc.OpenShellStub(self._channel)

    def _aio_channel(self) -> Any:
        """A channel of the running event loop (an aio channel is bound to it)."""
        grpc = _openshell()[0]
        if self._aio_channel_factory is not None:
            return self._aio_channel_factory()
        return grpc.aio.secure_channel(
            self._gateway, self._credentials(), options=self._options()
        )

    def close(self) -> None:
        with self._channel_lock:
            if self._channel is not None:
                self._channel.close()
                self._channel = None

    def _rpc(self, method: str, request: Any, *, scrub: str | None = None) -> Any:
        """One unary call, its gRPC error as a port error. ``scrub`` is a value
        that must not appear in the error."""
        grpc = _openshell()[0]
        try:
            return getattr(self._stub(), method)(request, timeout=self._timeout)
        except grpc.RpcError as exc:
            raise _port_error(method, exc, scrub) from None

    @staticmethod
    def _selector(workspace: str) -> Any:
        return _openshell()[3].WorkspaceSelector(workspace=workspace)

    # -- OpenShell workspaces -------------------------------------------------------

    def _own_identity(self) -> Any:
        """The gateway's view of the adapter's identity (``GetCurrentUser``)."""
        if self._identity is None:
            pb = _openshell()[1]
            self._identity = self._rpc("GetCurrentUser", pb.GetCurrentUserRequest())
        return self._identity

    def _is_operator(self) -> bool:
        """An mTLS operator (a certificate with ``OU=operator``, on a gateway
        with ``operator_enabled``): an admin of every workspace."""
        me = self._own_identity()
        return me.identity_provider == "mtls" and "operator" in me.roles

    def _ensure_workspace(self, organization: str, workspace: str) -> str:
        """The OpenShell workspace of an ABI workspace: made, with the adapter's
        identity as its admin (unless it is an operator), and ABI's provider
        profiles in it."""
        name = _short("w", organization, workspace)
        with self._workspaces.lock:
            if name in self._workspaces.ready:
                return name
        pb = _openshell()[1]
        try:
            self._rpc(
                "CreateWorkspace",
                pb.CreateWorkspaceRequest(
                    name=name,
                    labels={
                        LABEL_MANAGED: "true",
                        LABEL_ORG: _label(organization or "-"),
                        LABEL_WORKSPACE: _label(workspace or "-"),
                    },
                ),
            )
        except WorkspaceNameConflictError:
            pass  # made before, by this process or another
        # An operator (a gateway with OIDC) is an admin of every workspace and
        # gets no membership: a membership names only a subject, which an OIDC
        # token with the same ``sub`` would then hold. Another mTLS client (a
        # gateway without OIDC) is added as the workspace's admin.
        if not self._is_operator():
            try:
                self._rpc(
                    "AddWorkspaceMember",
                    pb.AddWorkspaceMemberRequest(
                        workspace_scope=self._selector(name),
                        principal_subject=self._own_identity().subject,
                        role=pb.WorkspaceRole.Value("WORKSPACE_ROLE_ADMIN"),
                    ),
                )
            except WorkspaceNameConflictError:
                pass  # a member already
        self._import_profiles(name)
        with self._workspaces.lock:
            self._workspaces.ready.add(name)
        return name

    def _import_profiles(self, workspace: str) -> None:
        pb, spb = _openshell()[1], _openshell()[4]
        for data in self._profiles:
            profile = profile_message(pb, spb, data)
            answer = self._rpc(
                "ImportProviderProfiles",
                pb.ImportProviderProfilesRequest(
                    workspace_scope=self._selector(workspace),
                    profiles=[
                        pb.ProviderProfileImportItem(profile=profile, source="abi")
                    ],
                ),
            )
            errors = [d for d in answer.diagnostics if d.severity == "error"]
            if not errors:
                continue
            if all("already exists" in d.message for d in errors):
                self._rpc(
                    "UpdateProviderProfiles",
                    pb.UpdateProviderProfilesRequest(
                        workspace_scope=self._selector(workspace),
                        profile=pb.ProviderProfileImportItem(
                            profile=profile, source="abi"
                        ),
                        id=profile.id,
                    ),
                )
                continue
            raise CodingEnvironmentError(
                f"Provider profile {profile.id} refused: "
                + "; ".join(f"{d.field}: {d.message}" for d in errors)
            )

    def _managed_workspaces(self) -> list[str]:
        pb = _openshell()[1]
        names: list[str] = []
        token = ""
        while True:
            page = self._rpc(
                "ListWorkspaces",
                pb.ListWorkspacesRequest(
                    page_size=100,
                    page_token=token,
                    label_selector=f"{LABEL_MANAGED}=true",
                ),
            )
            names.extend(w.metadata.name for w in page.workspaces)
            token = page.next_page_token
            if not token:
                return names

    # -- names ---------------------------------------------------------------------

    @staticmethod
    def _parse(workspace_id: str) -> tuple[str, str]:
        """An environment id: ``<OpenShell workspace>.<sandbox>``."""
        parts = workspace_id.split(".") if isinstance(workspace_id, str) else []
        if len(parts) != 2 or not all(_SHORT_NAME.fullmatch(p) for p in parts):
            raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found")
        return parts[0], parts[1]

    def _image(self, template_id: str) -> str:
        template = self._templates.get(template_id)
        if template is None:
            raise TemplateNotFoundError(f"Template {template_id} not found")
        if not image_reference_ok(template.image):  # checked at start too
            raise InvalidRequestError("A template's image must be pinned by digest")
        return template.image

    # -- the sandbox policy ------------------------------------------------------------

    def policy(self) -> Any:
        """The whole policy of a new sandbox: files read-write on /sandbox and
        /tmp, no network but the allow-list and the forge for git. The
        attached providers add their own endpoints for their binaries."""
        spb = _openshell()[4]
        rules: dict[str, Any] = {}
        for index, rule in enumerate(self._egress):
            name = rule.name or f"abi_egress_{index}"
            endpoint = spb.NetworkEndpoint(
                host=rule.host, port=rule.port, protocol=rule.protocol
            )
            if rule.protocol == "rest":
                endpoint.access = spb.NetworkAccessPreset.Value(
                    "NETWORK_ACCESS_PRESET_" + rule.access.upper().replace("-", "_")
                )
                endpoint.enforcement = spb.NetworkEnforcementMode.Value(
                    "NETWORK_ENFORCEMENT_MODE_ENFORCE"
                )
            rules[name] = spb.NetworkPolicyRule(
                name=name,
                endpoints=[endpoint],
                binaries=[spb.NetworkBinary(path=b) for b in rule.binaries],
            )
        if self._git is not None:
            host, port, _base = self._git
            rules["abi_git"] = spb.NetworkPolicyRule(
                name="abi_git",
                endpoints=[
                    spb.NetworkEndpoint(
                        host=host,
                        port=port,
                        protocol="rest",
                        access=spb.NetworkAccessPreset.Value(
                            "NETWORK_ACCESS_PRESET_READ_WRITE"
                        ),
                        enforcement=spb.NetworkEnforcementMode.Value(
                            "NETWORK_ENFORCEMENT_MODE_ENFORCE"
                        ),
                    )
                ],
                binaries=[spb.NetworkBinary(path="/usr/bin/git")],
            )
        return spb.SandboxPolicy(
            version=1,
            filesystem=spb.FilesystemPolicy(
                include_workdir=True,
                read_only=[
                    "/bin",
                    "/usr",
                    "/lib",
                    "/proc",
                    "/dev/urandom",
                    "/etc",
                    "/var/log",
                ],
                # Paths in the sandbox, not on the host.
                read_write=[SANDBOX_HOME, "/tmp", "/dev/null"],  # nosec B108
            ),
            landlock=spb.LandlockPolicy(compatibility="best_effort"),
            network_policies=rules,
        )

    # -- the port: users and templates ------------------------------------------------

    def ensure_user(
        self,
        *,
        external_id: str,
        email: str,
        username: str,
        vouched_email: bool = False,
    ) -> str:
        # No accounts in the sandbox backend: a sandbox carries its owner's
        # principal id in its labels.
        if not external_id:
            raise AccessDeniedError("A sandbox owner is a principal")
        return external_id

    def find_user(self, *, external_id: str) -> str | None:
        return external_id or None

    def list_templates(self) -> list[WorkspaceTemplate]:
        return [
            WorkspaceTemplate(id=t.id, name=t.name or t.id, active_version_id=t.image)
            for t in self._templates.values()
        ]

    # -- the port: lifecycle -------------------------------------------------------------

    def provision(
        self,
        *,
        user_id: str,
        template_id: str,
        name: str,
        params: dict[str, str] | None = None,
    ) -> WorkspaceStatus:
        """A sandbox at the platform (no ABI workspace), with no clone; the
        service calls ``provision_sandbox`` with the call's placement."""
        return self.provision_sandbox(
            SandboxRequest(
                owner=user_id,
                organization="",
                workspace="",
                template_id=template_id,
                name=name,
            )
        )

    def provision_sandbox(self, request: SandboxRequest) -> WorkspaceStatus:
        pb, d = _openshell()[1], _openshell()[3]
        image = self._image(request.template_id)
        if not request.owner:
            raise AccessDeniedError("A sandbox has an owner")
        if request.repository is not None and (
            request.git is None or self._git is None
        ):
            raise InvalidRequestError(
                "Cloning needs the forge (git_url) and a git token"
            )
        if request.git is not None and not _GIT_USER.fullmatch(request.git.username):
            raise InvalidRequestError("Bad git user name")
        workspace = self._ensure_workspace(request.organization, request.workspace)
        sandbox = _short(
            "e", request.organization, request.workspace, request.owner, request.name
        )
        if self._sandbox(workspace, sandbox) is not None:
            raise WorkspaceNameConflictError(
                f"Workspace '{request.name}' already exists"
            )
        labels = {
            LABEL_MANAGED: "true",
            LABEL_ORG: _label(request.organization or "-"),
            LABEL_WORKSPACE: _label(request.workspace or "-"),
            LABEL_OWNER: _label(request.owner),
            LABEL_ENVIRONMENT: _label(request.name),
        }
        annotations = {
            ANNOTATION_OWNER: request.owner,
            ANNOTATION_ORG: request.organization,
            ANNOTATION_WORKSPACE: request.workspace,
            ANNOTATION_ENVIRONMENT: request.name,
            ANNOTATION_TEMPLATE: request.template_id,
        }
        if request.repository:
            annotations[ANNOTATION_REPOSITORY] = request.repository
        made: list[str] = []  # the providers this call made
        created = False
        try:
            providers = []
            if request.git is not None:
                git_provider = _random_name("g")
                self._create_provider(
                    workspace,
                    git_provider,
                    profile=GIT_PROFILE,
                    credentials={GIT_TOKEN_ENV: request.git.token},
                    labels={
                        LABEL_MANAGED: "true",
                        LABEL_SANDBOX: sandbox,
                        LABEL_KIND: "git",
                    },
                    annotations={ANNOTATION_GIT_TOKEN: request.git.name},
                    scrub=request.git.token,
                )
                made.append(git_provider)
                providers.append(git_provider)
            self._rpc(
                "CreateSandbox",
                pb.CreateSandboxRequest(
                    workspace_scope=d.WorkspaceSelector(workspace=workspace),
                    name=sandbox,
                    labels=labels,
                    annotations=annotations,
                    spec=pb.SandboxSpec(
                        template=pb.SandboxTemplate(image=image),
                        policy=self.policy(),
                        providers=providers,
                    ),
                ),
            )
            created = True
            self._wait_ready(workspace, sandbox)
            for provider in providers:
                self._wait_provider(workspace, sandbox, provider)
            if request.repository is not None and request.git is not None:
                self._clone(
                    workspace, sandbox, request.repository, request.git.username
                )
        except WorkspaceNameConflictError:
            # Made meanwhile by another call: it stays; what this call made goes.
            self._delete_providers(workspace, made)
            raise
        except BaseException:
            self._remove(workspace, sandbox, made, sandbox_made=created)
            raise
        found = self._sandbox(workspace, sandbox)
        if found is None:
            raise ProvisionFailedError(f"Sandbox {sandbox} disappeared")
        return self._status(workspace, found)

    def find_sandbox(self, request: SandboxRequest) -> WorkspaceStatus | None:
        workspace = _short("w", request.organization, request.workspace)
        sandbox = _short(
            "e", request.organization, request.workspace, request.owner, request.name
        )
        found = self._sandbox(workspace, sandbox)
        if (
            found is None
            or found.metadata.annotations.get(ANNOTATION_OWNER) != request.owner
        ):
            return None
        return self._status(workspace, found)

    def _wait_ready(self, workspace: str, sandbox: str) -> None:
        pb = _openshell()[1]
        deadline = time.monotonic() + self._ready_timeout
        while True:
            found = self._sandbox(workspace, sandbox)
            if found is None:
                raise ProvisionFailedError(f"Sandbox {sandbox} disappeared")
            phase = pb.SandboxPhase.Name(found.status.phase)
            if phase == "SANDBOX_PHASE_READY":
                return
            if phase in ("SANDBOX_PHASE_ERROR", "SANDBOX_PHASE_DELETING"):
                reasons = "; ".join(
                    f"{c.type}: {c.reason} {c.message}".strip()
                    for c in found.status.conditions
                )
                raise ProvisionFailedError(f"Sandbox {sandbox} failed: {reasons[:500]}")
            if time.monotonic() >= deadline:
                raise ProvisionTimeoutError(
                    f"Sandbox {sandbox} not ready within {self._ready_timeout}s ({phase})"
                )
            self._sleep(0.5)

    def _wait_provider(self, workspace: str, sandbox: str, provider: str) -> None:
        """Until the sandbox has applied the provider: its placeholder is in
        the environment of new processes and its endpoints are allowed."""
        pb = _openshell()[1]
        deadline = time.monotonic() + self._ready_timeout
        while True:
            status = self._rpc(
                "GetSandboxProviderStatus",
                pb.GetSandboxProviderStatusRequest(
                    workspace_scope=self._selector(workspace),
                    sandbox=sandbox,
                    provider=provider,
                ),
            ).status
            state = pb.ProviderReadinessState.Name(status.state)
            if state == "PROVIDER_READINESS_STATE_READY":
                return
            if state in (
                "PROVIDER_READINESS_STATE_FAILED",
                "PROVIDER_READINESS_STATE_WITHHELD",
                "PROVIDER_READINESS_STATE_REVOKED",
            ):
                reason = pb.ProviderReadinessReason.Name(status.reason)
                raise CodingEnvironmentError(f"Provider {provider}: {state} ({reason})")
            if time.monotonic() >= deadline:
                raise ProvisionTimeoutError(
                    f"Provider {provider} not applied ({state})"
                )
            self._sleep(0.3)

    def _clone(
        self, workspace: str, sandbox: str, repository: str, username: str
    ) -> None:
        assert self._git is not None
        _host, _port, base = self._git
        name = repository.split("/")[1]
        helper = (
            '!f() { test "$1" = get || exit 0; echo username='
            + username
            + '; echo "password=$'
            + GIT_TOKEN_ENV
            + '"; }; f'
        )
        code, _out, err = self._exec(
            workspace,
            sandbox,
            [
                "sh",
                "-c",
                _CLONE_SCRIPT,
                "abi-clone",
                base,
                helper,
                f"{base}/{repository}.git",
                f"{SANDBOX_HOME}/{name}",
            ],
            timeout=self._clone_timeout,
        )
        if code != 0:
            tail = err.decode(errors="replace").strip()[-500:]
            raise ProvisionFailedError(f"Clone of {repository} failed ({code}): {tail}")

    def _exec(
        self, workspace: str, sandbox: str, argv: list[str], *, timeout: float
    ) -> tuple[int | None, bytes, bytes]:
        """Run a command to its end (``ExecSandbox``)."""
        grpc, pb = _openshell()[0], _openshell()[1]
        request = pb.ExecSandboxRequest(
            workspace_scope=self._selector(workspace),
            sandbox=sandbox,
            command=argv,
            environment=dict(DEFAULT_PROCESS_ENVIRONMENT),
            workdir=SANDBOX_HOME,
            no_login_shell=True,
        )
        out, err, code = bytearray(), bytearray(), None
        try:
            for event in self._stub().ExecSandbox(request, timeout=timeout):
                kind = event.WhichOneof("payload")
                if kind == "stdout":
                    out += event.stdout.data
                elif kind == "stderr":
                    err += event.stderr.data
                elif kind == "exit":
                    code = event.exit.exit_code
        except grpc.RpcError as exc:
            raise _port_error("ExecSandbox", exc, None) from None
        return code, bytes(out), bytes(err)

    def start(
        self, *, workspace_id: str, params: dict[str, str] | None = None
    ) -> WorkspaceStatus:
        workspace, sandbox = self._parse(workspace_id)
        pb = _openshell()[1]
        self._rpc(
            "StartSandbox",
            pb.StartSandboxRequest(
                workspace_scope=self._selector(workspace), name=sandbox
            ),
        )
        return self.get_status(workspace_id=workspace_id)

    def stop(self, *, workspace_id: str) -> WorkspaceStatus:
        workspace, sandbox = self._parse(workspace_id)
        pb = _openshell()[1]
        self._rpc(
            "StopSandbox",
            pb.StopSandboxRequest(
                workspace_scope=self._selector(workspace), name=sandbox
            ),
        )
        return self.get_status(workspace_id=workspace_id)

    def delete(self, *, workspace_id: str) -> None:
        """The sandbox and every provider made for it. Its git tokens are the
        service's to revoke first (``git_token_names``). Safe to repeat."""
        try:
            workspace, sandbox = self._parse(workspace_id)
        except WorkspaceNotFoundError:
            return
        self._remove(workspace, sandbox, [], sandbox_made=True)

    def _remove(
        self, workspace: str, sandbox: str, made: list[str], *, sandbox_made: bool
    ) -> None:
        pb = _openshell()[1]
        try:
            providers = sorted(
                {p.metadata.name for p in self._providers(workspace, sandbox)}
                | set(made)
            )
        except WorkspaceNotFoundError:
            providers = list(made)
        if sandbox_made:
            try:
                self._rpc(
                    "DeleteSandbox",
                    pb.DeleteSandboxRequest(
                        workspace_scope=self._selector(workspace),
                        name=sandbox,
                        allow_missing=True,
                    ),
                )
            except WorkspaceNotFoundError:
                pass
            deadline = time.monotonic() + self._ready_timeout
            while self._sandbox(workspace, sandbox) is not None:
                if time.monotonic() >= deadline:
                    raise CodingEnvironmentError(
                        f"Sandbox {sandbox} not deleted in time"
                    )
                self._sleep(0.5)
        self._delete_providers(workspace, providers)

    def _delete_providers(self, workspace: str, providers: list[str]) -> None:
        pb = _openshell()[1]
        for provider in providers:
            try:
                self._rpc(
                    "DeleteProvider",
                    pb.DeleteProviderRequest(
                        workspace_scope=self._selector(workspace),
                        name=provider,
                        allow_missing=True,
                    ),
                )
            except WorkspaceNotFoundError:
                pass

    # -- the port: reads --------------------------------------------------------------------

    def _sandbox(self, workspace: str, sandbox: str) -> Any | None:
        pb = _openshell()[1]
        try:
            found = self._rpc(
                "GetSandbox",
                pb.GetSandboxRequest(
                    workspace_scope=self._selector(workspace), name=sandbox
                ),
            ).sandbox
        except WorkspaceNotFoundError:
            return None
        if found.metadata.labels.get(LABEL_MANAGED) != "true":
            return None  # not ABI's
        return found

    def _sandboxes(self, workspace: str, selector: str) -> Iterator[Any]:
        pb = _openshell()[1]
        token = ""
        while True:
            page = self._rpc(
                "ListSandboxes",
                pb.ListSandboxesRequest(
                    workspace_scope=self._selector(workspace),
                    page_size=100,
                    page_token=token,
                    label_selector=selector,
                ),
            )
            yield from page.sandboxes
            token = page.next_page_token
            if not token:
                return

    def _providers(
        self, workspace: str, sandbox: str, kind: str | None = None
    ) -> list[Any]:
        pb = _openshell()[1]
        selector = f"{LABEL_MANAGED}=true,{LABEL_SANDBOX}={sandbox}"
        if kind:
            selector += f",{LABEL_KIND}={kind}"
        found: list[Any] = []
        token = ""
        while True:
            page = self._rpc(
                "ListProviders",
                pb.ListProvidersRequest(
                    workspace_scope=self._selector(workspace),
                    page_size=100,
                    page_token=token,
                    label_selector=selector,
                ),
            )
            found.extend(page.providers)
            token = page.next_page_token
            if not token:
                return found

    def _status(self, workspace: str, found: Any) -> WorkspaceStatus:
        pb = _openshell()[1]
        meta = found.metadata
        annotations = dict(meta.annotations)
        phase_name = pb.SandboxPhase.Name(found.status.phase)
        created = None
        if meta.HasField("created_time") and meta.created_time.seconds:
            created = datetime.fromtimestamp(
                meta.created_time.seconds, tz=UTC
            ).isoformat()
        return WorkspaceStatus(
            id=f"{workspace}.{meta.name}",
            name=annotations.get(ANNOTATION_ENVIRONMENT, meta.name),
            phase=_PHASES.get(phase_name, PHASE_PROVISIONING),
            agent_ready=phase_name == "SANDBOX_PHASE_READY",
            owner=annotations.get(ANNOTATION_OWNER, ""),
            template=annotations.get(ANNOTATION_TEMPLATE, ""),
            created_at=created,
        )

    def get_status(self, *, workspace_id: str) -> WorkspaceStatus:
        workspace, sandbox = self._parse(workspace_id)
        found = self._sandbox(workspace, sandbox)
        if found is None:
            raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found")
        return self._status(workspace, found)

    def _listed(self, owner: str | None) -> list[WorkspaceStatus]:
        selector = f"{LABEL_MANAGED}=true"
        if owner is not None:
            selector += f",{LABEL_OWNER}={_label(owner)}"
        statuses = []
        for workspace in self._managed_workspaces():
            for found in self._sandboxes(workspace, selector):
                status = self._status(workspace, found)
                if owner is None or status.owner == owner:
                    statuses.append(status)
        statuses.sort(key=lambda s: s.created_at or "", reverse=True)
        return statuses

    def list_environments(self, *, user_id: str) -> list[WorkspaceStatus]:
        if not user_id:
            return []
        return self._listed(user_id)

    def list_all_environments(self) -> list[WorkspaceStatus]:
        return self._listed(None)

    def get_logs(self, *, workspace_id: str) -> list[str]:
        workspace, sandbox = self._parse(workspace_id)
        pb = _openshell()[1]
        answer = self._rpc(
            "GetSandboxLogs",
            pb.GetSandboxLogsRequest(
                workspace_scope=self._selector(workspace), sandbox=sandbox, lines=200
            ),
        )
        return [
            f"{line.level} {line.target}: {line.message}".strip()
            for line in answer.logs
        ]

    def get_access(
        self, *, workspace_id: str, user_id: str, app_slug: str
    ) -> WorkspaceAccess:
        raise NotImplementedError(
            "An OpenShell sandbox has no editor URL: use open_process"
        )

    # -- credentials ----------------------------------------------------------------------

    def _create_provider(
        self,
        workspace: str,
        name: str,
        *,
        profile: str,
        credentials: dict[str, str],
        labels: dict[str, str],
        annotations: dict[str, str],
        scrub: str,
    ) -> None:
        pb, d = _openshell()[1], _openshell()[3]
        self._rpc(
            "CreateProvider",
            pb.CreateProviderRequest(
                workspace_scope=self._selector(workspace),
                provider=d.Provider(
                    metadata=d.ObjectMeta(
                        name=name, labels=labels, annotations=annotations
                    ),
                    type=profile,
                    profile_workspace=workspace,
                    credentials=credentials,
                ),
            ),
            scrub=scrub,
        )

    def grant_credential(
        self,
        *,
        workspace_id: str,
        profile: str,
        value: str,
        label: str,
        env_var: str | None = None,
    ) -> CredentialGrant:
        pb = _openshell()[1]
        workspace, sandbox = self._parse(workspace_id)
        if self._sandbox(workspace, sandbox) is None:
            raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found")
        if not value:
            raise InvalidRequestError("An empty secret is not granted")
        try:
            found = self._rpc(
                "GetProviderProfile",
                pb.GetProviderProfileRequest(
                    workspace_scope=self._selector(workspace), id=profile
                ),
            ).profile
        except WorkspaceNotFoundError:
            raise InvalidRequestError(f"Unknown provider profile {profile}") from None
        names = [v for c in found.credentials for v in c.env_vars]
        if env_var is None:
            required = [c for c in found.credentials if c.required and c.env_vars]
            if len(required) != 1:
                raise InvalidRequestError(
                    f"Profile {profile}: name the variable to grant ({', '.join(names)})"
                )
            env_var = required[0].env_vars[0]
        if not env_name_ok(env_var) or env_var not in names:
            raise InvalidRequestError(f"Profile {profile} has no credential {env_var}")
        # One grant per variable: an earlier one of the same variable goes.
        earlier = [
            p.metadata.name
            for p in self._providers(workspace, sandbox, kind="grant")
            if p.metadata.annotations.get(ANNOTATION_ENV_VAR) == env_var
        ]
        provider = _random_name("c")
        self._create_provider(
            workspace,
            provider,
            profile=profile,
            credentials={env_var: value},
            labels={LABEL_MANAGED: "true", LABEL_SANDBOX: sandbox, LABEL_KIND: "grant"},
            annotations={
                ANNOTATION_SECRET: label,
                ANNOTATION_PROFILE: profile,
                ANNOTATION_ENV_VAR: env_var,
            },
            scrub=value,
        )
        # One provider per variable: the earlier one is detached first, and
        # attached again if the new one does not apply.
        detached: list[str] = []
        try:
            for old in earlier:
                self._detach(workspace, sandbox, old)
                detached.append(old)
            self._attach(workspace, sandbox, provider, scrub=value)
        except BaseException:
            self._delete_providers(workspace, [provider])
            for old in detached:
                try:
                    self._attach(workspace, sandbox, old, scrub=value)
                except Exception as exc:  # noqa: BLE001 - the first error matters
                    logger.warning(
                        f"coding_environment: provider {old} of {workspace_id} not "
                        f"attached again: {type(exc).__name__}"
                    )
            raise
        self._delete_providers(workspace, earlier)
        logger.info(
            f"coding_environment: secret {label} granted to {workspace_id} "
            f"as {env_var} ({profile})"
        )
        return CredentialGrant(
            workspace_id=workspace_id,
            provider=provider,
            profile=profile,
            env_vars=(env_var,),
        )

    def _attach(
        self, workspace: str, sandbox: str, provider: str, *, scrub: str
    ) -> None:
        pb = _openshell()[1]
        self._rpc(
            "AttachSandboxProvider",
            pb.AttachSandboxProviderRequest(
                workspace_scope=self._selector(workspace),
                sandbox=sandbox,
                provider=provider,
            ),
            scrub=scrub,
        )
        self._wait_provider(workspace, sandbox, provider)

    def _detach(self, workspace: str, sandbox: str, provider: str) -> None:
        pb = _openshell()[1]
        try:
            self._rpc(
                "DetachSandboxProvider",
                pb.DetachSandboxProviderRequest(
                    workspace_scope=self._selector(workspace),
                    sandbox=sandbox,
                    provider=provider,
                ),
            )
        except (WorkspaceNotFoundError, InvalidRequestError):
            pass  # not attached any more

    def git_token_names(self, *, workspace_id: str) -> list[str]:
        try:
            workspace, sandbox = self._parse(workspace_id)
            providers = self._providers(workspace, sandbox, kind="git")
        except WorkspaceNotFoundError:
            return []
        return sorted(
            {
                p.metadata.annotations[ANNOTATION_GIT_TOKEN]
                for p in providers
                if p.metadata.annotations.get(ANNOTATION_GIT_TOKEN)
            }
        )

    # -- processes -------------------------------------------------------------------------

    async def open_process(
        self,
        *,
        workspace_id: str,
        argv: Sequence[str],
        env: Mapping[str, str] | None = None,
        workdir: str = "",
        tty: bool = False,
        cols: int = 0,
        rows: int = 0,
    ) -> SandboxProcess:
        workspace, sandbox = self._parse(workspace_id)
        command = list(argv)
        if not command or not all(
            isinstance(a, str) and "\0" not in a for a in command
        ):
            raise InvalidRequestError("A process is a non-empty list of strings")
        environment = dict(DEFAULT_PROCESS_ENVIRONMENT)
        for key, value in (env or {}).items():
            if not env_name_ok(key) or not isinstance(value, str) or "\0" in value:
                raise InvalidRequestError(f"Bad environment variable {key!r}")
            environment[key] = value
        marker = uuid.uuid4().hex
        if not 0 <= cols < 10000 or not 0 <= rows < 10000:
            raise InvalidRequestError("Bad terminal size")
        _grpc, pb, pb_grpc, d, _s = _openshell()
        selector = d.WorkspaceSelector(workspace=workspace)
        start = pb.ExecSandboxRequest(
            workspace_scope=selector,
            sandbox=sandbox,
            command=[
                "sh",
                "-c",
                _RUN_SCRIPT,
                "abi-run",
                marker,
                _GUARD_SCRIPT,
                *command,
            ],
            environment=environment,
            workdir=workdir or SANDBOX_HOME,
            tty=tty,
            cols=cols,
            rows=rows,
            no_login_shell=True,
        )
        stop = pb.ExecSandboxRequest(
            workspace_scope=selector,
            sandbox=sandbox,
            command=["sh", "-c", _STOP_SCRIPT, "abi-stop", marker],
            workdir=SANDBOX_HOME,
            no_login_shell=True,
        )
        if self._aio_channel_factory is None:
            # The secrets are read once, off the event loop.
            await asyncio.to_thread(self._credentials)
        channel = self._aio_channel()
        return _OpenShellProcess(
            pb_grpc.OpenShellStub(channel), channel, pb, start, stop, self._timeout
        )


class _OpenShellProcess(SandboxProcess):
    """One ``ExecSandboxInteractive`` stream: the first message starts the
    process (under its wrapper), then stdin and resizes; stdin's end is the
    stream's half-close.

    One pump task is the only reader of the gRPC stream: it puts the output
    in a queue that ``read`` takes from. So a ``read`` that is cancelled (a
    caller's timeout) loses nothing and does not stop the process, and ``kill``
    from another task never reads the stream at the same time as a reader.
    """

    def __init__(
        self, stub: Any, channel: Any, pb: Any, start: Any, stop: Any, timeout: float
    ) -> None:
        self._stub = stub
        self._channel = channel
        self._pb = pb
        self._stop = stop
        self._timeout = timeout
        self._requests_queue: asyncio.Queue[Any] = asyncio.Queue()
        self._output: asyncio.Queue[ProcessOutput | None] = asyncio.Queue()
        self._stdin_closed = False
        self._read_all = False
        self._exit_code: int | None = None
        self._done = asyncio.Event()
        self._call = stub.ExecSandboxInteractive(
            self._requests(pb.ExecSandboxInput(start=start))
        )
        self._pump_task = asyncio.get_running_loop().create_task(self._pump())

    async def _requests(self, first: Any) -> Any:
        yield first
        while True:
            item = await self._requests_queue.get()
            if item is None:
                return
            yield item

    async def _pump(self) -> None:
        grpc = _openshell()[0]
        exited = False
        try:
            while True:
                try:
                    event = await self._call.read()
                except grpc.aio.AioRpcError:
                    break
                except asyncio.CancelledError:
                    if not self._call.cancelled():
                        raise  # the pump itself is cancelled
                    break  # kill cancelled the call
                if event is grpc.aio.EOF:
                    break
                kind = event.WhichOneof("payload")
                if kind == "stdout":
                    await self._output.put(
                        ProcessOutput("stdout", data=bytes(event.stdout.data))
                    )
                elif kind == "stderr":
                    await self._output.put(
                        ProcessOutput("stderr", data=bytes(event.stderr.data))
                    )
                elif kind == "exit":
                    # The wrapper stopped every process the command left.
                    self._exit_code = int(event.exit.exit_code)
                    exited = True
                    await self._output.put(
                        ProcessOutput("exit", exit_code=self._exit_code)
                    )
                    break
            if not exited:
                # A lost stream: the wrapper, if it still runs, stops what is
                # left (its guardian does it otherwise).
                await self._signal_stop()
        finally:
            await self._output.put(None)
            self._done.set()
            await self._channel.close()

    @property
    def exit_code(self) -> int | None:
        return self._exit_code

    async def write(self, data: bytes) -> None:
        if self._done.is_set() or self._stdin_closed:
            raise CodingEnvironmentError("The process's stdin is closed")
        await self._requests_queue.put(self._pb.ExecSandboxInput(stdin=bytes(data)))

    async def close_stdin(self) -> None:
        if not self._stdin_closed:
            self._stdin_closed = True
            await self._requests_queue.put(None)

    async def resize(self, cols: int, rows: int) -> None:
        if self._done.is_set() or self._stdin_closed:
            raise CodingEnvironmentError("The process's stream is closed")
        await self._requests_queue.put(
            self._pb.ExecSandboxInput(
                resize=self._pb.ExecSandboxWindowResize(cols=int(cols), rows=int(rows))
            )
        )

    async def read(self) -> ProcessOutput | None:
        """The next output item. Cancel it freely: nothing is lost."""
        if self._read_all:
            return None
        item = await self._output.get()
        if item is None:
            self._read_all = True
        return item

    async def kill(self) -> None:
        """TERM to the wrapper (from another exec), which kills the command and
        every process it left, then exits; the stream then ends. A reader in
        another task still gets the output that was not read, then ``exit``
        (code 143 on TERM). Safe to call twice and from any task."""
        if self._done.is_set():
            return
        await self._signal_stop()
        try:
            async with asyncio.timeout(self._timeout):
                await self._done.wait()
        except TimeoutError:
            self._call.cancel()
            await self._done.wait()

    async def _signal_stop(self) -> None:
        try:
            async for _event in self._stub.ExecSandbox(
                self._stop, timeout=self._timeout
            ):
                pass
        except Exception as exc:  # noqa: BLE001 - the stream is over either way
            logger.warning(
                f"coding_environment: sandbox process stop failed: {type(exc).__name__}"
            )


def _port_error(method: str, exc: Any, scrub: str | None) -> Exception:
    """A gRPC error as a port error, never with ``scrub`` in its text."""
    code = exc.code().name if hasattr(exc, "code") else "UNKNOWN"
    details = exc.details() if hasattr(exc, "details") else ""
    details = str(details or "")
    if scrub:
        # The whole text first: a cut could split the value and keep its start.
        details = details.replace(scrub, "***")
    details = details[:300]
    message = f"OpenShell {method}: {code} {details}".strip()
    if code == "NOT_FOUND":
        return WorkspaceNotFoundError(message, status=404)
    if code == "ALREADY_EXISTS":
        return WorkspaceNameConflictError(message, status=409)
    if code in ("PERMISSION_DENIED", "UNAUTHENTICATED"):
        return AccessDeniedError(message, status=403)
    if code in ("INVALID_ARGUMENT", "FAILED_PRECONDITION", "OUT_OF_RANGE"):
        return InvalidRequestError(message, status=422)
    if code == "UNIMPLEMENTED":
        return NotImplementedError(message)
    return CodingEnvironmentError(message)
