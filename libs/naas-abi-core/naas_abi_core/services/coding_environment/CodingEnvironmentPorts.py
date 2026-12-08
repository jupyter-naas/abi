from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Self

if TYPE_CHECKING:
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        SandboxPolicySource,
        SandboxPolicyWriter,
    )

# ---------------------------------------------------------------------------
# Normalized, backend-agnostic DTOs
# ---------------------------------------------------------------------------
# These deliberately collapse the backing orchestrator's enums into a small,
# stable vocabulary so a future adapter (Gitpod, devcontainer, k8s, ...) can
# satisfy the same port without leaking Coder concepts into the domain.

# Normalized lifecycle phases.
PHASE_PROVISIONING = "provisioning"
PHASE_RUNNING = "running"
PHASE_STOPPED = "stopped"
PHASE_ERROR = "error"


@dataclass(frozen=True)
class WorkspaceTemplate:
    id: str
    name: str
    active_version_id: str


@dataclass(frozen=True)
class WorkspaceStatus:
    id: str
    name: str
    phase: str  # one of PHASE_*
    agent_ready: bool = False
    # Who owns it and what it was built from, when the backend knows (admin views).
    owner: str = ""
    template: str = ""
    created_at: str | None = None  # ISO 8601
    # What made it, when the engine marked it (``provision(purpose=)``, in
    # process only): an agent session's sandbox, for example. Empty otherwise.
    purpose: str = ""


@dataclass(frozen=True)
class WorkspaceAccess:
    """Everything the frontend needs to embed the editor.

    ``url`` is the public, embeddable app URL (subdomain form). When the
    backing orchestrator authenticates apps via a session-token redemption
    handshake, ``url`` already carries the redemption query parameter and
    ``token`` is the raw scoped token (so the caller can rebuild the URL if
    needed). ``token`` MUST never be the deployment admin token.
    """

    url: str
    token: str | None = None
    expires_at: str | None = None


# ---------------------------------------------------------------------------
# Normalized error taxonomy (part of the port contract)
# ---------------------------------------------------------------------------
# A swappable port needs a normalized *error* contract, not just normalized
# phases. Every adapter maps its backend's failures onto these.


class CodingEnvironmentError(Exception):
    def __init__(self, message: str = "", *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class ProvisionFailedError(CodingEnvironmentError):
    """The build/provision job failed or was canceled."""


class ProvisionTimeoutError(CodingEnvironmentError):
    """Provisioning exceeded the allotted timeout budget."""


class AgentNeverConnectedError(CodingEnvironmentError):
    """The build succeeded but the workspace agent never reported ready."""


class TemplateNotFoundError(CodingEnvironmentError):
    """The requested template does not exist."""


class WorkspaceNotFoundError(CodingEnvironmentError):
    """The requested workspace does not exist."""


class WorkspaceNameConflictError(CodingEnvironmentError):
    """A workspace with that name already exists for the user."""


class QuotaExceededError(CodingEnvironmentError):
    """The user/organization workspace quota is exhausted."""


class AccessDeniedError(CodingEnvironmentError):
    """RBAC / scope denial (401/403)."""


class InvalidRequestError(CodingEnvironmentError):
    """A request field is not acceptable: an environment name, a repository (422)."""


# An environment's name: one lowercase segment, as orchestrators name
# workspaces. Adapters make directories, hostnames and URLs of it.
_ENVIRONMENT_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,99}")


# A purpose: lowercase letters, digits and ``-`` (a label value).
_PURPOSE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


def purpose_ok(purpose: object) -> bool:
    """What made an environment (``provision(purpose=)``): 1 to 40 lowercase
    letters, digits and ``-``, starting with a letter or a digit."""
    return isinstance(purpose, str) and bool(_PURPOSE.fullmatch(purpose))


def environment_name_ok(name: object) -> bool:
    """Lowercase letters, digits and ``-``, starting with a letter or a digit."""
    return isinstance(name, str) and bool(_ENVIRONMENT_NAME.fullmatch(name))


