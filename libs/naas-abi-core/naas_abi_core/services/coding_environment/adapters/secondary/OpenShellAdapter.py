"""OpenShell sandboxes for ``coding_environment`` (adapter key ``openshell``).

Each environment is one OpenShell sandbox, from an image pinned by digest, in
the OpenShell workspace of its ABI workspace. ABI writes the sandbox's whole
policy: files read-write on ``/sandbox`` and ``/tmp`` only, no network except
the configured allow-list, the forge for ``git``, and the endpoints of the
providers attached to it. A credential reaches a sandbox as an OpenShell
provider: its processes see a placeholder (``openshell:resolve:env:...``) that
the sandbox proxy replaces on the way out, at the provider's endpoints only.

The gateway client (gRPC, mTLS, sandboxes, policy, providers, process streams
under their wrapper) is ``naas_abi_sdk.openshell``, which the enrolled
machine's node shares: the ``openshell`` extra of ``naas-abi-core`` installs
``naas-abi-sdk[openshell]``, which pins the ``openshell`` package exactly (its
stubs are the private module ``openshell._proto``), imported on first use.
This adapter keeps what is ABI's: tenancy, names and labels, templates, the
clone, grants, and the port's errors. Its identity is one mTLS client
certificate; the CA, the certificate and the key are secrets, read by name from
the secret service (``use_secrets``) and never kept in the configuration.
Ownership and lists are read from the gateway (labels and annotations), so
another process or a restart finds them.

See ``coding_environment/AGENTS.md``, "OpenShell sandboxes".
"""

from __future__ import annotations

import base64
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from naas_abi_core import logger
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    InvalidContentError,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyComposer import (
    compose,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    PUBLIC_ADDRESSES,
    SOURCE_ABI,
    SOURCE_PLATFORM,
    ComposedSandboxPolicy,
    HostPattern,
    Placement,
    PolicyBase,
    PolicyRule,
    SandboxPolicySource,
    SandboxPolicyWriter,
    check_pattern,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    DEFAULT_PROCESS_ENVIRONMENT,
    GIT_BOT_TOKEN,
    GIT_CREDENTIAL_KINDS,
    GIT_REPO_TOKEN,
    GIT_USER_TOKEN,
    PHASE_ERROR,
    PHASE_PROVISIONING,
    PHASE_RUNNING,
    PHASE_STOPPED,
    AccessDeniedError,
    CodingEnvironmentError,
    CredentialGrant,
    GitCredential,
    GitGrant,
    GitLoan,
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
    branch_name_ok,
    env_name_ok,
    repository_folder,
    split_repository,
)
from naas_abi_core.services.secret.SecretPorts import SECRET_KEY_PATTERN
from naas_abi_sdk.openshell.client import (
    GIT_ACCESS,
    GIT_BINARY,
    GIT_CLOSED,
    GIT_RULE,
    INVALID_CODES,
    PROCESS_MARKER_ENV,
    PROFILES_DIR,
    SANDBOX_HOME,
    EgressRule,
    OpenShellClient,
    OpenShellError,
    OpenShellProcess,
    call_error,
    egress_rules,
    image_reference_ok,
    label_value,
    load_profiles,
    named_rules,
    policy_of,
    random_name,
    short_name,
    stubs,
)

__all__ = [
    "AGENT_BINARIES",
    "FORGE_GIT_PROFILE_PREFIX",
    "GIT_PROFILE",
    "GIT_TOKEN_ENV",
    "MCP_KEY_ENV",
    "MCP_PROFILE",
    "PROCESS_MARKER_ENV",
    "PROFILES_DIR",
    "OpenShellAdapter",
    "OpenShellEgressRule",
    "OpenShellForge",
    "OpenShellTemplate",
    "image_reference_ok",
]

#: Provider profile of the forge's git credential, and the variable that holds
#: its placeholder in the sandbox.
GIT_PROFILE = "abi-forgejo-git"
GIT_TOKEN_ENV = "ABI_GIT_TOKEN"
#: The provider profile of a named forge's git credential: this prefix and the
#: forge's name (``abi-git-github``).
FORGE_GIT_PROFILE_PREFIX = "abi-git-"

#: Provider profile of ABI's MCP endpoint (an agent session's key), and the
#: variable that holds its placeholder in the sandbox.
MCP_PROFILE = "abi-mcp"
MCP_KEY_ENV = "ABI_MCP_KEY"
#: The agent programs of ABI's image (``docker/images/agent-sandbox``): the
#: binaries that may reach ABI's MCP endpoint.
AGENT_BINARIES = (
    "/usr/local/bin/claude",
    "/usr/local/bin/codex",
    "/usr/local/bin/opencode",
)
_PLACEHOLDER = re.compile(r"openshell:resolve:env:[A-Za-z0-9_]{1,200}")

#: One host of the configured allow-list (``naas_abi_sdk.openshell.EgressRule``).
OpenShellEgressRule = EgressRule

# Labels select (their values are label-safe, or a hash); annotations keep
# the raw ABI values.
LABEL_MANAGED = "abi.managed"
LABEL_ORG = "abi.org"
LABEL_WORKSPACE = "abi.workspace"
LABEL_OWNER = "abi.owner"
LABEL_ENVIRONMENT = "abi.environment"
LABEL_SANDBOX = "abi.sandbox"
LABEL_KIND = "abi.kind"
LABEL_PURPOSE = "abi.purpose"
LABEL_PROJECT = "abi.project"
ANNOTATION_OWNER = "abi.owner"
ANNOTATION_ORG = "abi.org"
ANNOTATION_WORKSPACE = "abi.workspace"
ANNOTATION_ENVIRONMENT = "abi.environment"
ANNOTATION_TEMPLATE = "abi.template"
ANNOTATION_REPOSITORY = "abi.repository"
# The repositories that the sandbox's git opens, with commas between them, when
# they are not only the one of its clone: also the name that the forge gives it
# now, or the one of a credential that was lent.
ANNOTATION_GIT_REPOSITORIES = "abi.git-repositories"
ANNOTATION_GIT_TOKEN = "abi.git-token"
# The principal whose forge user that token is of (``GitCredential.principal``).
ANNOTATION_GIT_PRINCIPAL = "abi.git-principal"
# The kind of a git provider's credential (``GIT_CREDENTIAL_KINDS``).
ANNOTATION_GIT_KIND = "abi.git-kind"
ANNOTATION_SECRET = "abi.secret"
ANNOTATION_PROFILE = "abi.profile"
ANNOTATION_ENV_VAR = "abi.env-var"
ANNOTATION_PROJECT = "abi.project"
# The hash of the sandbox policy ABI wrote last (the reconcile job compares it).
ANNOTATION_POLICY_HASH = "abi.policy-hash"

