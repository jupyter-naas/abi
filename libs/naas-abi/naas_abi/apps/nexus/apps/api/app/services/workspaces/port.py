from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4


@dataclass
class WorkspaceRecord:
    id: str
    name: str
    slug: str
    owner_id: str
    organization_id: str | None = None
    logo_url: str | None = None
    logo_emoji: str | None = None
    primary_color: str | None = "#22c55e"
    accent_color: str | None = None
    background_color: str | None = None
    background_image_url: str | None = None
    sidebar_color: str | None = None
    font_family: str | None = None
    description: str | None = None
    workspace_group: str | None = None
    # The web app's language for the people who chose none (migration 0087); None: Not set.
    language: str | None = None
    # Saved in Organization Settings > Workspaces; None = config overrides apply.
    catalog_seed: dict[str, object] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    # Read from the organization (no column of the workspace): its name tells two
    # organizations' workspaces apart in the Workspaces list.
    organization_name: str | None = None
    organization_slug: str | None = None
    organization_logo_url: str | None = None
    organization_logo_rectangle_url: str | None = None
    # Its organization's language (``organizations.default_language``): what the workspace
    # falls back to when it has none of its own.
    organization_language: str | None = None


@dataclass
class WorkspaceCreateInput:
    name: str
    slug: str
    owner_id: str
    organization_id: str | None = None
    logo_url: str | None = None
    logo_emoji: str | None = None
    primary_color: str | None = "#22c55e"
    accent_color: str | None = None
    background_color: str | None = None
    background_image_url: str | None = None
    sidebar_color: str | None = None
    font_family: str | None = None
    description: str | None = None
    workspace_group: str | None = None
    catalog_seed: dict[str, object] | None = None
    # Decided before the row exists, so the create is checked on the new
    # workspace's own name (``new_workspace_id``); made by the adapter when None.
    id: str | None = None


def new_workspace_id() -> str:
    return f"ws-{uuid4().hex[:12]}"


@dataclass
class WorkspaceUpdateInput:
    name: str | None = None
    logo_url: str | None = None
    logo_emoji: str | None = None
    primary_color: str | None = None
    accent_color: str | None = None
    background_color: str | None = None
    background_image_url: str | None = None
    sidebar_color: str | None = None
    font_family: str | None = None
    description: str | None = None
    workspace_group: str | None = None
    # A language code sets it, "" clears it (Not set), None leaves it.
    language: str | None = None
    owner_id: str | None = None


@dataclass
class WorkspaceStatsRecord:
    nodes: int
    edges: int
    conversations: int
    agents: int


@dataclass(frozen=True)
class MemberRole:
    """One of a member's roles here (Users › Role): a group they are in (``kind``
    "group") or a policy attached to them (``kind`` "policy", at ``scope``)."""

    kind: str
    id: str
    name: str
    scope: str | None = None
    # The workspace's own group, shown for an admin who reaches it otherwise.
    implied: bool = False


@dataclass
class WorkspaceMemberRecord:
    id: str
    workspace_id: str
    user_id: str
    role: str
    email: str | None = None
    name: str | None = None
    created_at: datetime | None = None
    # "workspace": explicit membership row. "organization": no row, the role is
    # inherited from being an owner/admin of the workspace's organization.
    source: str = "workspace"
    # Their IAM principal (``Member.principal_id``): an account linked from the old
    # login has another id in IAM than in Nexus. What the access pages link to.
    principal_id: str | None = None
    # "invited" until their first sign-in, then "active" (the users row).
    status: str = "active"
    # Their level ("member", "viewer": ``Member.level``), shown as Workspace · Level.
    level: str | None = None
    # Their groups and policies that bear on the workspace (``Memberships.roles_at``).
    roles: list[MemberRole] = field(default_factory=list)


@dataclass
class UserRecord:
    id: str
    email: str
    name: str | None = None
    avatar: str | None = None
    status: str = "active"


@dataclass(frozen=True)
class WorkspaceCandidateRecord:
    """Someone of the workspace's organization who may be added to it."""

    user_id: str
    email: str
    name: str | None
    avatar: str | None
    status: str
    # Their organization role; None: workspace access only (elsewhere in the org).
    org_role: str | None


@dataclass
class InferenceServerRecord:
    id: str
    workspace_id: str
    name: str
    type: str
    endpoint: str
    description: str | None = None
    enabled: bool = True
    api_key: str | None = None
    health_path: str | None = None
    models_path: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class InferenceServerCreateInput:
    id: str
    workspace_id: str
    name: str
    type: str
    endpoint: str
    description: str | None = None
    enabled: bool = True
    api_key: str | None = None
    health_path: str | None = None
    models_path: str | None = None


@dataclass
class InferenceServerUpdateInput:
    name: str | None = None
    endpoint: str | None = None
    description: str | None = None
    enabled: bool | None = None
    api_key: str | None = None
    health_path: str | None = None
    models_path: str | None = None


class WorkspacePermissionPort(ABC):
    """The workspaces Nexus keeps. Who belongs to them and with which role is
    IAM's (``services/iam/memberships``), not this port's."""

    @abstractmethod
    async def list_all_workspaces(self) -> list[WorkspaceRecord]:
        raise NotImplementedError

    @abstractmethod
    async def get_users_by_ids(self, user_ids: list[str]) -> dict[str, UserRecord]:
        raise NotImplementedError

    @abstractmethod
    async def get_workspace_by_id(self, workspace_id: str) -> WorkspaceRecord | None:
        raise NotImplementedError

    @abstractmethod
    async def get_workspace_by_slug(self, slug: str) -> WorkspaceRecord | None:
        raise NotImplementedError

    @abstractmethod
    async def workspace_slug_exists(self, slug: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def create_workspace(self, workspace: WorkspaceCreateInput) -> WorkspaceRecord:
        raise NotImplementedError

    @abstractmethod
    async def delete_workspace(self, workspace_id: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def rollback(self) -> None:
        """Discard what this unit of work wrote and has not committed."""
        raise NotImplementedError

    @abstractmethod
    async def update_workspace(
        self, workspace_id: str, updates: WorkspaceUpdateInput
    ) -> WorkspaceRecord | None:
        raise NotImplementedError

    @abstractmethod
    async def get_workspace_stats(self, workspace_id: str) -> WorkspaceStatsRecord | None:
        raise NotImplementedError

    @abstractmethod
    async def get_user_by_email(self, email: str) -> UserRecord | None:
        raise NotImplementedError

    @abstractmethod
    async def list_inference_servers(self, workspace_id: str) -> list[InferenceServerRecord]:
        raise NotImplementedError

    @abstractmethod
    async def create_inference_server(
        self, server: InferenceServerCreateInput
    ) -> InferenceServerRecord:
        raise NotImplementedError

    @abstractmethod
    async def update_inference_server(
        self, workspace_id: str, server_id: str, updates: InferenceServerUpdateInput
    ) -> InferenceServerRecord | None:
        raise NotImplementedError

    @abstractmethod
    async def delete_inference_server(self, workspace_id: str, server_id: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def set_workspace_logo(
        self, workspace_id: str, logo_url: str | None
    ) -> WorkspaceRecord | None:
        raise NotImplementedError
