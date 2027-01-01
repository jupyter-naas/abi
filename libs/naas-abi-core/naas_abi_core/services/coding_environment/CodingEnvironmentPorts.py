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


class NotAloneError(CodingEnvironmentError):
    """What starts with the sandbox can be its owner's: it is never held for
    the credential of another person."""


class GitTokenStaysError(CodingEnvironmentError):
    """A git token of a sandbox could not be revoked: it is still good at its
    forge, and the sandbox still names it. To try again."""

    def __init__(self, name: str, workspace_id: str, why: Exception) -> None:
        super().__init__(
            f"The git token {name} of environment {workspace_id} is not revoked at "
            f"its forge: {str(why) or type(why).__name__}"
        )
        self.name = name


class QuotaExceededError(CodingEnvironmentError):
    """The user/organization workspace quota is exhausted."""


class AccessDeniedError(CodingEnvironmentError):
    """RBAC / scope denial (401/403)."""


class SecretNotGivenError(AccessDeniedError):
    """The secret service gives no value of this secret to the caller: it has none, or the caller may not know of it.
    Apart from a refusal of the orchestrator, which is a plain ``AccessDeniedError``."""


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


# Where a new branch is cut from: at most this many branches, tried in order.
MAX_CUT_FROM = 4
# The most segments a repository's owner has on a named forge (GitLab's
# subgroups); the default forge's owner is one segment.
MAX_OWNER_SEGMENTS = 20
# A named forge: the part of a full repository id before ``:``
# (``source_control``'s rule).
_FORGE = re.compile(r"[a-z][a-z0-9-]{0,31}")


def _repository_segment_ok(part: str) -> bool:
    return bool(
        part
        and len(part) <= 100
        and part[0] not in ".-"
        and all(c.isascii() and (c.isalnum() or c in "._-") for c in part)
    )


def split_repository(repository: object) -> tuple[str, str] | None:
    """A repository id as ``(forge, <owner>/<name>)``: ``github:acme/app`` is
    ``("github", "acme/app")``, ``acme/app`` (the default forge) is
    ``("", "acme/app")``. None when it is not a repository id
    (``repository_ok``)."""
    if not isinstance(repository, str):
        return None
    forge, sep, local = repository.rpartition(":")
    if sep and not _FORGE.fullmatch(forge):
        return None
    parts = local.split("/")
    most = MAX_OWNER_SEGMENTS + 1 if forge else 2
    if not 2 <= len(parts) <= most:
        return None
    if not all(_repository_segment_ok(part) for part in parts):
        return None
    return forge, local


def repository_ok(repository: object) -> bool:
    """A ``source_control`` repository id: ``<owner>/<name>`` on the default
    forge, ``<forge>:<owner>/<name>`` on a named forge, where the owner can
    have up to ``MAX_OWNER_SEGMENTS`` segments (GitLab's subgroups: the forge
    says if it has them). Each segment is letters, digits, ``.``, ``_``,
    ``-``, and does not start with ``.`` or ``-`` (git and a shell read none
    as an option). The work service holds a copy of this rule for a project's
    repository (``work/projects/domain/models.py``): change both, and the
    cases of both tests (``tests/repository_id_test.py``)."""
    return split_repository(repository) is not None


def repository_folder(repository: str) -> str:
    """The folder of a repository's clone in a sandbox: its name, the last
    segment of its id (``/sandbox/<name>``)."""
    return repository.rsplit("/", 1)[-1]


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


# The kinds of a sandbox's git credential (``GitCredential.kind``):
# - a token of the owner's forge user on the default forge
#   (``source_control.mint_revocable_git_token``), revoked by its name;
GIT_USER_TOKEN = "user"
# - a token for the one repository on a named forge
#   (``source_control.mint_repo_token``), renewed before its end and revoked
#   by its value;
GIT_REPO_TOKEN = "repo"
# - the bot token of a named forge that mints no repository token, from the
#   secret service by its key: never revoked (it is the forge's bot).
GIT_BOT_TOKEN = "bot"
GIT_CREDENTIAL_KINDS = (GIT_USER_TOKEN, GIT_REPO_TOKEN, GIT_BOT_TOKEN)