def repository_ok(repository: object) -> bool:
    """``<owner>/<name>``: two segments of letters, digits, ``.``, ``_``, ``-``,
    none starting with ``.`` or ``-`` (git and a shell read none as an option)."""
    if not isinstance(repository, str) or repository.count("/") != 1:
        return False
    return all(
        part
        and len(part) <= 100
        and part[0] not in ".-"
        and all(c.isascii() and (c.isalnum() or c in "._-") for c in part)
        for part in repository.split("/")
    )


# A branch: segments of letters, digits, ``.``, ``_``, ``-`` split by ``/``.
_BRANCH_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")


def branch_name_ok(branch: object) -> bool:
    """A git branch name that git and a shell take as it is: segments of
    letters, digits, ``.``, ``_`` and ``-``, split by ``/``; no segment starts
    with ``.`` or ``-`` or ends with ``.lock`` or ``.``; no ``..``; at most
    200 characters; not ``HEAD`` and not under ``refs/`` (git reads those as
    other refs). Stricter than ``git check-ref-format --branch``."""
    if not isinstance(branch, str) or not 0 < len(branch) <= 200 or ".." in branch:
        return False
    if branch == "HEAD" or branch.startswith("refs/"):
        return False
    return all(
        _BRANCH_SEGMENT.fullmatch(part) and not part.endswith((".lock", "."))
        for part in branch.split("/")
    )


class ICodingEnvironmentAdapter(ABC):
    """Secondary (driven) port for a coding-environment orchestrator."""

    @abstractmethod
    def ensure_user(
        self,
        *,
        external_id: str,
        email: str,
        username: str,
        vouched_email: bool = False,
    ) -> str:
        """Idempotently ensure an orchestrator user exists for the principal
        ``external_id``; return its id.

        An existing user is the principal's only when it is already bound to
        it, or when ``vouched_email`` (a first-party caller verified ``email``)
        and the user's email is that one. Never an administrator, never a user
        bound to another principal: those raise ``AccessDeniedError``.
        """
        raise NotImplementedError()

    @abstractmethod
    def find_user(self, *, external_id: str) -> str | None:
        """The orchestrator user id ``ensure_user`` returned for ``external_id``,
        or None when it is not known (yet)."""
        raise NotImplementedError()

    @abstractmethod
    def list_templates(self) -> list[WorkspaceTemplate]:
        raise NotImplementedError()

    @abstractmethod
    def provision(
        self,
        *,
        user_id: str,
        template_id: str,
        name: str,
        params: dict[str, str] | None = None,
    ) -> WorkspaceStatus:
        """Create a workspace from a template and kick off its first build."""
        raise NotImplementedError()

    @abstractmethod
    def start(
        self, *, workspace_id: str, params: dict[str, str] | None = None
    ) -> WorkspaceStatus:
        raise NotImplementedError()

    @abstractmethod
    def stop(self, *, workspace_id: str) -> WorkspaceStatus:
        raise NotImplementedError()

    @abstractmethod
    def delete(self, *, workspace_id: str) -> None:
        raise NotImplementedError()

    @abstractmethod
    def list_environments(self, *, user_id: str) -> list[WorkspaceStatus]:
        """List the workspaces owned by ``user_id`` (newest-first if known)."""
        raise NotImplementedError()

    @abstractmethod
    def list_all_environments(self) -> list[WorkspaceStatus]:
        """Every workspace across all users (platform admin view), each with its
        ``owner`` when the backend knows it."""
        raise NotImplementedError()

    @abstractmethod
    def get_status(self, *, workspace_id: str) -> WorkspaceStatus:
        raise NotImplementedError()

    @abstractmethod
    def get_logs(self, *, workspace_id: str) -> list[str]:
        """Recent provisioning + startup log lines, for showing live progress
        while a workspace is being prepared."""
        raise NotImplementedError()

    @abstractmethod
    def get_access(
        self, *, workspace_id: str, user_id: str, app_slug: str
    ) -> WorkspaceAccess:
        """Mint scoped access for ``user_id`` and return an embeddable URL."""
        raise NotImplementedError()


