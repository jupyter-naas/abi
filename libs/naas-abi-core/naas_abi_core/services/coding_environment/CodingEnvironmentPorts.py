from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass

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


def environment_name_ok(name: object) -> bool:
    """Lowercase letters, digits and ``-``, starting with a letter or a digit."""
    return isinstance(name, str) and bool(_ENVIRONMENT_NAME.fullmatch(name))


class ICodingEnvironmentAdapter(ABC):
    """Secondary (driven) port for a coding-environment orchestrator."""

    # Whether ``provision`` takes ``git_username`` and ``git_token`` params to
    # clone ``repo_url`` with (for that clone only, never written down). A
    # runtime that fetches its own git credentials (a Coder workspace, through
    # the platform's credential helper) takes none, and none is given to it.
    clones_with_token: bool = False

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
