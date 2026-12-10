"""Moving a workspace from one organization to another (epic #1856, S2 #1858): the
records a move plan is made of, and the ports the move service works through.

ADR ``docs/adr/20261207_workspace_move_between_organizations.md``. The service
(``service.py``) decides; the ports read and write:

- ``MoveRowsPort``: Nexus's rows (the workspace, its defaults record, view-as
  sessions, invitations, skills, analytics), in one unit of work the service commits
  or rolls back;
- ``MoveAccessPort``: IAM (who may move, the container, "<W> access", attachments,
  pending grants), with a snapshot to restore;
- ``MoveCachesPort``: what this process (and, once wired, every process) remembers of
  the workspace's container and offer;
- ``MoveActivityPort``: the activity log.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

# Why a move is refused before anything changes.
FORBIDDEN = "forbidden"
UNKNOWN_WORKSPACE = "unknown_workspace"
UNKNOWN_ORGANIZATION = "unknown_organization"
SAME_ORGANIZATION = "same_organization"
# The destination has no "<O2> access" recorded yet (made while the start-up moves were
# pending): its next start gives it one, and the move can be made then.
ORGANIZATION_NOT_READY = "organization_not_ready"
BLOCKERS = (
    FORBIDDEN,
    UNKNOWN_WORKSPACE,
    UNKNOWN_ORGANIZATION,
    SAME_ORGANIZATION,
    ORGANIZATION_NOT_READY,
)


@dataclass(frozen=True)
class OfferItem:
    """One item of "<W> access" a move removes: its section (an ``Offer`` field such as
    ``agents``, ``features``, ``org_files``, ``graphs_read``, ``maps``; or the sid of a
    statement in no section) and the item (``module/name``, an id, a mode, a name)."""

    section: str
    item: str


@dataclass(frozen=True)
class DetachedPolicy:
    """A policy owned by the old organization, attached at the workspace: detached."""

    policy_id: str
    policy_name: str
    principal_id: str
    scope: str


@dataclass(frozen=True)
class CancelledInvitation:
    """A pending invitation to the workspace. ``whole``: it invites to the workspace
    only, and is revoked; otherwise only its workspace part is dropped and its
    organization part stays pending."""

    id: str
    email: str
    whole: bool


@dataclass(frozen=True)
class KeptSkill:
    """An organization-scoped skill created in the workspace: it stays with the old
    organization."""

    id: str
    name: str


@dataclass(frozen=True)
class LosingPerson:
    """Someone who reaches the workspace only through their role in the old organization
    (its owners and admins reach each of its workspaces): the move takes the workspace
    from them. Kept, they become a member of it in the new organization (``keep``)."""

    user_id: str
    name: str | None
    email: str | None
    role: str


@dataclass(frozen=True)
class MovePlan:
    """What moving ``workspace_id`` to ``to_organization`` changes, and what blocks it.
    A plan with blockers names nothing else when the caller may not move it."""

    workspace_id: str
    to_organization: str
    from_organization: str | None = None
    workspace_name: str | None = None
    blockers: tuple[str, ...] = ()
    # Statements of "<W> access" naming the old organization's resources: dropped.
    dropped: tuple[OfferItem, ...] = ()
    # What "<W> access" offers that the new organization's access does not: removed.
    trimmed: tuple[OfferItem, ...] = ()
    detached: tuple[DetachedPolicy, ...] = ()
    invitations: tuple[CancelledInvitation, ...] = ()
    # Stay with the old organization, by design.
    skills_kept: tuple[KeptSkill, ...] = ()
    analytics_history: bool = False
    # View-as sessions on the workspace that the move ends.
    active_views: int = 0
    # Who reaches it through the old organization only: kept as members unless asked not.
    losing: tuple[LosingPerson, ...] = ()

    @property
    def allowed(self) -> bool:
        return not self.blockers

    def to_dict(self) -> dict[str, Any]:
        """As the API returns it: its fields, and whether the move may be made."""
        return {**asdict(self), "allowed": self.allowed}


@dataclass(frozen=True)
class WorkspaceRow:
    id: str
    name: str
    organization_id: str | None


@dataclass(frozen=True)
class InvitationRow:
    id: str
    email: str
    organization_id: str | None
    org_role: str | None
    grant_ids: tuple[str, ...]


@dataclass(frozen=True)
class AccessChange:
    """What the move does to "<W> access" and to the attachments at the workspace,
    computed before it from the names of now (the old path)."""

    policy_id: str | None
    document: dict[str, Any] | None
    parent_id: str | None
    dropped: tuple[OfferItem, ...] = ()
    trimmed: tuple[OfferItem, ...] = ()
    detached: tuple[DetachedPolicy, ...] = ()


@dataclass
class AccessSnapshot:
    """What ``MoveAccessPort.restore`` puts back: the container's name before the move,
    "<W> access" as it was, the attachments detached and the pending grants dropped
    (their records, so each comes back under its id). Filled as the move goes."""

    container: str
    parent: str
    policy: Any | None = None
    detached: list[Any] = field(default_factory=list)
    grants: list[Any] = field(default_factory=list)
    moved_to: str | None = None
    # The people kept: (membership group, principal) joined, (user, organization)
    # given a level there (#905: a level is per organization), and (user, container)
    # given the member role where the workspace has no groups.
    joined: list[tuple[str, str]] = field(default_factory=list)
    levels: list[tuple[str, str]] = field(default_factory=list)
    # The organizations whose level groups the move made: gone again on an undo.
    made_levels: list[str] = field(default_factory=list)
    roles: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class MovedWorkspace:
    workspace_id: str
    from_organization: str | None
    to_organization: str
    before: str
    after: str
    plan: MovePlan
    at: datetime | None = None
    # Of ``plan.losing``, those kept as members.
    kept: tuple[str, ...] = ()


class WorkspaceMoveRefused(ValueError):
    """The move is not made: the plan's blockers, or a step that failed (``reason``),
    after which IAM and the database are as before."""

    def __init__(self, reason: str, plan: MovePlan | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.plan = plan


class MoveRowsPort(ABC):
    """Nexus's rows a move reads and writes, in one unit of work."""

    @abstractmethod
    async def workspace(self, workspace_id: str) -> WorkspaceRow | None: ...

    @abstractmethod
    async def organization_exists(self, organization_id: str) -> bool: ...

    @abstractmethod
    async def pending_invitations(self, workspace_id: str) -> list[InvitationRow]: ...

    @abstractmethod
    async def organization_skills(self, workspace_id: str) -> list[KeptSkill]:
        """Skills of scope ``organization`` created in the workspace."""

    @abstractmethod
    async def has_analytics(self, workspace_id: str) -> bool: ...

    @abstractmethod
    async def active_views(self, workspace_id: str, now: datetime) -> int: ...

    @abstractmethod
    async def set_organization(self, workspace_id: str, organization_id: str) -> None:
        """``workspaces.organization_id``, through the ORM: the identity events see it
        (and the identity graph follows after the commit)."""

    @abstractmethod
    async def move_defaults(self, before: str, after: str) -> None:
        """``container_defaults.container``: the workspace's record under its new name."""

    @abstractmethod
    async def end_views(self, workspace_id: str, at: datetime) -> int: ...

    @abstractmethod
    async def people(self, user_ids: tuple[str, ...]) -> dict[str, tuple[str | None, str | None]]:
        """``{user id: (name, email)}`` of those of ``user_ids`` Nexus knows."""

    @abstractmethod
    async def cancel_invitation(
        self, invitation: InvitationRow, *, whole: bool, kept_grants: tuple[str, ...], at: datetime
    ) -> None:
        """Revoke it (``whole``), or drop its workspace part and keep ``kept_grants``."""

    @abstractmethod
    async def commit(self) -> None: ...

    @abstractmethod
    async def rollback(self) -> None: ...