# OpenShell names a workspace and a sandbox with a DNS label of at most 19
# characters (``short_name``).
_SHORT_NAME = re.compile(r"[a-z][a-z0-9]{18}")
_GIT_USER = re.compile(r"[A-Za-z0-9._-]{1,64}")

# Clone with the git credential's placeholder: a credential helper gives it
# as the password; git never has the token, and no file holds the token or
# its placeholder.
_CLONE_SCRIPT = r"""set -e
git config --global "credential.$1.helper" "$2"
git config --global "credential.$1.useHttpPath" false
# A link that stays silent for a minute fails the clone.
git -c http.lowSpeedLimit=1 -c http.lowSpeedTime=60 clone --quiet -- "$3" "$4"
# The branch ($5, checked by the service): the remote's, or a new one, cut
# from the first of the branches after it ($6...) that the remote has (none
# given: the default branch).
if [ -n "$5" ]; then
  cd "$4"
  branch=$5
  shift 5
  if git rev-parse --verify --quiet "refs/remotes/origin/$branch" >/dev/null; then
    git checkout --quiet -B "$branch" --track "origin/$branch" --
  elif [ "$#" -eq 0 ]; then
    git checkout --quiet -b "$branch" --
  else
    for from in "$@"; do
      if git rev-parse --verify --quiet "refs/remotes/origin/$from" >/dev/null; then
        git checkout --quiet --no-track -b "$branch" "origin/$from" --
        exit 0
      fi
    done
    echo "abi-clone: the remote has none of the branches to cut $branch from" >&2
    exit 3
  fi
fi
"""

# The person git names in the sandbox ($1: the name, $2: the email), in the
# global configuration. After ``--`` no value is read as an option.
_GIT_IDENTITY_SCRIPT = (
    'git config --global --replace-all -- user.name "$1" && '
    'git config --global --replace-all -- user.email "$2"'
)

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


def _port_error_of(error: OpenShellError) -> Exception:
    """A client error as the port's error (the same text)."""
    message, code = str(error), error.code
    if code == "NOT_FOUND":
        return WorkspaceNotFoundError(message, status=404)
    if code == "ALREADY_EXISTS":
        return WorkspaceNameConflictError(message, status=409)
    if code in ("PERMISSION_DENIED", "UNAUTHENTICATED"):
        return AccessDeniedError(message, status=403)
    if code in INVALID_CODES:
        return InvalidRequestError(message, status=422)
    if code == "UNIMPLEMENTED":
        return NotImplementedError(message)
    if code == "FAILED":
        return ProvisionFailedError(message)
    if code == "TIMEOUT":
        return ProvisionTimeoutError(message)
    return CodingEnvironmentError(message)


def _port_error(method: str, exc: Any, scrub: str | None) -> Exception:
    """A gRPC error as a port error, never with ``scrub`` in its text."""
    return _port_error_of(call_error(method, exc, scrub))


@contextmanager
def _ported() -> Iterator[None]:
    """The client's errors, raised as the port's."""
    try:
        yield
    except OpenShellError as exc:
        raise _port_error_of(exc) from None


@dataclass(frozen=True)
class OpenShellTemplate:
    """A template: an image of ABI's sandboxes, pinned by digest."""

    id: str
    image: str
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
    items: Sequence[EgressRule | Mapping[str, Any]],
) -> list[EgressRule]:
    try:
        return egress_rules(items)
    except ValueError as exc:
        raise InvalidRequestError(str(exc)) from None


def _blocked(
    items: Sequence[HostPattern | Mapping[str, Any]],
) -> tuple[HostPattern, ...]:
    """The platform's blocks: host patterns (``host``, and a ``port`` or
    none for every port), as a ``blocked`` entry of a sandbox policy."""
    found: list[HostPattern] = []
    for index, item in enumerate(items):
        if isinstance(item, HostPattern):
            pattern = item
        elif isinstance(item, Mapping) and set(item) <= {"host", "port"}:
            pattern = HostPattern(host=item.get("host", ""), port=item.get("port"))
        else:
            raise InvalidRequestError(f"blocked[{index}]: a host and a port at most")
        try:
            checked = check_pattern(pattern, f"blocked[{index}]")
        except InvalidContentError as exc:
            raise InvalidRequestError(str(exc)) from None
        if checked not in found:
            found.append(checked)
    return tuple(found)


