"""The OpenShell gateway client: mTLS, workspaces, sandboxes, policy, providers,
commands and process streams (see the package docstring).

Errors are ``OpenShellError`` with a ``code``: the gRPC status name of a
refused call (``NOT_FOUND``, ``ALREADY_EXISTS``, ...), or one of this module's
own (``FAILED``, ``TIMEOUT``, ``PROVIDER_FAILED``, ``PROFILE_REFUSED``,
``CLOSED``, ``EXTRA_MISSING``). An error text never holds a value passed as
``scrub``: it is replaced before the text is cut.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import re
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

import yaml

logger = logging.getLogger(__name__)

#: ABI's provider profiles (YAML, the form of OpenShell's CLI).
PROFILES_DIR = Path(__file__).with_name("profiles")
#: Every process that ``open_process`` starts, and its children, carry this
#: variable with a value of their own: its wrapper finds them by it.
PROCESS_MARKER_ENV = "ABI_PROCESS_ID"
SANDBOX_HOME = "/sandbox"
#: The environment every sandbox process needs (an exec does not get the
#: image's ENV): the policy lets processes write /tmp, not /var/tmp, and agent
#: CLIs update from the image, not from the network.
SANDBOX_PROCESS_ENVIRONMENT: Mapping[str, str] = {
    "TMPDIR": "/tmp",  # nosec B108 - a path in the sandbox, not on the host
    "DISABLE_AUTOUPDATER": "1",
}

_DIGEST_REF = re.compile(r"[^\s@]+@sha256:[0-9a-f]{64}")
#: A label value as OpenShell takes it.
LABEL_VALUE = re.compile(r"[A-Za-z0-9]([A-Za-z0-9._-]{0,61}[A-Za-z0-9])?")
# A host name, or ``*.`` and a domain (one label under it, as OpenShell matches it).
_HOST = re.compile(r"(?:\*\.)?[A-Za-z0-9.-]{1,253}")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")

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
GUARD_SCRIPT = (
    r"""marker=$1; wrapper=$2
trap '' HUP INT TERM
"""
    + _REAP
    + r"""while kill -0 "$wrapper" 2>/dev/null; do sleep 1; done
reap
"""
)
RUN_SCRIPT = (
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
STOP_SCRIPT = r"""p=$(cat "/tmp/.abi-process-$1" 2>/dev/null) && kill -TERM "$p" 2>/dev/null
exit 0
"""


class OpenShellError(Exception):
    """A refused or failed gateway operation (``code``: see the module)."""

    def __init__(self, message: str, code: str = "UNKNOWN") -> None:
        super().__init__(message)
        self.code = code


# The phases from which StartSandbox starts a sandbox.
STARTABLE_PHASES = frozenset(
    {"SANDBOX_PHASE_STOPPED", "SANDBOX_PHASE_SUSPENDED", "SANDBOX_PHASE_COMPLETED"}
)

# The codes of a call the caller's request made wrong.
INVALID_CODES = frozenset({"INVALID_ARGUMENT", "FAILED_PRECONDITION", "OUT_OF_RANGE"})


def stubs() -> tuple[Any, Any, Any, Any, Any]:
    """``grpc`` and the OpenShell stubs (``openshell_pb2``, ``openshell_pb2_grpc``,
    ``datamodel_pb2``, ``sandbox_pb2``), imported on first use."""
    try:
        import grpc
        from openshell._proto import (
            datamodel_pb2,
            openshell_pb2,
            openshell_pb2_grpc,
            sandbox_pb2,
        )
    except ImportError as exc:  # pragma: no cover - depends on the install
        raise OpenShellError(
            "The OpenShell client needs the openshell extra: "
            "pip install 'naas-abi-sdk[openshell]'",
            "EXTRA_MISSING",
        ) from exc
    return grpc, openshell_pb2, openshell_pb2_grpc, datamodel_pb2, sandbox_pb2


def call_error(method: str, exc: Any, scrub: str | None = None) -> OpenShellError:
    """A gRPC error as an ``OpenShellError``, never with ``scrub`` in its text."""
    code = exc.code().name if hasattr(exc, "code") else "UNKNOWN"
    details = exc.details() if hasattr(exc, "details") else ""
    details = str(details or "")
    if scrub:
        # The whole text first: a cut could split the value and keep its start.
        details = details.replace(scrub, "***")
    details = details[:300]
    return OpenShellError(f"OpenShell {method}: {code} {details}".strip(), code)


# -- names -------------------------------------------------------------------------


def short_name(prefix: str, *parts: str) -> str:
    """A stable OpenShell name of 19 characters for ``parts`` (OpenShell names
    a workspace, a sandbox and a provider with a DNS label of at most 19)."""
    digest = hashlib.sha256("\x1f".join(parts).encode()).hexdigest()
    return prefix + digest[:18]


def random_name(prefix: str) -> str:
    return prefix + secrets.token_hex(9)


def label_value(value: str) -> str:
    """``value`` as a label value: itself when it is label-safe, else a hash
    (an annotation can keep the value)."""
    if value and LABEL_VALUE.fullmatch(value):
        return value
    return "h" + hashlib.sha256(value.encode()).hexdigest()[:40]


def image_reference_ok(image: object) -> bool:
    """An image reference pinned by digest: ``<name>@sha256:<64 hex>``."""
    return isinstance(image, str) and bool(_DIGEST_REF.fullmatch(image))


def env_name_ok(name: object) -> bool:
    """An environment variable's name, as a process environment takes it."""
    return isinstance(name, str) and bool(_ENV_NAME.fullmatch(name))


# -- the network policy ---------------------------------------------------------------