@dataclass(frozen=True)
class GitCredential:
    """A git token for the clone of one sandbox. The sandbox gets only a
    placeholder of it; ``repr`` never shows the token.

    ``name`` is what names the token without its value: the token's name at
    the forge for a ``user`` token (which revokes it), the secret's key for a
    ``bot`` token, empty for a ``repo`` token (revoked by its value).
    ``expires_at`` (ISO 8601, UTC) is the end of a ``repo`` token."""

    name: str
    username: str  # the git user name sent with the token
    token: str = field(repr=False)
    kind: str = GIT_USER_TOKEN
    expires_at: str | None = None
    # Whom it was made for; of a ``user`` token, whose forge user it is of:
    # who can revoke it.
    principal: str = ""


@dataclass(frozen=True)
class GitGrant:
    """The git credential of a sandbox, as the backend holds it (never its
    value): the repository it was cloned from, the credential's kind, and the
    provider (``update_credential``) that holds it."""

    repository: str
    kind: str
    provider: str


@dataclass(frozen=True)
class SandboxRequest:
    """What ``provision_sandbox`` makes: one sandbox of ``owner`` in the ABI
    ``organization`` and ``workspace`` (ids; empty for none), and in the work
    ``project`` when the call names one, from a template, with an optional
    clone of ``repository`` (a ``source_control`` id: ``<owner>/<name>``, or
    ``<forge>:<owner>/<name>`` on a named forge) into ``/sandbox/<name>``, on
    ``branch`` when given (checked out, or made from ``cut_from`` when the
    repository has no such branch)."""

    owner: str
    organization: str
    workspace: str
    template_id: str
    name: str
    repository: str | None = None
    git: GitCredential | None = None
    branch: str | None = None
    # Where a new ``branch`` is cut from: the first of these branches that the
    # remote has; none of them is a failure. Empty: the default branch.
    cut_from: tuple[str, ...] = ()
    # The engine's mark of what made it (``WorkspaceStatus.purpose``).
    purpose: str | None = None
    # The work project of the call's container (its sandbox policy applies).
    project: str = ""
    # What the sandbox's git opens, and no other repository: ``repository``, with
    # the name that the forge gives it now when that is another one. Empty:
    # ``repository`` alone.
    git_repositories: tuple[str, ...] = ()


@dataclass(frozen=True)
class CredentialGrant:
    """A credential attached to one sandbox. The sandbox's processes see each
    of ``env_vars`` as a placeholder, never the value."""

    workspace_id: str
    provider: str
    profile: str
    env_vars: tuple[str, ...]