# ---------------------------------------------------------------------------
# Sandboxes: environments that run processes and hold credentials
# ---------------------------------------------------------------------------
# A sandbox adapter (OpenShell) gives a typed process stream into an
# environment, credentials that the processes never read, and a clone made
# with a git token that is revoked when the environment is deleted.

#: The environment every sandbox process starts with; the caller's values go
#: on top. A sandbox image's own ``ENV`` does not reach these processes.
DEFAULT_PROCESS_ENVIRONMENT: Mapping[str, str] = {
    # The sandbox's filesystem policy lets processes write /tmp, not /var/tmp.
    "TMPDIR": "/tmp",  # nosec B108 - a path in the sandbox, not on the host
    # Agent CLIs update from the image, not from the network.
    "DISABLE_AUTOUPDATER": "1",
}

# An environment variable's name, as a process environment takes it.
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")


def env_name_ok(name: object) -> bool:
    return isinstance(name, str) and bool(_ENV_NAME.fullmatch(name))


@dataclass(frozen=True)
class ProcessOutput:
    """One item of a process's output: bytes of ``stdout`` or ``stderr``, or
    the ``exit`` of the process with its code."""

    stream: Literal["stdout", "stderr", "exit"]
    data: bytes = b""
    exit_code: int | None = None


class SandboxProcess(ABC):
    """A process started in a sandbox, as an async byte stream.

    ``read`` gives the output in order, then one ``exit`` item, then ``None``.
    A stream that is lost gives ``None`` with no ``exit`` item. ``kill`` and
    the end of the stream also stop every process that this one started
    (children that left its process group included). Use it as an async
    context manager to kill it on the way out.
    """

    @abstractmethod
    async def write(self, data: bytes) -> None:
        """Send bytes to the process's stdin."""

    @abstractmethod
    async def close_stdin(self) -> None:
        """End the process's stdin (EOF)."""

    @abstractmethod
    async def read(self) -> ProcessOutput | None:
        """The next output item; ``None`` once the stream has ended."""

    @abstractmethod
    async def resize(self, cols: int, rows: int) -> None:
        """Resize the process's terminal (a process opened with ``tty``)."""

    @abstractmethod
    async def kill(self) -> None:
        """Stop the process and every process it started. Safe to call twice."""

    @property
    @abstractmethod
    def exit_code(self) -> int | None:
        """The exit code, once the ``exit`` item was read."""

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.kill()


class ISandboxProcessAdapter(ABC):
    """The typed process port of a sandbox."""

    @abstractmethod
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
        """Start ``argv`` in the environment ``workspace_id``.

        Its environment is ``DEFAULT_PROCESS_ENVIRONMENT``, then ``env`` on
        top, then the sandbox's own variables (credential placeholders). Pass
        no secret value in ``env``: grant it (``grant_credential``)."""


@dataclass(frozen=True)
class GitCredential:
    """A git token for the clone of one sandbox. The sandbox gets only a
    placeholder of it; ``repr`` never shows the token."""

    name: str  # the token's name at the forge, which revokes it
    username: str  # the forge user it belongs to
    token: str = field(repr=False)


@dataclass(frozen=True)
class SandboxRequest:
    """What ``provision_sandbox`` makes: one sandbox of ``owner`` in the ABI
    ``organization`` and ``workspace`` (ids; empty for none), and in the work
    ``project`` when the call names one, from a template, with an optional
    clone of ``repository`` (``<owner>/<name>``) into ``/sandbox/<name>``, on
    ``branch`` when given (checked out, or made from the default branch when
    the repository has no such branch)."""

    owner: str
    organization: str
    workspace: str
    template_id: str
    name: str
    repository: str | None = None
    git: GitCredential | None = None
    branch: str | None = None
    # The engine's mark of what made it (``WorkspaceStatus.purpose``).
    purpose: str | None = None
    # The work project of the call's container (its sandbox policy applies).
    project: str = ""