class MoveAccessPort(ABC):
    """IAM, as a move reads and writes it. Writes are made as Nexus (``api``) for no
    user: the service decided who may move first."""

    @abstractmethod
    async def may_move(
        self, caller: str, from_organization: str | None, to_organization: str
    ) -> bool:
        """The platform admin; or an owner or admin of both organizations."""

    @abstractmethod
    async def container_of(self, workspace_id: str) -> str | None:
        """The workspace's container as IAM registered it."""

    @abstractmethod
    async def organization_access(self, organization_id: str) -> str | None:
        """The id of "<O> access", None when the organization has no record."""

    @abstractmethod
    async def access_change(
        self, container: str, from_organization: str | None, to_access: str | None
    ) -> AccessChange:
        """What happens to "<W> access" and the attachments at the workspace."""

    @abstractmethod
    async def losing(
        self, container: str, from_organization: str | None, to_organization: str
    ) -> list[tuple[str, str]]:
        """``(user id, role)`` of whoever reaches ``container`` through their role in
        ``from_organization`` alone: not a member of it, not an owner or admin of
        ``to_organization``, not the platform admin."""

    @abstractmethod
    async def keep(
        self, before: str, after: str, user_ids: tuple[str, ...], snapshot: AccessSnapshot
    ) -> None:
        """Make each of ``user_ids`` a member of the workspace, now at ``after`` (its
        defaults recorded under ``before``): its membership group, their level kept (the
        member level for one with none). No mail. Recorded in ``snapshot``."""

    @abstractmethod
    async def grants_at(self, grant_ids: tuple[str, ...], container: str) -> tuple[str, ...]:
        """Of ``grant_ids``, the pending grants at ``container`` or below it."""

    @abstractmethod
    async def snapshot(self, container: str, change: AccessChange) -> AccessSnapshot: ...

    @abstractmethod
    async def move_container(self, snapshot: AccessSnapshot, to_organization: str) -> str:
        """IAM's ``move_container``; the new name. Records it in ``snapshot``."""

    @abstractmethod
    async def apply(self, container: str, change: AccessChange, snapshot: AccessSnapshot) -> None:
        """Re-parent "<W> access" with its new document and detach ``change.detached``
        (named under the old path; rebased to ``container``)."""

    @abstractmethod
    async def drop_grants(self, grant_ids: tuple[str, ...], snapshot: AccessSnapshot) -> None: ...

    @abstractmethod
    async def restore(self, snapshot: AccessSnapshot) -> None:
        """Put back what the snapshot recorded, the container in its old parent first."""


class MoveCachesPort(ABC):
    @abstractmethod
    def forget(self, workspace_id: str, before: str, after: str) -> None:
        """Forget the workspace's container, the offers and its defaults record."""


class MoveActivityPort(ABC):
    @abstractmethod
    async def moved(self, moved: MovedWorkspace, caller: str) -> None:
        """``workspace.moved`` in the activity log. Never raises."""