@dataclass(frozen=True)
class GitLoan:
    """A git credential that one sandbox holds for one push, for a person who is
    not its owner (``CodingEnvironmentService.lend_git_credential``): the
    sandbox's processes see only the placeholder in ``env_var``. ``url`` is the
    repository at its forge, as the sandbox reaches it: never what the clone's
    own settings say. ``username`` goes with the token."""

    workspace_id: str
    provider: str
    url: str
    username: str
    env_var: str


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
    def revoke_credential(self, *, workspace_id: str, provider: str) -> bool:
        """Detach and delete a credential of the sandbox. Safe to repeat: False
        when it was not there (revoked already, or its sandbox is gone)."""

    @abstractmethod
    def credential_grants(self, *, workspace_id: str) -> list[CredentialGrant]:
        """Each credential that ``grant_credential`` attached to the sandbox
        and that is still there (no value). An unknown sandbox has none."""

    @abstractmethod
    def credential_placeholder(self, *, workspace_id: str, env_var: str) -> str:
        """The placeholder that the sandbox's processes see in ``env_var`` (an
        attached credential's): what a process puts where the value goes."""

    @abstractmethod
    def set_git_identity(self, *, workspace_id: str, name: str, email: str) -> bool:
        """Set git's ``user.name`` and ``user.email`` in the global git
        configuration of the sandbox's user, in place of what it holds. The
        values go as arguments, never in a script's text. False when git
        refused (its file is broken, or the image has no git)."""

    @abstractmethod
    def use_mcp_endpoint(self, url: str) -> None:
        """ABI's MCP endpoint as a sandbox reaches it (``http(s)://host[:port]/...``):
        new sandboxes may reach it, and its provider profile (``abi-mcp``) is
        given to their workspaces."""

    @abstractmethod
    def git_token_names(self, *, workspace_id: str) -> list[str]:
        """The names of the ``user`` git tokens that the sandbox holds, which
        its deletion revokes. An unknown sandbox has none."""

    # -- named forges (not abstract: a backend that knows no named forge
    # clones from the default forge only) --

    def git_forges(self) -> tuple[str, ...]:
        """The named forges (``source_control``'s ``forges:``) whose
        repositories this backend clones: it knows their git host."""
        return ()

    def forge_token_secret(self, forge: str) -> str | None:
        """The key of the secret that holds the bot token of the named forge
        ``forge``, for a forge that mints no repository token; None when the
        backend has none."""
        return None

    def git_grant(self, *, workspace_id: str) -> GitGrant | None:
        """The sandbox's git credential (never its value), or None: no clone,
        or an unknown sandbox."""
        return None

    def starts_alone(self, *, workspace_id: str) -> bool:
        """Whether nothing of the sandbox's files runs when it starts: its
        main process is the backend's own, by the backend's record."""
        return False

    def cloned_repository(self, *, workspace_id: str) -> str | None:
        """The repository that the sandbox was made with a clone of, or None."""
        return None

    def update_git_credential(self, *, workspace_id: str, token: str) -> None:
        """A new value of the sandbox's git credential (a renewed ``repo``
        token), under the placeholder its processes hold already. No error
        or log holds the value."""
        raise NotImplementedError(
            f"{type(self).__name__} does not renew a git credential"
        )

    def attach_git_credential(
        self,
        *,
        workspace_id: str,
        repository: str,
        git: GitCredential,
        repositories: Sequence[str] = (),
    ) -> GitLoan:
        """Attach ``git`` to a sandbox that is there already, for its next
        processes, in place of a git credential it still holds (one a sandbox).
        Its git then opens ``repositories``, the names of ``repository``, and no
        other one (empty: the forge did not say its names). A failure leaves nothing attached. No error or log holds the token."""
        raise NotImplementedError(
            f"{type(self).__name__} gives no git credential to a sandbox that runs"
        )

    def detach_git_credential(self, *, workspace_id: str) -> bool:
        """The sandbox's processes hold its git credential no longer. What names
        its token stays (``git_token_names``) until ``forget_git_credential``, so
        that a token not revoked yet still can be. False when it held none."""
        return False

    def git_token_principals(self, *, workspace_id: str) -> dict[str, str]:
        """Whose each token of ``git_token_names`` is, by its name, where the
        backend recorded it: else it is the sandbox's owner's."""
        return {}

    def git_credential_holders(self, *, workspace_id: str) -> set[str]:
        """Whom each git credential of the sandbox was made for, of any kind,
        where the backend recorded it: its owner, or who lent it."""
        return set()

    def forget_git_credential(self, *, workspace_id: str) -> None:
        """Delete each git credential of the sandbox, once its tokens are
        revoked. Safe to repeat."""
        return

    # -- the sandbox policy (not abstract: a backend with no policy has none) --

    def sandbox_policy_writer(self) -> SandboxPolicyWriter | None:
        """The writer of the sandboxes' network policies (``agent_session``'s
        sandbox policy), or None when this backend writes none."""
        return None

    def use_sandbox_policy(self, source: SandboxPolicySource) -> None:
        """Where a new sandbox's policy comes from, and whom a start tells:
        the engine's sandbox policy service."""
        return

    def sandbox_started(
        self, *, workspace_id: str, repositories: Sequence[str] | None = None
    ) -> bool:
        """A sandbox starts, or is taken again: its policy is written again, in
        which its git opens ``repositories`` alone (None: what it opened before).
        Never raises. False when the sandbox does not hold that policy."""
        return True