@dataclass(frozen=True)
class CredentialGrant:
    """A credential attached to one sandbox. The sandbox's processes see each
    of ``env_vars`` as a placeholder, never the value."""

    workspace_id: str
    provider: str
    profile: str
    env_vars: tuple[str, ...]


class ISandboxAdapter(ICodingEnvironmentAdapter, ISandboxProcessAdapter):
    """A coding-environment adapter whose environments are sandboxes.

    ``CodingEnvironmentService`` calls ``provision_sandbox`` in place of
    ``provision``, mints and revokes the git token, and reads granted secrets;
    the adapter never calls another service. Ownership and lists come from the
    sandbox backend, so a restart or another process finds them.
    """

    @abstractmethod
    def provision_sandbox(self, request: SandboxRequest) -> WorkspaceStatus:
        """Make the sandbox, ready, with its clone when ``request.repository``
        is given. A failure leaves nothing behind (the git token is the
        caller's to revoke). An existing sandbox of the same owner, place and
        name raises ``WorkspaceNameConflictError``."""

    @abstractmethod
    def find_sandbox(self, request: SandboxRequest) -> WorkspaceStatus | None:
        """The sandbox that ``provision_sandbox(request)`` would make, when it
        exists: the same owner, ABI workspace, work project (none when the
        request names none) and name. None otherwise: a sandbox of another
        project is never taken again, since its policy is that project's."""

    @abstractmethod
    def grant_credential(
        self,
        *,
        workspace_id: str,
        profile: str,
        value: str,
        label: str,
        env_var: str | None = None,
    ) -> CredentialGrant:
        """Attach ``value`` to the one sandbox ``workspace_id`` as a credential
        of the provider profile ``profile`` (in ``env_var``, by default the
        profile's first required one). ``label`` names where the value came
        from (a secret's key), never the value. No error, log or result holds
        the value."""

    @abstractmethod
    def update_credential(
        self, *, workspace_id: str, provider: str, value: str
    ) -> None:
        """A new value of a credential that ``grant_credential`` attached to the
        sandbox (``provider``, its grant's). A profile whose credential has a
        stable placeholder gives it to the processes that run, under the same
        placeholder. No error or log holds the value."""

    @abstractmethod
    def revoke_credential(self, *, workspace_id: str, provider: str) -> None:
        """Detach and delete a credential of the sandbox. Safe to repeat."""

    @abstractmethod
    def credential_grants(self, *, workspace_id: str) -> list[CredentialGrant]:
        """Each credential that ``grant_credential`` attached to the sandbox
        and that is still there (no value). An unknown sandbox has none."""

    @abstractmethod
    def credential_placeholder(self, *, workspace_id: str, env_var: str) -> str:
        """The placeholder that the sandbox's processes see in ``env_var`` (an
        attached credential's): what a process puts where the value goes."""

    @abstractmethod
    def use_mcp_endpoint(self, url: str) -> None:
        """ABI's MCP endpoint as a sandbox reaches it (``http(s)://host[:port]/...``):
        new sandboxes may reach it, and its provider profile (``abi-mcp``) is
        given to their workspaces."""

    @abstractmethod
    def git_token_names(self, *, workspace_id: str) -> list[str]:
        """The names of the git tokens that the sandbox holds, which its
        deletion revokes. An unknown sandbox has none."""

    # -- the sandbox policy (not abstract: a backend with no policy has none) --

    def sandbox_policy_writer(self) -> SandboxPolicyWriter | None:
        """The writer of the sandboxes' network policies (``agent_session``'s
        sandbox policy), or None when this backend writes none."""
        return None

    def use_sandbox_policy(self, source: SandboxPolicySource) -> None:
        """Where a new sandbox's policy comes from, and whom a start tells:
        the engine's sandbox policy service."""
        return

    def sandbox_started(self, *, workspace_id: str) -> None:
        """A sandbox starts, or is taken again: its policy is written again.
        Never raises."""
        return