def _mcp_target(url: str) -> tuple[str, int]:
    """The host and port of ABI's MCP endpoint (``http(s)://host[:port]/...``)."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise InvalidRequestError("The MCP endpoint is an http(s) URL")
    if parts.username or parts.password:
        raise InvalidRequestError("The MCP endpoint's URL holds no credential")
    return parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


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


@dataclass(frozen=True)
class OpenShellForge:
    """A named forge of ``source_control`` (its ``forges:`` name) whose
    repositories sandboxes clone: its git root, as a sandbox reaches it, and
    the key of the secret that holds its bot token, for a forge that mints no
    repository token (GitHub ``auth: token``, GitLab ``repo_tokens: false``)."""

    git_url: str
    token_secret: str | None = None


@dataclass(frozen=True)
class _Forge:
    host: str
    port: int
    base: str
    profile: str
    token_secret: str | None


def _forges(
    items: Mapping[str, OpenShellForge | Mapping[str, Any]],
) -> dict[str, _Forge]:
    found: dict[str, _Forge] = {}
    for name, item in items.items():
        forge = (
            item
            if isinstance(item, OpenShellForge)
            else OpenShellForge(
                git_url=str(item.get("git_url") or ""),
                token_secret=item.get("token_secret") or None,
            )
        )
        if split_repository(f"{name}:o/n") != (name, "o/n"):
            raise InvalidRequestError(
                f"forges: {name!r} is not a forge's name (lowercase letters, "
                "digits and '-', starting with a letter)"
            )
        if forge.token_secret is not None and not SECRET_KEY_PATTERN.fullmatch(
            forge.token_secret
        ):
            raise InvalidRequestError(
                f"forges.{name}: token_secret is a secret's key, never its value"
            )
        target = _git_target(forge.git_url)
        if target is None:
            raise InvalidRequestError(f"forges.{name}: git_url is required")
        found[name] = _Forge(
            host=target[0],
            port=target[1],
            base=target[2],
            profile=f"{FORGE_GIT_PROFILE_PREFIX}{name}",
            token_secret=forge.token_secret,
        )
    return found


def _forge_git_profile(name: str, forge: _Forge) -> dict[str, Any]:
    """The provider profile of a named forge's git credential: as
    ``abi-forgejo-git``, at the forge's host, with a stable placeholder (a
    renewed repository token reaches the git of a running sandbox)."""
    return {
        "id": forge.profile,
        "display_name": f"Git ({name})",
        "description": f"Git clone, fetch and push to the forge {name}",
        "category": "source_control",
        "credentials": [
            {
                "name": "token",
                "description": (
                    "A token for the sandbox's repository, or the forge's bot token"
                ),
                "env_vars": [GIT_TOKEN_ENV],
                "required": True,
                "auth_style": "basic",
                "header_name": "authorization",
                "stable_placeholder": True,
            }
        ],
        "discovery": {"credentials": ["token"]},
        "endpoints": [
            {
                "host": forge.host,
                "port": forge.port,
                "protocol": "rest",
                "enforcement": "enforce",
                # Nothing of use: see ``GIT_CLOSED``. The sandbox's own rule opens
                # its repository.
                "rules": [{"allow": {"method": GIT_CLOSED[0], "path": GIT_CLOSED[1]}}],
            }
        ],
        "binaries": ["/usr/bin/git"],
    }


def opened_repositories(annotations: Mapping[str, str]) -> tuple[str, ...]:
    """The repositories that a sandbox's git opens, from its annotations: none
    without a clone."""
    opened = annotations.get(ANNOTATION_GIT_REPOSITORIES) or annotations.get(
        ANNOTATION_REPOSITORY, ""
    )
    return tuple(repository for repository in opened.split(",") if repository)


def _git_annotations(git: GitCredential) -> dict[str, str]:
    """What a git credential's provider records of it: its kind, its name, and
    whom it was made for."""
    annotations = {ANNOTATION_GIT_KIND: git.kind}
    if git.principal:
        annotations[ANNOTATION_GIT_PRINCIPAL] = git.principal
    if git.kind == GIT_USER_TOKEN:
        # Only a user token is revoked by its name.
        annotations[ANNOTATION_GIT_TOKEN] = git.name
    elif git.kind == GIT_BOT_TOKEN:
        annotations[ANNOTATION_SECRET] = git.name
    return annotations


# The main process of each sandbox, from the image: it reads no file of the
# sandbox's home. The gateway's own choice, a login shell, runs ``~/.profile``.
MAIN_COMMAND = ("/bin/sh", "-c", "exec sleep infinity")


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
        egress: Sequence[EgressRule | Mapping[str, Any]] = (),
        blocked: Sequence[HostPattern | Mapping[str, Any]] = (),
        git_url: str | None = None,
        forges: Mapping[str, OpenShellForge | Mapping[str, Any]] | None = None,
        server_name: str | None = None,
        ready_timeout_seconds: float = 120.0,
        timeout_seconds: float = 30.0,
        clone_timeout_seconds: float = 600.0,
        secret_reader: Callable[[str], str | None] | None = None,
        channel_factory: Callable[[], Any] | None = None,
        aio_channel_factory: Callable[[], Any] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        for key in (ca_cert_secret, client_cert_secret, client_key_secret):
            if not SECRET_KEY_PATTERN.fullmatch(key):
                raise InvalidRequestError(
                    "The gateway's TLS material is named by secret keys, never given"
                )
        self._tls_keys = (ca_cert_secret, client_cert_secret, client_key_secret)
        self._operator_subject: str | None = None
        self._templates = _templates(templates)
        self._egress = _egress(egress)
        self._blocked = _blocked(blocked)
        self._git = _git_target(git_url)
        self._forges = _forges(forges or {})
        self._clone_timeout = clone_timeout_seconds
        self._secret_reader = secret_reader
        self._client = OpenShellClient(
            gateway=gateway,
            tls=self._tls,
            server_name=server_name,
            timeout_seconds=timeout_seconds,
            ready_timeout_seconds=ready_timeout_seconds,
            channel_factory=channel_factory,
            aio_channel_factory=aio_channel_factory,
            **({"sleep": sleep} if sleep is not None else {}),
        )
        self._mcp: tuple[str, int] | None = None
        self._profiles = self._all_profiles()
        self._policy_source: SandboxPolicySource | None = None
        self._policy_writer: SandboxPolicyWriter | None = None

    def use_mcp_endpoint(self, url: str) -> None:
        """ABI's MCP endpoint: new sandboxes may reach it from the agent
        binaries, and its profile (``abi-mcp``) goes to each workspace. A
        workspace made ready before gets the profile at its next use."""
        target = _mcp_target(url)
        if target == self._mcp:
            return
        _egress([EgressRule(host=target[0], port=target[1], binaries=AGENT_BINARIES)])
        self._mcp = target
        self._profiles = self._all_profiles()
        self._client.forget_workspaces()

    def _all_profiles(self) -> list[dict[str, Any]]:
        """ABI's provider profiles (the default forge's and the MCP endpoint's
        with their hosts), and one git profile for each named forge."""
        return [
            *load_profiles(self._git[:2] if self._git else None, mcp=self._mcp),
            *(_forge_git_profile(name, f) for name, f in sorted(self._forges.items())),
        ]

    # -- named forges ---------------------------------------------------------------

    def git_forges(self) -> tuple[str, ...]:
        return tuple(sorted(self._forges))

    def forge_token_secret(self, forge: str) -> str | None:
        found = self._forges.get(forge)
        return found.token_secret if found is not None else None

    def _git_place(self, repository: str) -> tuple[str, str, str]:
        """Where a repository is cloned from: the forge's base URL, the
        provider profile of its git credential, and its path at the forge
        (``<owner>/<name>``)."""
        forge, local = split_repository(repository) or ("", "")
        if not local:
            raise InvalidRequestError(f"Bad repository {repository!r}")
        if not forge:
            if self._git is None:
                raise InvalidRequestError(
                    "Cloning needs the forge (git_url) and a git token"
                )
            return self._git[2], GIT_PROFILE, local
        named = self._forges.get(forge)
        if named is None:
            raise InvalidRequestError(f"This adapter reaches no forge {forge}")
        return named.base, named.profile, local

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

    def _tls(self) -> tuple[bytes, bytes, bytes]:
        """The CA, the certificate and the key, read from the secrets once per
        adapter (the client keeps them: a new certificate needs a restart)."""
        ca, cert, key = (self._pem(name) for name in self._tls_keys)
        return ca, cert, key

    def operator_subject(self) -> str:
        """The subject (common name) of ABI's client certificate: the gateway
        names an mTLS operator's calls with it in its records. '' when it
        cannot be read (logged, without the certificate): read again at the
        next call, as the secret service may not be wired yet. Only a subject
        that was read is kept."""
        if not self._operator_subject:
            subject = ""
            try:
                from cryptography import x509
                from cryptography.x509.oid import NameOID

                certificate = x509.load_pem_x509_certificate(
                    self._pem(self._tls_keys[1])
                )
                names = certificate.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
                subject = str(names[0].value) if names else ""
            except Exception as exc:  # noqa: BLE001 - the records name an unknown identity
                logger.warning(
                    "coding_environment: the subject of the OpenShell client "
                    f"certificate was not read ({type(exc).__name__})"
                )
            self._operator_subject = subject
        return self._operator_subject

    def close(self) -> None:
        self._client.close()

    @property
    def client(self) -> OpenShellClient:
        """The gateway connection, shared with the sandbox policy writer."""
        return self._client

    def _rpc(self, method: str, request: Any, *, scrub: str | None = None) -> Any:
        """One unary call, its gRPC error as a port error. ``scrub`` is a value
        that must not appear in the error."""
        with _ported():
            return self._client.rpc(method, request, scrub=scrub)

    @staticmethod
    def _selector(workspace: str) -> Any:
        return OpenShellClient.selector(workspace)

    # -- OpenShell workspaces -------------------------------------------------------

    def _own_identity(self) -> Any:
        """The gateway's view of the adapter's identity (``GetCurrentUser``)."""
        with _ported():
            return self._client.identity()

    def _is_operator(self) -> bool:
        """An mTLS operator: an admin of every workspace (no membership)."""
        with _ported():
            return self._client.is_operator()

    def _ensure_workspace(self, organization: str, workspace: str) -> str:
        """The OpenShell workspace of an ABI workspace: made, with the adapter's
        identity as its admin (unless it is an operator), and ABI's provider
        profiles in it."""
        with _ported():
            return self._client.ensure_workspace(
                short_name("w", organization, workspace),
                labels={
                    LABEL_MANAGED: "true",
                    LABEL_ORG: label_value(organization or "-"),
                    LABEL_WORKSPACE: label_value(workspace or "-"),
                },
                profiles=self._profiles,
            )

    # -- names ---------------------------------------------------------------------

    @classmethod
    def parse_environment(cls, workspace_id: str) -> tuple[str, str]:
        """An environment id as its OpenShell workspace and sandbox names, or
        ``WorkspaceNotFoundError``."""
        return cls._parse(workspace_id)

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

    def _git_rules(self, repositories: Sequence[str]) -> list[PolicyRule]:
        """What ``/usr/bin/git`` opens: ``repositories`` alone, each at its own
        forge (``abi_git`` for the default one, ``abi_git_<forge>`` for a named
        one). A forge that this adapter does not know opens nothing. With no
        repository, the default forge's rule is there for people to read, and
        opens nothing."""
        opened: dict[str, list[str]] = {}
        for repository in repositories:
            forge, local = split_repository(repository) or ("", "")
            if local and local not in opened.setdefault(forge, []):
                opened[forge].append(local)
        rules = []
        for forge, paths in (opened or {"": []}).items():
            if forge:
                named = self._forges.get(forge)
                place = (named.host, named.port) if named is not None else None
            else:
                place = self._git[:2] if self._git is not None else None
            if place is None:
                continue
            rules.append(
                PolicyRule(
                    name=f"{GIT_RULE}_{forge}" if forge else GIT_RULE,
                    host=place[0],
                    port=place[1],
                    binaries=(GIT_BINARY,),
                    access=GIT_ACCESS,
                    source=SOURCE_ABI,
                    note="" if paths else "Only the repository of each sandbox",
                    repositories=tuple(paths),
                )
            )
        return rules

    def policy_base(self, repositories: Sequence[str] = ()) -> PolicyBase:
        """What a sandbox gets before the sandbox policy documents: the
        configured ``egress`` (the platform's, which a ``blocked`` entry
        removes), ABI's MCP endpoint for the agent binaries and, for
        ``/usr/bin/git``, ``repositories`` at their forges (ABI's own, which no
        entry removes), and the configured ``blocked`` patterns (the platform's
        blocks)."""
        mcp = (
            [
                EgressRule(
                    host=self._mcp[0],
                    port=self._mcp[1],
                    binaries=AGENT_BINARIES,
                    name="abi_mcp",
                )
            ]
            if self._mcp is not None
            else []
        )
        rules = named_rules([*self._egress, *mcp])
        platform = len(self._egress)
        return PolicyBase(
            rules=(
                *(
                    PolicyRule(
                        name=rule.name,
                        host=rule.host,
                        port=rule.port,
                        binaries=rule.binaries,
                        protocol=rule.protocol,
                        access=rule.access,
                        source=SOURCE_PLATFORM if index < platform else SOURCE_ABI,
                        repositories=rule.repositories,
                    )
                    for index, rule in enumerate(rules)
                ),
                *self._git_rules(repositories),
            ),
            blocked=self._blocked,
        )

    @staticmethod
    def policy_message(policy: ComposedSandboxPolicy) -> Any:
        """The whole OpenShell policy of a composed one: files read-write on
        /sandbox and /tmp, the network rules of ``policy``. A ``public_only``
        rule gets ``allowed_ips``: the public addresses, so its host never
        reaches a private one (OpenShell 0.1.10 lets a name through to a
        private address when a rule names no addresses). The attached
        providers add their own endpoints for their binaries."""
        return policy_of(
            [
                EgressRule(
                    host=rule.host,
                    port=rule.port,
                    binaries=rule.binaries,
                    protocol=rule.protocol,
                    access=rule.access,
                    name=rule.name,
                    allowed_ips=PUBLIC_ADDRESSES if rule.public_only else (),
                    repositories=rule.repositories,
                )
                for rule in policy.rules
            ]
        )

    def composed_policy(
        self, placement: Placement, repositories: Sequence[str] = ()
    ) -> ComposedSandboxPolicy:
        """The policy of a new sandbox at ``placement`` whose git opens
        ``repositories``: the sandbox policy service's (``use_sandbox_policy``),
        else the base alone."""
        if self._policy_source is not None:
            return self._policy_source.policy_for(placement, repositories)
        return compose(self.policy_base(repositories))

    def policy(self) -> Any:
        """The whole policy of a new sandbox with no sandbox policy document:
        files read-write on /sandbox and /tmp, no network but the allow-list and
        ABI's MCP endpoint."""
        return self.policy_message(compose(self.policy_base()))

    def use_sandbox_policy(self, source: SandboxPolicySource) -> None:
        self._policy_source = source

    def sandbox_policy_writer(self) -> SandboxPolicyWriter:
        if self._policy_writer is None:
            from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellSandboxPolicyWriter import (
                OpenShellSandboxPolicyWriter,
            )

            self._policy_writer = OpenShellSandboxPolicyWriter(self)
        return self._policy_writer

    def sandbox_started(
        self, *, workspace_id: str, repositories: Sequence[str] | None = None
    ) -> bool:
        source = self._policy_source
        if source is not None:
            return source.sandbox_started(workspace_id, repositories)
        if repositories is None:
            return True  # nobody else changes the policy of a sandbox
        try:
            return self._write_policy(workspace_id, repositories)
        except Exception as exc:  # noqa: BLE001 - the start goes on
            logger.warning(
                f"coding_environment: the policy of {workspace_id} was not written "
                f"({type(exc).__name__})"
            )
            return False

    def _write_policy(self, workspace_id: str, repositories: Sequence[str]) -> bool:
        """With no policy service: the base alone, for ``repositories``."""
        writer = self.sandbox_policy_writer()
        live = writer.sandbox(workspace_id)
        if live is None:
            return False
        composed = compose(self.policy_base(repositories))
        if live.policy_hash != composed.hash:
            writer.write(replace(live, repositories=tuple(repositories)), composed)
        return True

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
        image = self._image(request.template_id)
        if not request.owner:
            raise AccessDeniedError("A sandbox has an owner")
        place: tuple[str, str, str] | None = None
        if request.repository is not None:
            place = self._git_place(request.repository)
            if request.git is None:
                raise InvalidRequestError(
                    "Cloning needs the forge (git_url) and a git token"
                )
        if request.git is not None and (
            not _GIT_USER.fullmatch(request.git.username)
            or request.git.kind not in GIT_CREDENTIAL_KINDS
        ):
            raise InvalidRequestError("Bad git user name")
        if request.branch is not None and (
            request.repository is None or not branch_name_ok(request.branch)
        ):
            raise InvalidRequestError("A branch is a valid name, with a repository")
        if request.cut_from and (
            request.branch is None
            or not all(branch_name_ok(b) for b in request.cut_from)
        ):
            raise InvalidRequestError("A branch is cut from valid branch names")
        workspace = self._ensure_workspace(request.organization, request.workspace)
        sandbox = self._sandbox_name(request)
        if self._sandbox(workspace, sandbox) is not None:
            raise WorkspaceNameConflictError(
                f"Workspace '{request.name}' already exists"
            )
        labels = {
            LABEL_MANAGED: "true",
            LABEL_ORG: label_value(request.organization or "-"),
            LABEL_WORKSPACE: label_value(request.workspace or "-"),
            LABEL_OWNER: label_value(request.owner),
            LABEL_ENVIRONMENT: label_value(request.name),
        }
        if request.purpose:
            labels[LABEL_PURPOSE] = label_value(request.purpose)
        project = self._project(request)
        opened = (
            (request.git_repositories or (request.repository,))
            if request.repository is not None
            else ()
        )
        if project:
            labels[LABEL_PROJECT] = label_value(project)
        try:
            composed = self.composed_policy(
                Placement(
                    organization=request.organization,
                    workspace=request.workspace,
                    project=project,
                ),
                opened,
            )
        except CodingEnvironmentError:
            raise
        except Exception as exc:  # the store's error, as the port's
            raise ProvisionFailedError(
                f"The sandbox policy of {sandbox} was not composed "
                f"({type(exc).__name__}): try again"
            ) from exc
        annotations = {
            ANNOTATION_OWNER: request.owner,
            ANNOTATION_ORG: request.organization,
            ANNOTATION_WORKSPACE: request.workspace,
            ANNOTATION_ENVIRONMENT: request.name,
            ANNOTATION_TEMPLATE: request.template_id,
            ANNOTATION_POLICY_HASH: composed.hash,
        }
        if project:
            annotations[ANNOTATION_PROJECT] = project
        if request.repository:
            annotations[ANNOTATION_REPOSITORY] = request.repository
        if opened and opened != (request.repository,):
            annotations[ANNOTATION_GIT_REPOSITORIES] = ",".join(opened)
        made: list[str] = []  # the providers this call made
        created = False
        try:
            with _ported():
                providers = []
                if request.git is not None and place is not None:
                    git_provider = random_name("g")
                    self._client.create_provider(
                        workspace,
                        git_provider,
                        profile=place[1],
                        credentials={GIT_TOKEN_ENV: request.git.token},
                        labels={
                            LABEL_MANAGED: "true",
                            LABEL_SANDBOX: sandbox,
                            LABEL_KIND: "git",
                        },
                        annotations=_git_annotations(request.git),
                        scrub=request.git.token,
                    )
                    made.append(git_provider)
                    providers.append(git_provider)
                self._client.create_sandbox(
                    workspace,
                    sandbox,
                    image=image,
                    policy=self.policy_message(composed),
                    providers=providers,
                    labels=labels,
                    annotations=annotations,
                    command=MAIN_COMMAND,
                )
                created = True
                self._client.wait_ready(workspace, sandbox)
                for provider in providers:
                    self._client.wait_provider(workspace, sandbox, provider)
            if request.repository is not None and request.git is not None:
                self._clone(
                    workspace,
                    sandbox,
                    request.repository,
                    request.git.username,
                    request.branch,
                    request.cut_from,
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

    @staticmethod
    def _project(request: SandboxRequest) -> str:
        """The work project of a request: a project is in a workspace."""
        return request.project if request.workspace else ""

    @classmethod
    def _sandbox_name(cls, request: SandboxRequest) -> str:
        """The sandbox of an owner's environment name in its ABI workspace,
        and in its work project when the request names one: the same name in
        two projects is two sandboxes, each with its project's policy."""
        parts = [request.organization, request.workspace, request.owner, request.name]
        project = cls._project(request)
        if project:
            parts.append(f"project:{project}")
        return short_name("e", *parts)

    def find_sandbox(self, request: SandboxRequest) -> WorkspaceStatus | None:
        workspace = short_name("w", request.organization, request.workspace)
        found = self._sandbox(workspace, self._sandbox_name(request))
        annotations = found.metadata.annotations if found is not None else {}
        if (
            found is None
            or annotations.get(ANNOTATION_OWNER) != request.owner
            # Never another project's sandbox: its policy is that project's.
            or annotations.get(ANNOTATION_PROJECT, "") != self._project(request)
        ):
            return None
        return self._status(workspace, found)

    def _clone(
        self,
        workspace: str,
        sandbox: str,
        repository: str,
        username: str,
        branch: str | None = None,
        cut_from: Sequence[str] = (),
    ) -> None:
        base, _profile, local = self._git_place(repository)
        name = repository_folder(repository)
        helper = (
            '!f() { test "$1" = get || exit 0; echo username='
            + username
            + '; echo "password=$'
            + GIT_TOKEN_ENV
            + '"; }; f'
        )
        with _ported():
            code, _out, err = self._client.exec(
                workspace,
                sandbox,
                [
                    "sh",
                    "-c",
                    _CLONE_SCRIPT,
                    "abi-clone",
                    base,
                    helper,
                    f"{base}/{local}.git",
                    f"{SANDBOX_HOME}/{name}",
                    branch or "",
                    *(cut_from if branch else ()),
                ],
                env=DEFAULT_PROCESS_ENVIRONMENT,
                timeout=self._clone_timeout,
            )
        if code != 0:
            tail = err.decode(errors="replace").strip()[-500:]
            raise ProvisionFailedError(f"Clone of {repository} failed ({code}): {tail}")

    def start(
        self, *, workspace_id: str, params: dict[str, str] | None = None
    ) -> WorkspaceStatus:
        workspace, sandbox = self._parse(workspace_id)
        try:
            with _ported():
                self._client.import_profiles(workspace, self._profiles)
        except CodingEnvironmentError as exc:
            # The sandbox starts all the same: its files and its other hosts
            # do not need the profile. A grant of it or a new sandbox is refused.
            logger.warning(
                f"coding_environment: {workspace_id} starts with the provider "
                f"profiles that the gateway holds: {exc}"
            )
        with _ported():
            self._client.start_sandbox(workspace, sandbox)
        return self.get_status(workspace_id=workspace_id)

    def stop(self, *, workspace_id: str) -> WorkspaceStatus:
        workspace, sandbox = self._parse(workspace_id)
        with _ported():
            self._client.stop_sandbox(workspace, sandbox)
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
        try:
            providers = sorted(
                {p.metadata.name for p in self._providers(workspace, sandbox)}
                | set(made)
            )
        except WorkspaceNotFoundError:
            providers = list(made)
        if sandbox_made:
            with _ported():
                self._client.delete_sandbox(workspace, sandbox)
        self._delete_providers(workspace, providers)

    def _delete_providers(self, workspace: str, providers: list[str]) -> None:
        with _ported():
            self._client.delete_providers(workspace, providers)

    # -- the port: reads --------------------------------------------------------------------

    def _sandbox(self, workspace: str, sandbox: str) -> Any | None:
        with _ported():
            found = self._client.sandbox(workspace, sandbox)
        if found is None or found.metadata.labels.get(LABEL_MANAGED) != "true":
            return None  # not there, or not ABI's
        return found

    def _providers(
        self, workspace: str, sandbox: str, kind: str | None = None
    ) -> list[Any]:
        selector = f"{LABEL_MANAGED}=true,{LABEL_SANDBOX}={sandbox}"
        if kind:
            selector += f",{LABEL_KIND}={kind}"
        with _ported():
            return self._client.providers(workspace, selector)

    def _status(self, workspace: str, found: Any) -> WorkspaceStatus:
        pb = stubs()[1]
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
            purpose=meta.labels.get(LABEL_PURPOSE, ""),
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
            selector += f",{LABEL_OWNER}={label_value(owner)}"
        statuses = []
        with _ported():
            for workspace in self._client.workspaces(f"{LABEL_MANAGED}=true"):
                for found in self._client.sandboxes(workspace, selector):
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
        with _ported():
            lines = self._client.logs(workspace, sandbox, 200)
        return [f"{line.level} {line.target}: {line.message}".strip() for line in lines]

    def get_access(
        self, *, workspace_id: str, user_id: str, app_slug: str
    ) -> WorkspaceAccess:
        raise NotImplementedError(
            "An OpenShell sandbox has no editor URL: use open_process"
        )

    # -- credentials ----------------------------------------------------------------------

    def grant_credential(
        self,
        *,
        workspace_id: str,
        profile: str,
        value: str,
        label: str,
        env_var: str | None = None,
    ) -> CredentialGrant:
        workspace, sandbox = self._parse(workspace_id)
        if self._sandbox(workspace, sandbox) is None:
            raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found")
        if not value:
            raise InvalidRequestError("An empty secret is not granted")
        try:
            found = self._provider_profile(workspace, profile)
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
        provider = random_name("c")
        with _ported():
            self._client.create_provider(
                workspace,
                provider,
                profile=profile,
                credentials={env_var: value},
                labels={
                    LABEL_MANAGED: "true",
                    LABEL_SANDBOX: sandbox,
                    LABEL_KIND: "grant",
                },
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
        with _ported():
            self._client.attach(workspace, sandbox, provider, scrub=scrub)

    def _detach(self, workspace: str, sandbox: str, provider: str) -> None:
        with _ported():
            self._client.detach(workspace, sandbox, provider)

    def _provider_profile(self, workspace: str, profile: str) -> Any:
        """A provider profile of the workspace. One of ABI's is put right
        first: the workspace can hold an old one, or none (the MCP endpoint's,
        set after the workspace was made; a restored gateway). Only this one:
        a refusal of another profile stops no grant."""
        with _ported():
            self._client.import_profiles(
                workspace, [p for p in self._profiles if p.get("id") == profile]
            )
            return self._client.provider_profile(workspace, profile)

    def refresh_profiles(self) -> int:
        """ABI's provider profiles in each of ABI's workspaces on the gateway:
        each one is read at each run, and written when it is not ABI's present
        one (a host name of the forge or of ABI's API that changed, another
        writer, a restored gateway). So the sandboxes that run get the new
        ones with no start and no grant. The number of workspaces that did not
        take them: the next run tries again."""
        profiles, failed = self._profiles, 0
        with _ported():
            workspaces = self._client.workspaces(f"{LABEL_MANAGED}=true")
        for workspace in workspaces:
            try:
                with _ported():
                    self._client.import_profiles(workspace, profiles)
            except Exception as exc:  # noqa: BLE001 - the next workspace goes on
                failed += 1
                logger.warning(
                    f"coding_environment: the provider profiles of workspace "
                    f"{workspace} are not ABI's present ones: {exc}"
                )
        return failed

    def _grant(self, workspace: str, sandbox: str, provider: str) -> Any:
        """A credential grant of the sandbox (``grant_credential``'s provider),
        or ``WorkspaceNotFoundError``: never another sandbox's provider."""
        for found in self._providers(workspace, sandbox, kind="grant"):
            if found.metadata.name == provider:
                return found
        raise WorkspaceNotFoundError(f"Credential {provider} not found")

    def update_credential(
        self, *, workspace_id: str, provider: str, value: str
    ) -> None:
        workspace, sandbox = self._parse(workspace_id)
        if not value:
            raise InvalidRequestError("An empty credential is not granted")
        found = self._grant(workspace, sandbox, provider)
        env_var = found.metadata.annotations.get(ANNOTATION_ENV_VAR, "")
        with _ported():
            self._client.update_provider(
                workspace,
                provider,
                profile=found.type,
                credentials={env_var: value},
                scrub=value,
            )
        logger.info(
            f"coding_environment: credential {provider} of {workspace_id} has a new "
            f"value ({env_var})"
        )

    def revoke_credential(self, *, workspace_id: str, provider: str) -> bool:
        try:
            workspace, sandbox = self._parse(workspace_id)
            self._grant(workspace, sandbox, provider)
        except WorkspaceNotFoundError:
            return False  # gone already, with its sandbox or before
        try:
            self._detach(workspace, sandbox, provider)
        except WorkspaceNotFoundError:
            pass  # its sandbox is gone, or gave it up: the provider goes too
        self._delete_providers(workspace, [provider])
        return True

    def credential_grants(self, *, workspace_id: str) -> list[CredentialGrant]:
        try:
            workspace, sandbox = self._parse(workspace_id)
            found = self._providers(workspace, sandbox, kind="grant")
        except WorkspaceNotFoundError:
            return []
        grants = []
        for provider in found:
            annotations = provider.metadata.annotations
            env_var = annotations.get(ANNOTATION_ENV_VAR, "")
            grants.append(
                CredentialGrant(
                    workspace_id=workspace_id,
                    provider=provider.metadata.name,
                    profile=annotations.get(ANNOTATION_PROFILE, "") or provider.type,
                    env_vars=(env_var,) if env_var else (),
                )
            )
        return grants

    def credential_placeholder(self, *, workspace_id: str, env_var: str) -> str:
        workspace, sandbox = self._parse(workspace_id)
        if not env_name_ok(env_var):
            raise InvalidRequestError(f"Bad environment variable {env_var!r}")
        with _ported():
            code, out, _err = self._client.exec(
                workspace,
                sandbox,
                ["printenv", "--", env_var],
                env=DEFAULT_PROCESS_ENVIRONMENT,
                timeout=30,
            )
        shown = out.decode(errors="replace").strip()
        if code != 0 or not _PLACEHOLDER.fullmatch(shown):
            # Never the text: a value that is not a placeholder may be a secret.
            raise CodingEnvironmentError(
                f"The sandbox {workspace_id} has no placeholder in {env_var}"
            )
        return shown

    def set_git_identity(self, *, workspace_id: str, name: str, email: str) -> bool:
        workspace, sandbox = self._parse(workspace_id)
        with _ported():
            code, _out, _err = self._client.exec(
                workspace,
                sandbox,
                ["sh", "-c", _GIT_IDENTITY_SCRIPT, "abi-git-identity", name, email],
                env=DEFAULT_PROCESS_ENVIRONMENT,
                timeout=30,
            )
        return bool(code == 0)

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

    def git_grant(self, *, workspace_id: str) -> GitGrant | None:
        try:
            workspace, sandbox = self._parse(workspace_id)
            found = self._sandbox(workspace, sandbox)
            providers = self._providers(workspace, sandbox, kind="git")
        except WorkspaceNotFoundError:
            return None
        repository = (
            found.metadata.annotations.get(ANNOTATION_REPOSITORY, "") if found else ""
        )
        if not repository or not providers:
            return None
        provider = providers[0]
        annotations = provider.metadata.annotations
        # A provider made before the kinds: a user token when it has a name.
        kind = annotations.get(ANNOTATION_GIT_KIND) or (
            GIT_USER_TOKEN if annotations.get(ANNOTATION_GIT_TOKEN) else ""
        )
        return GitGrant(
            repository=repository, kind=kind, provider=provider.metadata.name
        )

    def starts_alone(self, *, workspace_id: str) -> bool:
        workspace, sandbox = self._parse(workspace_id)
        with _ported():
            found = self._sandbox(workspace, sandbox)
        if found is None:
            raise WorkspaceNotFoundError(f"Sandbox {sandbox} not found")
        # The gateway's record: no process of the sandbox can change it.
        return tuple(found.spec.command) == MAIN_COMMAND

    def cloned_repository(self, *, workspace_id: str) -> str | None:
        try:
            workspace, sandbox = self._parse(workspace_id)
            found = self._sandbox(workspace, sandbox)
        except WorkspaceNotFoundError:
            return None
        if found is None:
            return None
        return found.metadata.annotations.get(ANNOTATION_REPOSITORY) or None

    def update_git_credential(self, *, workspace_id: str, token: str) -> None:
        workspace, _sandbox = self._parse(workspace_id)
        if not token:
            raise InvalidRequestError("An empty credential is not granted")
        grant = self.git_grant(workspace_id=workspace_id)
        if grant is None or grant.kind != GIT_REPO_TOKEN:
            raise WorkspaceNotFoundError(
                f"The sandbox {workspace_id} has no repository token to renew"
            )
        _base, profile, _local = self._git_place(grant.repository)
        with _ported():
            self._client.update_provider(
                workspace,
                grant.provider,
                profile=profile,
                credentials={GIT_TOKEN_ENV: token},
                scrub=token,
            )
        logger.info(f"coding_environment: the git token of {workspace_id} is renewed")

    def attach_git_credential(
        self,
        *,
        workspace_id: str,
        repository: str,
        git: GitCredential,
        repositories: Sequence[str] = (),
    ) -> GitLoan:
        workspace, sandbox = self._parse(workspace_id)
        base, profile, local = self._git_place(repository)
        found = self._sandbox(workspace, sandbox)
        if found is None:
            raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found")
        if (
            not _GIT_USER.fullmatch(git.username)
            or git.kind not in GIT_CREDENTIAL_KINDS
        ):
            raise InvalidRequestError("Bad git user name")
        # One provider a variable: an earlier one leaves the sandbox first.
        self.detach_git_credential(workspace_id=workspace_id)
        self._provider_profile(workspace, profile)
        self._open_for_loan(
            workspace_id,
            opened_repositories(found.metadata.annotations),
            repository,
            tuple(repositories),
        )
        provider = random_name("g")
        with _ported():
            self._client.create_provider(
                workspace,
                provider,
                profile=profile,
                credentials={GIT_TOKEN_ENV: git.token},
                labels={
                    LABEL_MANAGED: "true",
                    LABEL_SANDBOX: sandbox,
                    LABEL_KIND: "git",
                },
                annotations=_git_annotations(git),
                scrub=git.token,
            )
        try:
            self._attach(workspace, sandbox, provider, scrub=git.token)
        except BaseException:
            self._detach(workspace, sandbox, provider)
            self._delete_providers(workspace, [provider])
            raise
        logger.info(
            f"coding_environment: a git credential for {repository} is lent to "
            f"{workspace_id}"
        )
        return GitLoan(
            workspace_id=workspace_id,
            provider=provider,
            url=f"{base}/{local}.git",
            username=git.username,
            env_var=GIT_TOKEN_ENV,
        )

    def _open_for_loan(
        self,
        workspace_id: str,
        opened: tuple[str, ...],
        repository: str,
        names: tuple[str, ...],
    ) -> None:
        """Before a credential for ``repository`` comes in: the sandbox's git opens
        the names of that repository, and no other. With no ``names`` (the forge did
        not say), what it opens stays when ``repository`` is in it. Always asked,
        also when ``opened`` is what is wanted: a sandbox of an earlier version names
        its repository and its rule opens the whole forge, and a start goes on when
        its policy was not written. Nothing is written when the sandbox holds the
        policy. The wait for the credential's provider is also the wait for this
        policy: the sandbox loads the two together."""
        wanted = names or (opened if repository in opened else (repository,))
        if not self.sandbox_started(workspace_id=workspace_id, repositories=wanted):
            raise CodingEnvironmentError(
                f"The network policy of {workspace_id} was not written for {repository}"
            )

    def detach_git_credential(self, *, workspace_id: str) -> bool:
        try:
            workspace, sandbox = self._parse(workspace_id)
            found = self._providers(workspace, sandbox, kind="git")
        except WorkspaceNotFoundError:
            return False
        for provider in found:
            self._detach(workspace, sandbox, provider.metadata.name)
        return bool(found)

    def git_token_principals(self, *, workspace_id: str) -> dict[str, str]:
        try:
            workspace, sandbox = self._parse(workspace_id)
            found = self._providers(workspace, sandbox, kind="git")
        except WorkspaceNotFoundError:
            return {}
        return {
            a[ANNOTATION_GIT_TOKEN]: a[ANNOTATION_GIT_PRINCIPAL]
            for a in (p.metadata.annotations for p in found)
            if a.get(ANNOTATION_GIT_TOKEN) and a.get(ANNOTATION_GIT_PRINCIPAL)
        }

    def git_credential_holders(self, *, workspace_id: str) -> set[str]:
        try:
            workspace, sandbox = self._parse(workspace_id)
            found = self._providers(workspace, sandbox, kind="git")
        except WorkspaceNotFoundError:
            return set()
        holders = (p.metadata.annotations.get(ANNOTATION_GIT_PRINCIPAL) for p in found)
        return {holder for holder in holders if holder}

    def forget_git_credential(self, *, workspace_id: str) -> None:
        try:
            workspace, sandbox = self._parse(workspace_id)
            found = self._providers(workspace, sandbox, kind="git")
        except WorkspaceNotFoundError:
            return
        self._delete_providers(workspace, [p.metadata.name for p in found])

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
        if not 0 <= cols < 10000 or not 0 <= rows < 10000:
            raise InvalidRequestError("Bad terminal size")
        with _ported():
            process = await self._client.open_process(
                workspace,
                sandbox,
                command,
                env=environment,
                workdir=workdir or SANDBOX_HOME,
                tty=tty,
                cols=cols,
                rows=rows,
            )
        return _OpenShellProcess(process)


class _OpenShellProcess(SandboxProcess):
    """The port's process over the client's stream (``OpenShellProcess``): one
    pump task reads the gRPC stream into a queue, so a cancelled ``read`` loses
    nothing and ``kill`` may come from another task."""

    def __init__(self, process: OpenShellProcess) -> None:
        self._process = process

    @property
    def exit_code(self) -> int | None:
        return self._process.exit_code

    async def write(self, data: bytes) -> None:
        try:
            await self._process.write(data)
        except OpenShellError as exc:
            raise CodingEnvironmentError(str(exc)) from None

    async def close_stdin(self) -> None:
        await self._process.close_stdin()

    async def resize(self, cols: int, rows: int) -> None:
        try:
            await self._process.resize(cols, rows)
        except OpenShellError as exc:
            raise CodingEnvironmentError(str(exc)) from None

    async def read(self) -> ProcessOutput | None:
        """The next output item. Cancel it freely: nothing is lost."""
        item = await self._process.read()
        if item is None:
            return None
        return ProcessOutput(item.stream, data=item.data, exit_code=item.exit_code)

    async def kill(self) -> None:
        """TERM to the wrapper, which kills the command and every process it
        left; a reader in another task still gets ``exit`` (143). Safe twice."""
        await self._process.kill()