@dataclass(frozen=True)
class EgressRule:
    """One host of the allow-list, for the binaries named (absolute paths)."""

    host: str
    port: int = 443
    binaries: tuple[str, ...] = ()
    protocol: str = "rest"  # rest (inspected HTTP) or tcp
    # read-only, read-write, full, or git: git's own routes of ``repositories``
    # alone (rest only)
    access: str = "read-write"
    name: str = ""
    # The addresses (CIDRs) that the host may resolve to; none: any address
    # that OpenShell itself allows.
    allowed_ips: tuple[str, ...] = ()
    # With access git: the repositories, each by its whole path at the forge
    # (``<owner>/<name>``, ``<group>/<group>/<name>``). None: nothing is open.
    repositories: tuple[str, ...] = ()


def egress_rules(
    items: Sequence[EgressRule | Mapping[str, Any]],
) -> list[EgressRule]:
    """``items`` as checked rules: a bad host, port, binary, protocol or access
    is a ``ValueError``."""
    rules = []
    for item in items:
        rule = (
            item
            if isinstance(item, EgressRule)
            else EgressRule(
                host=str(item["host"]),
                port=int(item.get("port", 443)),
                binaries=tuple(str(b) for b in item.get("binaries") or ()),
                protocol=str(item.get("protocol") or "rest"),
                access=str(item.get("access") or "read-write"),
                name=str(item.get("name") or ""),
                allowed_ips=tuple(str(a) for a in item.get("allowed_ips") or ()),
                repositories=tuple(str(r) for r in item.get("repositories") or ()),
            )
        )
        if not _HOST.fullmatch(rule.host) or not 0 < rule.port < 65536:
            raise ValueError(f"Egress rule: bad host or port {rule.host}:{rule.port}")
        if not rule.binaries or not all(b.startswith("/") for b in rule.binaries):
            raise ValueError(
                f"Egress rule {rule.host}: name the binaries by absolute path"
            )
        if rule.protocol not in ("rest", "tcp") or rule.access not in (
            "read-only",
            "read-write",
            "full",
            GIT_ACCESS,
        ):
            raise ValueError(f"Egress rule {rule.host}: bad protocol or access")
        if rule.access == GIT_ACCESS:
            if rule.protocol != "rest" or not rule.repositories:
                raise ValueError(
                    f"Egress rule {rule.host}: git access needs protocol rest and "
                    "the repositories that it opens"
                )
            for repository in rule.repositories:
                git_routes(repository)
        for address in rule.allowed_ips:
            try:
                ipaddress.ip_network(address)
            except ValueError:
                raise ValueError(
                    f"Egress rule {rule.host}: bad address range {address[:64]!r}"
                ) from None
        rules.append(rule)
    return rules


#: The name of the forge's rule (``sandbox_policy(git=...)``).
GIT_RULE = "abi_git"
GIT_BINARY = "/usr/bin/git"
#: The access of a rule that lets git's own routes of its repositories through,
#: and no other path. The token is its person's or the forge's bot's: with the
#: forge's API it would merge, review and change proposals, and with git's routes
#: of each repository an agent would leave its project. A program that git starts
#: (an alias, a hook) passes for git.
GIT_ACCESS = "git"
#: Git's own routes, under the path of a repository.
GIT_ROUTES = (
    ("GET", "info/refs"),
    ("POST", "git-upload-pack"),
    ("POST", "git-receive-pack"),
    ("GET", "info/lfs/**"),
    ("POST", "info/lfs/**"),
    ("PUT", "info/lfs/**"),
)
#: The one path that the forges' git profiles allow. A sandbox may do what its own
#: rule or a profile allows, and all sandboxes of a workspace share the profile, so
#: it opens nothing: no forge has an owner whose name starts with a dot. It is not
#: empty, because OpenShell withholds the credential of a profile with no endpoint,
#: and refuses an endpoint with no rule. With this one, the proxy puts the token in
#: the requests that the sandbox's own rule lets through.
#: ``profiles/forgejo-git.yaml`` has the same path.
GIT_CLOSED = ("GET", "/.abi/none")
# A repository's path as a rule takes it: plain segments. OpenShell reads the path
# of a rule as a glob, so ``*``, ``?``, ``[`` or ``{`` would open others.
_REPOSITORY_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")


def git_routes(repository: str) -> list[tuple[str, str]]:
    """Git's own routes of one repository, as (method, path): under
    ``/<owner>/<name>.git``, and under ``/<owner>/<name>``, where a forge sends
    git when the repository has another name now. A path that is not plain
    segments is a ``ValueError``."""
    parts = repository.split("/") if isinstance(repository, str) else []
    if len(parts) < 2 or not all(_REPOSITORY_SEGMENT.fullmatch(part) for part in parts):
        raise ValueError(f"Egress rule: {repository!r} is not a repository's path")
    return [
        (method, f"/{repository}{end}/{route}")
        for end in (".git", "")
        for method, route in GIT_ROUTES
    ]


def named_rules(
    egress: Sequence[EgressRule],
    *,
    git: tuple[str, int] | None = None,
    repositories: Sequence[str] = (),
) -> list[EgressRule]:
    """``egress`` with their names (``abi_egress_<index>`` for a rule with
    none), and with ``git`` (host, port) the forge's rule for
    ``/usr/bin/git``, which opens ``repositories`` alone."""
    rules = [
        rule if rule.name else replace(rule, name=f"abi_egress_{index}")
        for index, rule in enumerate(egress)
    ]
    if git is not None:
        rules.append(
            EgressRule(
                host=git[0],
                port=git[1],
                binaries=(GIT_BINARY,),
                access=GIT_ACCESS,
                name=GIT_RULE,
                repositories=tuple(repositories),
            )
        )
    return rules


def network_rules(rules: Sequence[EgressRule]) -> dict[str, Any]:
    """The network rules of a policy, one for each of ``rules`` (by its name;
    a rule with none is ``abi_egress_<index>``). A git rule with no repository
    opens nothing: it is left out."""
    spb = stubs()[4]
    found: dict[str, Any] = {}
    for index, rule in enumerate(rules):
        name = rule.name or f"abi_egress_{index}"
        git = rule.access == GIT_ACCESS
        if git and rule.protocol != "rest":
            raise ValueError(f"Egress rule {rule.host}: git access is rest only")
        if git and not rule.repositories:
            continue
        endpoint = spb.NetworkEndpoint(
            host=rule.host,
            port=rule.port,
            protocol=rule.protocol,
            allowed_ips=list(rule.allowed_ips),
        )
        if git:
            endpoint.rules.extend(
                spb.L7Rule(allow=spb.L7Allow(method=method, path=path))
                for repository in rule.repositories
                for method, path in git_routes(repository)
            )
        elif rule.protocol == "rest":
            endpoint.access = spb.NetworkAccessPreset.Value(
                "NETWORK_ACCESS_PRESET_" + rule.access.upper().replace("-", "_")
            )
        if rule.protocol == "rest":
            endpoint.enforcement = spb.NetworkEnforcementMode.Value(
                "NETWORK_ENFORCEMENT_MODE_ENFORCE"
            )
        found[name] = spb.NetworkPolicyRule(
            name=name,
            endpoints=[endpoint],
            binaries=[spb.NetworkBinary(path=b) for b in rule.binaries],
        )
    return found


def sandbox_policy(
    egress: Sequence[EgressRule],
    *,
    git: tuple[str, int] | None = None,
    repositories: Sequence[str] = (),
) -> Any:
    """The whole policy of a new sandbox: files read-write on /sandbox and
    /tmp, no network but ``egress`` and, with ``git`` (host, port), the
    ``repositories`` of that forge for ``/usr/bin/git``. The attached providers
    add their own endpoints for their binaries."""
    return policy_of(named_rules(egress, git=git, repositories=repositories))


def policy_of(rules: Sequence[EgressRule]) -> Any:
    """The whole policy of a sandbox with the network rules ``rules`` (each
    by its name) and the fixed files and process settings of
    ``sandbox_policy``. ``UpdateConfig`` takes it whole: the gateway refuses
    a change of the fixed part."""
    spb = stubs()[4]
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
        network_policies=network_rules(rules),
    )


# -- provider profiles ----------------------------------------------------------------


def load_profiles(
    git: tuple[str, int] | None,
    directory: Path = PROFILES_DIR,
    *,
    mcp: tuple[str, int] | None = None,
) -> list[dict[str, Any]]:
    """The provider profiles of ``directory`` (YAML), the forge's and ABI's MCP
    endpoint's with their host and port. Each of the two is left out without
    its host."""
    profiles = []
    for path in sorted(directory.glob("*.yaml")):
        text = path.read_text()
        for marker, target in (("GIT", git), ("MCP", mcp)):
            if "${" + marker + "_HOST}" not in text:
                continue
            if target is None:
                break
            text = text.replace("${" + marker + "_HOST}", target[0]).replace(
                "${" + marker + "_PORT}", str(target[1])
            )
        else:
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
            # One placeholder for the credential's whole life: a value changed
            # with ``UpdateProvider`` reaches the processes that run, under the
            # placeholder they hold already.
            stable_placeholder=bool(c.get("stable_placeholder", False)),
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


def same_profile(held: Any, wanted: Any) -> bool:
    """Whether the gateway's profile is the one that ABI wants: all of it but
    what the gateway adds itself (its version, its source and scope, its
    annotations). An empty ``discovery`` is none."""
    first, second = type(held)(), type(wanted)()
    first.CopyFrom(held)
    second.CopyFrom(wanted)
    for profile in (first, second):
        for name in ("resource_version", "source", "scope", "annotations"):
            profile.ClearField(name)
        if not profile.discovery.ByteSize():
            profile.ClearField("discovery")
    return bool(first == second)


def _profile_refused(profile_id: str, diagnostics: Sequence[Any]) -> OpenShellError:
    reasons = [f"{d.field}: {d.message}" for d in diagnostics if d.severity == "error"]
    reasons = reasons or [f"{d.field}: {d.message}" for d in diagnostics]
    return OpenShellError(
        f"Provider profile {profile_id} refused: "
        + ("; ".join(reasons) or "the gateway gave no reason"),
        "PROFILE_REFUSED",
    )


# -- the client ---------------------------------------------------------------------

#: How many times a profile is read and written again when it changes meanwhile.
PROFILE_TRIES = 5


@dataclass
class _Workspaces:
    """The OpenShell workspaces this client made ready (created, joined). A
    cache only: each step is safe to repeat. The provider profiles are not in
    it: another writer, or a gateway restored from a backup, can bring back an
    old one, so each use reads them."""

    ready: set[str] = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock)


class OpenShellClient:
    """One gateway, over mTLS.

    ``tls()`` gives the CA, the client certificate and its key (PEM bytes); it
    is called once, on first use (a new certificate needs a new client). The
    factories replace the channels (tests: an insecure channel to a fake).
    Unary calls are synchronous; ``open_process`` is a coroutine (its channel
    belongs to the running event loop).
    """

    def __init__(
        self,
        *,
        gateway: str,
        tls: Callable[[], tuple[bytes, bytes, bytes]] | None = None,
        server_name: str | None = None,
        timeout_seconds: float = 30.0,
        ready_timeout_seconds: float = 120.0,
        channel_factory: Callable[[], Any] | None = None,
        aio_channel_factory: Callable[[], Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.gateway = gateway
        self._tls_source = tls
        self._server_name = server_name
        self.timeout = timeout_seconds
        self.ready_timeout = ready_timeout_seconds
        self._channel_factory = channel_factory
        self._aio_channel_factory = aio_channel_factory
        self._sleep = sleep
        self._channel: Any = None
        self._tls: Any = None
        self._lock = threading.RLock()
        self._identity: Any = None
        self._workspaces = _Workspaces()

    # -- connection -----------------------------------------------------------------

    def credentials(self) -> Any:
        """The channel credentials, read once."""
        with self._lock:
            if self._tls is None:
                if self._tls_source is None:
                    raise OpenShellError(
                        "The OpenShell client has no TLS material", "FAILED"
                    )
                grpc = stubs()[0]
                ca, cert, key = self._tls_source()
                self._tls = grpc.ssl_channel_credentials(
                    root_certificates=ca, private_key=key, certificate_chain=cert
                )
            return self._tls

    def _options(self) -> list[tuple[str, str]]:
        if self._server_name:
            return [("grpc.ssl_target_name_override", self._server_name)]
        return []

    def stub(self) -> Any:
        grpc, _pb, pb_grpc, _d, _s = stubs()
        with self._lock:
            if self._channel is None:
                self._channel = (
                    self._channel_factory()
                    if self._channel_factory is not None
                    else grpc.secure_channel(
                        self.gateway, self.credentials(), options=self._options()
                    )
                )
            return pb_grpc.OpenShellStub(self._channel)

    def aio_channel(self) -> Any:
        """A channel of the running event loop (an aio channel is bound to it)."""
        grpc = stubs()[0]
        if self._aio_channel_factory is not None:
            return self._aio_channel_factory()
        return grpc.aio.secure_channel(
            self.gateway, self.credentials(), options=self._options()
        )

    def close(self) -> None:
        with self._lock:
            if self._channel is not None:
                self._channel.close()
                self._channel = None

    def rpc(self, method: str, request: Any, *, scrub: str | None = None) -> Any:
        """One unary call; its gRPC error as an ``OpenShellError`` without
        ``scrub`` in its text."""
        grpc = stubs()[0]
        try:
            return getattr(self.stub(), method)(request, timeout=self.timeout)
        except grpc.RpcError as exc:
            raise call_error(method, exc, scrub) from None

    @staticmethod
    def selector(workspace: str) -> Any:
        return stubs()[3].WorkspaceSelector(workspace=workspace)

    # -- identity and OpenShell workspaces ------------------------------------------

    def identity(self) -> Any:
        """The gateway's view of this client (``GetCurrentUser``)."""
        if self._identity is None:
            pb = stubs()[1]
            self._identity = self.rpc("GetCurrentUser", pb.GetCurrentUserRequest())
        return self._identity

    def is_operator(self) -> bool:
        """An mTLS operator (a certificate with ``OU=operator``, on a gateway
        with ``operator_enabled``): an admin of every workspace."""
        me = self.identity()
        return me.identity_provider == "mtls" and "operator" in me.roles

    def ensure_workspace(
        self,
        name: str,
        *,
        labels: Mapping[str, str],
        profiles: Sequence[Mapping[str, Any]] = (),
    ) -> str:
        """The OpenShell workspace ``name``: made, with this client as its admin
        (unless it is an operator), and ``profiles`` in it, read at each call
        (see ``import_profiles``)."""
        with self._workspaces.lock:
            ready = name in self._workspaces.ready
        if ready:
            self.import_profiles(name, profiles)
            return name
        pb = stubs()[1]
        try:
            self.rpc(
                "CreateWorkspace", pb.CreateWorkspaceRequest(name=name, labels=labels)
            )
        except OpenShellError as exc:
            if exc.code != "ALREADY_EXISTS":
                raise  # else made before, by this process or another
        # An operator (a gateway with OIDC) is an admin of every workspace and
        # gets no membership: a membership names only a subject, which an OIDC
        # token with the same ``sub`` would then hold. Another mTLS client (a
        # gateway without OIDC) is added as the workspace's admin.
        if not self.is_operator():
            try:
                self.rpc(
                    "AddWorkspaceMember",
                    pb.AddWorkspaceMemberRequest(
                        workspace_scope=self.selector(name),
                        principal_subject=self.identity().subject,
                        role=pb.WorkspaceRole.Value("WORKSPACE_ROLE_ADMIN"),
                    ),
                )
            except OpenShellError as exc:
                if exc.code != "ALREADY_EXISTS":
                    raise  # else a member already
        self.import_profiles(name, profiles)
        with self._workspaces.lock:
            self._workspaces.ready.add(name)
        return name

    def forget_workspaces(self) -> None:
        """Make each workspace ready again at its next use."""
        with self._workspaces.lock:
            self._workspaces.ready.clear()

    def import_profiles(
        self, workspace: str, profiles: Sequence[Mapping[str, Any]]
    ) -> list[str]:
        """Each profile, read, then imported when the gateway has none, or
        updated when it holds another one under its id; the ids written. One
        that is there already is not written. A profile that the gateway
        refuses is logged with the reason, the others go on, and the refusals are
        raised at the end (``PROFILE_REFUSED``): the caller never goes on with
        an old profile unknowingly."""
        pb, spb = stubs()[1], stubs()[4]
        written: list[str] = []
        refused: list[str] = []
        for data in profiles:
            profile = profile_message(pb, spb, data)
            try:
                if self._put_profile(workspace, profile):
                    written.append(profile.id)
            except OpenShellError as exc:
                if exc.code != "PROFILE_REFUSED":
                    raise
                logger.warning(
                    "openshell: workspace %s did not take a provider profile: %s",
                    workspace,
                    exc,
                )
                refused.append(str(exc))
        if refused:
            raise OpenShellError("; ".join(refused), "PROFILE_REFUSED")
        return written

    def _put_profile(self, workspace: str, profile: Any) -> bool:
        """One profile in the workspace; False when it is there already. An
        update carries the version that the gateway holds (it takes none
        without one). A profile that changes, comes or goes meanwhile is read
        and written again, ``PROFILE_TRIES`` times."""
        pb = stubs()[1]
        item = pb.ProviderProfileImportItem(profile=profile, source="abi")
        for attempt in range(PROFILE_TRIES):
            if attempt:
                self._sleep(0.1 * attempt)
            try:
                held = self.provider_profile(workspace, profile.id)
            except OpenShellError as exc:
                if exc.code != "NOT_FOUND":
                    raise
                imported = self.rpc(
                    "ImportProviderProfiles",
                    pb.ImportProviderProfilesRequest(
                        workspace_scope=self.selector(workspace), profiles=[item]
                    ),
                )
                errors = [d for d in imported.diagnostics if d.severity == "error"]
                if imported.imported and not errors:
                    return True
                if errors and all("already exists" in d.message for d in errors):
                    continue  # another writer imported it meanwhile: read it
                raise _profile_refused(profile.id, imported.diagnostics) from None
            if same_profile(held, profile):
                return False
            try:
                updated = self.rpc(
                    "UpdateProviderProfiles",
                    pb.UpdateProviderProfilesRequest(
                        workspace_scope=self.selector(workspace),
                        profile=item,
                        id=profile.id,
                        expected_resource_version=held.resource_version,
                    ),
                )
            except OpenShellError as exc:
                if exc.code not in ("ABORTED", "NOT_FOUND"):
                    raise
                logger.info(
                    "openshell: provider profile %s of workspace %s changed "
                    "meanwhile (%s): read again",
                    profile.id,
                    workspace,
                    exc.code,
                )
                continue
            if updated.updated:
                logger.info(
                    "openshell: provider profile %s of workspace %s updated",
                    profile.id,
                    workspace,
                )
                return True
            raise _profile_refused(profile.id, updated.diagnostics)
        raise OpenShellError(
            f"Provider profile {profile.id} refused: it changed at each of "
            f"{PROFILE_TRIES} tries",
            "PROFILE_REFUSED",
        )

    def workspaces(self, selector: str) -> list[str]:
        """The names of the workspaces whose labels match ``selector``."""
        pb = stubs()[1]
        names: list[str] = []
        token = ""
        while True:
            page = self.rpc(
                "ListWorkspaces",
                pb.ListWorkspacesRequest(
                    page_size=100, page_token=token, label_selector=selector
                ),
            )
            names.extend(w.metadata.name for w in page.workspaces)
            token = page.next_page_token
            if not token:
                return names

    # -- sandboxes ------------------------------------------------------------------

    def sandbox(self, workspace: str, name: str) -> Any | None:
        """The sandbox, or None when the gateway does not know it."""
        pb = stubs()[1]
        try:
            return self.rpc(
                "GetSandbox",
                pb.GetSandboxRequest(
                    workspace_scope=self.selector(workspace), name=name
                ),
            ).sandbox
        except OpenShellError as exc:
            if exc.code == "NOT_FOUND":
                return None
            raise

    def sandboxes(self, workspace: str, selector: str) -> Iterator[Any]:
        pb = stubs()[1]
        token = ""
        while True:
            page = self.rpc(
                "ListSandboxes",
                pb.ListSandboxesRequest(
                    workspace_scope=self.selector(workspace),
                    page_size=100,
                    page_token=token,
                    label_selector=selector,
                ),
            )
            yield from page.sandboxes
            token = page.next_page_token
            if not token:
                return

    def create_sandbox(
        self,
        workspace: str,
        name: str,
        *,
        image: str,
        policy: Any,
        providers: Sequence[str] = (),
        labels: Mapping[str, str],
        annotations: Mapping[str, str],
        command: Sequence[str] = (),
    ) -> None:
        """Ask for the sandbox (``wait_ready`` waits for it). ``image`` must be
        pinned by digest. ``command``: its main process, at each start. With
        none, the gateway starts a login shell, which reads the profile files
        of the sandbox's home."""
        if not image_reference_ok(image):
            raise OpenShellError(
                "A sandbox image must be pinned by digest (<name>@sha256:<digest>)",
                "INVALID_ARGUMENT",
            )
        pb = stubs()[1]
        self.rpc(
            "CreateSandbox",
            pb.CreateSandboxRequest(
                workspace_scope=self.selector(workspace),
                name=name,
                labels=labels,
                annotations=annotations,
                spec=pb.SandboxSpec(
                    template=pb.SandboxTemplate(image=image),
                    policy=policy,
                    providers=list(providers),
                    command=list(command),
                ),
            ),
        )

    def wait_ready(self, workspace: str, name: str) -> None:
        pb = stubs()[1]
        deadline = time.monotonic() + self.ready_timeout
        while True:
            found = self.sandbox(workspace, name)
            if found is None:
                raise OpenShellError(f"Sandbox {name} disappeared", "FAILED")
            phase = pb.SandboxPhase.Name(found.status.phase)
            if phase == "SANDBOX_PHASE_READY":
                return
            if phase in ("SANDBOX_PHASE_ERROR", "SANDBOX_PHASE_DELETING"):
                reasons = "; ".join(
                    f"{c.type}: {c.reason} {c.message}".strip()
                    for c in found.status.conditions
                )
                raise OpenShellError(
                    f"Sandbox {name} failed: {reasons[:500]}", "FAILED"
                )
            if time.monotonic() >= deadline:
                raise OpenShellError(
                    f"Sandbox {name} not ready within {self.ready_timeout}s ({phase})",
                    "TIMEOUT",
                )
            self._sleep(0.5)

    def delete_sandbox(self, workspace: str, name: str) -> None:
        """Delete the sandbox and wait until it is gone. Safe to repeat."""
        pb = stubs()[1]
        try:
            self.rpc(
                "DeleteSandbox",
                pb.DeleteSandboxRequest(
                    workspace_scope=self.selector(workspace),
                    name=name,
                    allow_missing=True,
                ),
            )
        except OpenShellError as exc:
            if exc.code != "NOT_FOUND":
                raise
        deadline = time.monotonic() + self.ready_timeout
        while self.sandbox(workspace, name) is not None:
            if time.monotonic() >= deadline:
                raise OpenShellError(
                    f"Sandbox {name} not deleted in time", "TIMEOUT_DELETE"
                )
            self._sleep(0.5)

    def update_policy(
        self,
        workspace: str,
        name: str,
        policy: Any,
        *,
        expected_resource_version: int,
        annotations: Mapping[str, str] | None = None,
    ) -> Any:
        """Replace the sandbox's whole policy (``UpdateConfig``), only while its
        ``metadata.resource_version`` is ``expected_resource_version`` (0: no
        check); ``annotations`` go onto the sandbox's annotations. A sandbox
        changed meanwhile is ``ABORTED``. The answer has the gateway's
        ``version`` and ``policy_hash``."""
        pb = stubs()[1]
        return self.rpc(
            "UpdateConfig",
            pb.UpdateConfigRequest(
                workspace_scope=self.selector(workspace),
                sandbox=name,
                policy=policy,
                expected_resource_version=expected_resource_version,
                annotations=dict(annotations or {}),
            ),
        )

    def start_sandbox(self, workspace: str, name: str) -> None:
        pb = stubs()[1]
        self.rpc(
            "StartSandbox",
            pb.StartSandboxRequest(workspace_scope=self.selector(workspace), name=name),
        )

    def stop_sandbox(self, workspace: str, name: str) -> None:
        pb = stubs()[1]
        self.rpc(
            "StopSandbox",
            pb.StopSandboxRequest(workspace_scope=self.selector(workspace), name=name),
        )

    def ensure_running(self, workspace: str, name: str) -> None:
        """The sandbox ready again, with its files, from the phase it is in.

        ``StartSandbox`` takes a sandbox that is stopped, suspended or
        completed only. A sandbox whose containers stopped with the gateway
        (the gateway stopped, the machine started again) is in ``Error``
        when the gateway starts again: it is stopped first, then started. A
        sandbox that is stopping is waited for; one that is starting is
        waited for until it is ready."""
        phase = self._phase(workspace, name)
        if phase == "SANDBOX_PHASE_READY":
            return
        if phase not in ("SANDBOX_PHASE_PROVISIONING", "SANDBOX_PHASE_STARTING"):
            if phase == "SANDBOX_PHASE_ERROR":
                try:
                    self.stop_sandbox(workspace, name)
                except OpenShellError as exc:
                    # An Error of a failed main process starts at once.
                    if exc.code != "FAILED_PRECONDITION":
                        raise
                else:
                    self._wait_stopped(workspace, name)
            elif phase in ("SANDBOX_PHASE_STOPPING", "SANDBOX_PHASE_SUSPENDING"):
                self._wait_stopped(workspace, name)
            self.start_sandbox(workspace, name)
        self.wait_ready(workspace, name)

    def _phase(self, workspace: str, name: str) -> str:
        found = self.sandbox(workspace, name)
        if found is None:
            raise OpenShellError(f"Sandbox {name} disappeared", "FAILED")
        return stubs()[1].SandboxPhase.Name(found.status.phase)

    def _wait_stopped(self, workspace: str, name: str) -> None:
        deadline = time.monotonic() + self.ready_timeout
        while True:
            phase = self._phase(workspace, name)
            if phase in STARTABLE_PHASES:
                return
            if phase == "SANDBOX_PHASE_DELETING":
                raise OpenShellError(f"Sandbox {name} is being deleted", "FAILED")
            if time.monotonic() >= deadline:
                raise OpenShellError(
                    f"Sandbox {name} not stopped within {self.ready_timeout}s ({phase})",
                    "TIMEOUT",
                )
            self._sleep(0.5)

    def logs(self, workspace: str, name: str, lines: int = 200) -> list[Any]:
        pb = stubs()[1]
        return list(
            self.rpc(
                "GetSandboxLogs",
                pb.GetSandboxLogsRequest(
                    workspace_scope=self.selector(workspace), sandbox=name, lines=lines
                ),
            ).logs
        )

    # -- drafts: the rules a sandbox asks for -----------------------------------------

    def draft_chunks(
        self, workspace: str, name: str, status: str = "pending"
    ) -> list[Any]:
        """The ``PolicyChunk``s of the sandbox's draft policy (``GetDraftPolicy``):
        a denied connection becomes a chunk that proposes a rule. ``status``:
        ``pending``, ``approved``, ``rejected``, or empty for all of them."""
        pb = stubs()[1]
        return list(
            self.rpc(
                "GetDraftPolicy",
                pb.GetDraftPolicyRequest(
                    workspace_scope=self.selector(workspace),
                    sandbox=name,
                    status_filter=status,
                ),
            ).chunks
        )

    def approve_draft(
        self,
        workspace: str,
        name: str,
        chunk_id: str,
        review_token: str,
        *,
        request_id: str = "",
    ) -> Any:
        """Approve one chunk (``ApproveDraftChunk``) with the ``review_token`` the
        gateway gave with it: the sandbox's policy gets its rule. The answer has
        the gateway's ``policy_version`` and ``policy_hash``. The token is never
        in an error's text."""
        pb = stubs()[1]
        return self.rpc(
            "ApproveDraftChunk",
            pb.ApproveDraftChunkRequest(
                workspace_scope=self.selector(workspace),
                sandbox=name,
                chunk_id=chunk_id,
                review_token=review_token,
                request_id=request_id,
            ),
            scrub=review_token or None,
        )

    def edit_draft(
        self,
        workspace: str,
        name: str,
        chunk_id: str,
        proposed_rule: Any,
        *,
        request_id: str = "",
    ) -> None:
        """Replace the proposed rule of a pending chunk (``EditDraftChunk``),
        for instance to narrow its ``allowed_ips``. Its ``review_token``
        changes: read the chunk again before an approval."""
        pb = stubs()[1]
        self.rpc(
            "EditDraftChunk",
            pb.EditDraftChunkRequest(
                workspace_scope=self.selector(workspace),
                sandbox=name,
                chunk_id=chunk_id,
                proposed_rule=proposed_rule,
                request_id=request_id,
            ),
        )

    def reject_draft(
        self,
        workspace: str,
        name: str,
        chunk_id: str,
        reason: str,
        *,
        request_id: str = "",
    ) -> None:
        """Reject one chunk (``RejectDraftChunk``): the connection stays denied."""
        pb = stubs()[1]
        self.rpc(
            "RejectDraftChunk",
            pb.RejectDraftChunkRequest(
                workspace_scope=self.selector(workspace),
                sandbox=name,
                chunk_id=chunk_id,
                reason=reason,
                request_id=request_id,
            ),
        )

    def watch_drafts(
        self, workspace: str, name: str, *, after_cursor: str = ""
    ) -> DraftWatch:
        """Follow the sandbox's events (``WatchSandbox`` with ``follow_events``)
        from ``after_cursor`` (empty: from now): a ``DraftWatch``, whose
        iteration gives the cursor of each draft update. A stream has no
        deadline: ``close`` ends it."""
        pb = stubs()[1]
        call = self.stub().WatchSandbox(
            pb.WatchSandboxRequest(
                workspace_scope=self.selector(workspace),
                sandbox=name,
                follow_events=True,
                resume_after_cursor=after_cursor,
            )
        )
        return DraftWatch(call, after_cursor)

    # -- providers --------------------------------------------------------------------

    def create_provider(
        self,
        workspace: str,
        name: str,
        *,
        profile: str,
        credentials: dict[str, str],
        labels: Mapping[str, str],
        annotations: Mapping[str, str] | None = None,
        scrub: str,
    ) -> None:
        """A provider of ``profile`` with ``credentials`` (variable -> value). The
        values go to the gateway in this call only; ``scrub`` is kept out of
        an error's text."""
        pb, d = stubs()[1], stubs()[3]
        self.rpc(
            "CreateProvider",
            pb.CreateProviderRequest(
                workspace_scope=self.selector(workspace),
                provider=d.Provider(
                    metadata=d.ObjectMeta(
                        name=name, labels=labels, annotations=annotations or {}
                    ),
                    type=profile,
                    profile_workspace=workspace,
                    credentials=credentials,
                ),
            ),
            scrub=scrub,
        )

    def update_provider(
        self,
        workspace: str,
        name: str,
        *,
        profile: str,
        credentials: dict[str, str],
        scrub: str,
    ) -> None:
        """New values of a provider's credentials (``UpdateProvider``). A
        sandbox that holds the provider applies them in a few seconds; a
        credential with a stable placeholder keeps its placeholder, so its
        processes that run get the new value. ``RotateProviderCredential``
        takes no value: it starts a refresh that the gateway owns."""
        pb, d = stubs()[1], stubs()[3]
        self.rpc(
            "UpdateProvider",
            pb.UpdateProviderRequest(
                workspace_scope=self.selector(workspace),
                provider=d.Provider(
                    metadata=d.ObjectMeta(name=name),
                    type=profile,
                    profile_workspace=workspace,
                    credentials=credentials,
                ),
            ),
            scrub=scrub,
        )

    def providers(self, workspace: str, selector: str) -> list[Any]:
        """The providers whose labels match ``selector`` (never a value)."""
        pb = stubs()[1]
        found: list[Any] = []
        token = ""
        while True:
            page = self.rpc(
                "ListProviders",
                pb.ListProvidersRequest(
                    workspace_scope=self.selector(workspace),
                    page_size=100,
                    page_token=token,
                    label_selector=selector,
                ),
            )
            found.extend(page.providers)
            token = page.next_page_token
            if not token:
                return found

    def delete_providers(self, workspace: str, names: Sequence[str]) -> None:
        pb = stubs()[1]
        for name in names:
            try:
                self.rpc(
                    "DeleteProvider",
                    pb.DeleteProviderRequest(
                        workspace_scope=self.selector(workspace),
                        name=name,
                        allow_missing=True,
                    ),
                )
            except OpenShellError as exc:
                if exc.code != "NOT_FOUND":
                    raise

    def provider_profile(self, workspace: str, profile: str) -> Any:
        pb = stubs()[1]
        return self.rpc(
            "GetProviderProfile",
            pb.GetProviderProfileRequest(
                workspace_scope=self.selector(workspace), id=profile
            ),
        ).profile

    def attach(
        self, workspace: str, sandbox: str, provider: str, *, scrub: str | None = None
    ) -> None:
        """Attach ``provider`` to ``sandbox`` and wait until the sandbox applied it."""
        pb = stubs()[1]
        self.rpc(
            "AttachSandboxProvider",
            pb.AttachSandboxProviderRequest(
                workspace_scope=self.selector(workspace),
                sandbox=sandbox,
                provider=provider,
            ),
            scrub=scrub,
        )
        self.wait_provider(workspace, sandbox, provider)

    def detach(self, workspace: str, sandbox: str, provider: str) -> None:
        pb = stubs()[1]
        try:
            self.rpc(
                "DetachSandboxProvider",
                pb.DetachSandboxProviderRequest(
                    workspace_scope=self.selector(workspace),
                    sandbox=sandbox,
                    provider=provider,
                ),
            )
        except OpenShellError as exc:
            if exc.code != "NOT_FOUND" and exc.code not in INVALID_CODES:
                raise  # else not attached any more

    def wait_provider(self, workspace: str, sandbox: str, provider: str) -> None:
        """Until the sandbox has applied the provider: its placeholder is in
        the environment of new processes and its endpoints are allowed."""
        pb = stubs()[1]
        deadline = time.monotonic() + self.ready_timeout
        while True:
            status = self.rpc(
                "GetSandboxProviderStatus",
                pb.GetSandboxProviderStatusRequest(
                    workspace_scope=self.selector(workspace),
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
                raise OpenShellError(
                    f"Provider {provider}: {state} ({reason})", "PROVIDER_FAILED"
                )
            if time.monotonic() >= deadline:
                raise OpenShellError(
                    f"Provider {provider} not applied ({state})", "TIMEOUT"
                )
            self._sleep(0.3)

    # -- commands and processes -----------------------------------------------------

    def exec(
        self,
        workspace: str,
        sandbox: str,
        argv: list[str],
        *,
        env: Mapping[str, str],
        workdir: str = SANDBOX_HOME,
        timeout: float,
    ) -> tuple[int | None, bytes, bytes]:
        """Run a command to its end (``ExecSandbox``): its exit code (None when
        the stream ended with none), stdout and stderr."""
        grpc, pb = stubs()[0], stubs()[1]
        request = pb.ExecSandboxRequest(
            workspace_scope=self.selector(workspace),
            sandbox=sandbox,
            command=argv,
            environment=dict(env),
            workdir=workdir,
            no_login_shell=True,
        )
        out, err, code = bytearray(), bytearray(), None
        try:
            for event in self.stub().ExecSandbox(request, timeout=timeout):
                kind = event.WhichOneof("payload")
                if kind == "stdout":
                    out += event.stdout.data
                elif kind == "stderr":
                    err += event.stderr.data
                elif kind == "exit":
                    code = event.exit.exit_code
        except grpc.RpcError as exc:
            raise call_error("ExecSandbox", exc, None) from None
        return code, bytes(out), bytes(err)

    async def open_process(
        self,
        workspace: str,
        sandbox: str,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
        workdir: str = SANDBOX_HOME,
        tty: bool = False,
        cols: int = 0,
        rows: int = 0,
    ) -> OpenShellProcess:
        """Start ``argv`` under the run wrapper (it and its children are stopped
        on exit, kill and a lost stream). ``env`` is the whole environment the
        call gives (the sandbox adds its own variables)."""
        command = list(argv)
        if not command or not all(
            isinstance(a, str) and "\0" not in a for a in command
        ):
            raise OpenShellError(
                "A process is a non-empty list of strings", "INVALID_ARGUMENT"
            )
        for key, value in env.items():
            if not env_name_ok(key) or not isinstance(value, str) or "\0" in value:
                raise OpenShellError(
                    f"Bad environment variable {key!r}", "INVALID_ARGUMENT"
                )
        if not 0 <= cols < 10000 or not 0 <= rows < 10000:
            raise OpenShellError("Bad terminal size", "INVALID_ARGUMENT")
        marker = uuid.uuid4().hex
        _grpc, pb, pb_grpc, d, _s = stubs()
        selector = d.WorkspaceSelector(workspace=workspace)
        start = pb.ExecSandboxRequest(
            workspace_scope=selector,
            sandbox=sandbox,
            command=["sh", "-c", RUN_SCRIPT, "abi-run", marker, GUARD_SCRIPT, *command],
            environment=dict(env),
            workdir=workdir or SANDBOX_HOME,
            tty=tty,
            cols=cols,
            rows=rows,
            no_login_shell=True,
        )
        stop = pb.ExecSandboxRequest(
            workspace_scope=selector,
            sandbox=sandbox,
            command=["sh", "-c", STOP_SCRIPT, "abi-stop", marker],
            workdir=SANDBOX_HOME,
            no_login_shell=True,
        )
        if self._aio_channel_factory is None:
            # The TLS material is read once, off the event loop.
            await asyncio.to_thread(self.credentials)
        channel = self.aio_channel()
        return OpenShellProcess(
            pb_grpc.OpenShellStub(channel), channel, pb, start, stop, self.timeout
        )


class DraftWatch:
    """The draft updates of one sandbox: a ``WatchSandbox`` stream with
    ``follow_events``. Iterating it gives the stream's cursor at each
    ``draft_policy_update`` (new chunks to read with ``draft_chunks``);
    ``cursor`` is the last cursor of any event, to resume from
    (``resume_after_cursor``). The iteration ends when the stream ends, and
    raises ``OpenShellError`` when it fails. ``close`` (from any thread) ends
    it with no error."""

    def __init__(self, call: Any, cursor: str = "") -> None:
        self._call = call
        self._closed = False
        self.cursor = cursor

    def __iter__(self) -> Iterator[str]:
        grpc = stubs()[0]
        try:
            for event in self._call:
                if event.cursor:
                    self.cursor = event.cursor
                if event.WhichOneof("payload") == "draft_policy_update":
                    yield self.cursor
        except grpc.RpcError as exc:
            if self._closed:
                return
            raise call_error("WatchSandbox", exc) from None

    def close(self) -> None:
        self._closed = True
        self._call.cancel()


@dataclass(frozen=True)
class ProcessOutput:
    """One item of a process's output: bytes of ``stdout`` or ``stderr``, or
    the ``exit`` of the process with its code."""

    stream: Literal["stdout", "stderr", "exit"]
    data: bytes = b""
    exit_code: int | None = None


class OpenShellProcess:
    """One ``ExecSandboxInteractive`` stream: the first message starts the
    process (under its wrapper), then stdin and resizes; stdin's end is the
    stream's half-close.

    ``read`` gives the output in order, then one ``exit`` item, then ``None``;
    a lost stream gives ``None`` with no ``exit`` item. One pump task is the
    only reader of the gRPC stream: it puts the output in a queue that ``read``
    takes from. So a ``read`` that is cancelled (a caller's timeout) loses
    nothing and does not stop the process, and ``kill`` from another task never
    reads the stream at the same time as a reader.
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
        grpc = stubs()[0]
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

    @property
    def done(self) -> bool:
        """The stream is over (the process exited, was killed or was lost)."""
        return self._done.is_set()

    async def write(self, data: bytes) -> None:
        if self._done.is_set() or self._stdin_closed:
            raise OpenShellError("The process's stdin is closed", "CLOSED")
        await self._requests_queue.put(self._pb.ExecSandboxInput(stdin=bytes(data)))

    async def close_stdin(self) -> None:
        if not self._stdin_closed:
            self._stdin_closed = True
            await self._requests_queue.put(None)

    async def resize(self, cols: int, rows: int) -> None:
        if self._done.is_set() or self._stdin_closed:
            raise OpenShellError("The process's stream is closed", "CLOSED")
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
            await asyncio.wait_for(self._done.wait(), self._timeout)
        except asyncio.TimeoutError:
            self._call.cancel()
            await self._done.wait()

    def lose_stream(self) -> None:
        """Drop the stream as a client that went away does (tests)."""
        self._call.cancel()

    async def _signal_stop(self) -> None:
        try:
            async for _event in self._stub.ExecSandbox(
                self._stop, timeout=self._timeout
            ):
                pass
        except Exception as exc:  # noqa: BLE001 - the stream is over either way
            logger.warning("Sandbox process stop failed: %s", type(exc).__name__)
