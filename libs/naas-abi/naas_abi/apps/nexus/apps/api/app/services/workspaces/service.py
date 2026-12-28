from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from naas_abi.apps.nexus.apps.api.app.core.configured_slugs import configured_workspace_slugs
from naas_abi.apps.nexus.apps.api.app.core.languages import DEFAULT_LANGUAGE, effective_language
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ, Authz
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    ContainerDefaults,
    defaults_store_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import (
    MEMBERSHIPS,
    ROLE_NAMES,
    DirectoryEntry,
    Memberships,
    best,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    nexus_resource,
    org_below,
    org_of,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.people_port import (
    MAX_CANDIDATES,
    MIN_QUERY,
    PeopleServicePort,
    people_status,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.port import (
    InferenceServerCreateInput,
    InferenceServerRecord,
    InferenceServerUpdateInput,
    MemberRole,
    WorkspaceCandidateRecord,
    WorkspaceCreateInput,
    WorkspaceMemberRecord,
    WorkspacePermissionPort,
    WorkspaceRecord,
    WorkspaceStatsRecord,
    WorkspaceUpdateInput,
)
from naas_abi_core import logger


def scope_of(record: WorkspaceRecord) -> str:
    """The workspace's container, from its row."""
    return workspace_container(record.organization_id, record.id)


@dataclass
class WorkspacePermissionError(PermissionError):
    workspace_id: str
    user_id: str

    def __str__(self) -> str:
        return "workspace_access_denied"


@dataclass
class LastOwnerError(ValueError):
    """The change would leave the scope without an owner."""

    scope: str

    def __str__(self) -> str:
        return "last_owner"


def _member_id(workspace_id: str, user_id: str) -> str:
    return f"member-{workspace_id}-{user_id}"


@dataclass
class WorkspaceSlugAlreadyExistsError(ValueError):
    slug: str

    def __str__(self) -> str:
        return f"workspace_slug_exists:{self.slug}"


@dataclass
class WorkspaceMemberAlreadyExistsError(ValueError):
    workspace_id: str
    user_id: str

    def __str__(self) -> str:
        return "workspace_member_already_exists"


class WorkspaceService:
    """Workspaces and their members.

    Membership is IAM's: a member holds ``builtin.<role>`` at the workspace's
    container (``services/iam/memberships``). ``by`` names the signed-in user making
    a change, whose own rights IAM checks (an admin can never touch an owner).
    """

    def __init__(
        self,
        adapter: WorkspacePermissionPort,
        memberships: Memberships = MEMBERSHIPS,
        authz: Authz | None = None,
        defaults: ContainerDefaults = CONTAINER_DEFAULTS,
    ):
        self.adapter = adapter
        self.memberships = memberships
        self._authz = authz or AUTHZ
        self.defaults = defaults

    async def _scope(self, workspace_id: str) -> str | None:
        """The workspace's container, where its roles are attached."""
        return await self._authz.container_of(workspace_id)

    async def get_workspace_role(self, user_id: str, workspace_id: str) -> str | None:
        """The highest role the user holds in the workspace: their own there, or the
        one below the organization their org role (owner, admin) carries; a platform
        admin's is admin everywhere (``builtin.platform_admin`` covers every container,
        with no group of the workspace)."""
        return (await self.roles_in(workspace_id, [user_id])).get(user_id)

    async def roles_in(self, workspace_id: str, user_ids: Sequence[str]) -> dict[str, str]:
        """``get_workspace_role`` of each of ``user_ids`` that holds one in the workspace:
        one read of the platform admins, then one of each person's roles."""
        scope = await self._scope(workspace_id)
        if scope is None or not user_ids:
            return {}
        admins = await self.memberships.platform_admins()
        org = org_of(scope)
        found: dict[str, str] = {}
        for user_id in dict.fromkeys(user_ids):
            if user_id in admins:
                found[user_id] = "admin"
                continue
            held = await self.memberships.roles_of(user_id)
            wide = held.get(org_below(org)) if org is not None else None
            role = best([r for r in (held.get(scope), wide) if r])
            if role is not None:
                found[user_id] = role
        return found

    async def effective_roles(
        self, user_id: str, workspaces: list[WorkspaceRecord]
    ) -> list[str | None]:
        """``get_workspace_role`` of each workspace, from one read of the user's roles."""
        if user_id in await self.memberships.platform_admins():
            return ["admin" for _ in workspaces]
        held = await self.memberships.roles_of(user_id)
        return [
            best(
                [
                    r
                    for r in (
                        held.get(workspace_container(row.organization_id, row.id)),
                        held.get(org_below(row.organization_id)) if row.organization_id else None,
                    )
                    if r
                ]
            )
            for row in workspaces
        ]

    async def require_workspace_access(self, user_id: str, workspace_id: str) -> str:
        role = await self.get_workspace_role(user_id=user_id, workspace_id=workspace_id)
        if role is None:
            raise WorkspacePermissionError(workspace_id=workspace_id, user_id=user_id)
        return role

    async def list_workspaces(self, user_id: str) -> list[WorkspaceRecord]:
        """The workspaces IAM lets the user list (``nexus:ListWorkspaces``)."""
        rows = await self.adapter.list_all_workspaces()
        return await self._authz.filter(
            "ListWorkspaces",
            rows,
            user=user_id,
            resource_of=lambda row: nexus_resource(
                "workspace", container=workspace_container(row.organization_id, row.id)
            ),
        )

    async def roles_of(self, user_id: str) -> dict[str, str]:
        """``{workspace id: role}`` the user holds directly."""
        return await self.memberships.scopes_of(user_id, level="workspace")

    async def get_workspace(self, workspace_id: str) -> WorkspaceRecord | None:
        return await self.adapter.get_workspace_by_id(workspace_id=workspace_id)

    async def effective_language(self, workspace: str, known: Collection[str]) -> str:
        """The language the workspace gives the people who chose none: its own, else its
        organization's, else English (``core/languages.py``). ``workspace`` is an id or a
        slug (``/workspace/<slug>`` opens it like its id); unknown: English, so the answer
        tells nothing of which workspaces exist. ``known``: the languages Nexus has."""
        record = await self.adapter.get_workspace_by_id(workspace_id=workspace)
        if record is None:
            record = await self.adapter.get_workspace_by_slug(slug=workspace)
        if record is None:
            return DEFAULT_LANGUAGE
        return effective_language(record.language, record.organization_language, known)

    async def get_workspace_by_slug(self, slug: str) -> WorkspaceRecord | None:
        return await self.adapter.get_workspace_by_slug(slug=slug)

    async def create_workspace(self, workspace: WorkspaceCreateInput) -> WorkspaceRecord:
        """Create a workspace and make ``owner_id`` (the row's column) its admin: in
        "<W> admins" and "<W> workspace" (#1585; owner is no longer assigned).

        The caller checked the right to create it in the organization (bug d:
        never a request field's say-so). A failure after the row exists in IAM
        removes the row again.
        """
        if (
            workspace.slug in configured_workspace_slugs()
            or await self.adapter.workspace_slug_exists(slug=workspace.slug)
        ):
            raise WorkspaceSlugAlreadyExistsError(slug=workspace.slug)
        record = await self.adapter.create_workspace(workspace=workspace)
        try:
            scope = await self.memberships.register_workspace(record.organization_id, record.id)
            # Its access policy (a sub-policy of its organization's) and its groups
            # first, so that its admin joins them.
            await self.defaults.workspace_created(
                defaults_store_of(self.adapter), record.organization_id, record.id, record.name
            )
            await self.memberships.grant(workspace.owner_id, "admin", scope)
        except Exception:
            await self.adapter.delete_workspace(workspace_id=record.id)
            try:
                await self.memberships.drop_scope(record.organization_id, record.id)
                await self.defaults.dropped(defaults_store_of(self.adapter), scope_of(record))
            except Exception:  # noqa: BLE001 - the original failure is what is raised
                logger.exception(f"Could not forget the container of workspace {record.id}")
            raise
        return record

    async def abandon_workspace(self, record: WorkspaceRecord) -> None:
        """Undo a creation that failed after its row and IAM scope existed, in a
        unit of work whose flush may itself have failed: the uncommitted row goes
        with the rollback, the scope (the owner's grant, the set) is dropped
        here, never through a delete that the failed session would refuse."""
        try:
            await self.adapter.rollback()
        finally:
            await self.memberships.drop_scope(record.organization_id, record.id)
            # The rolled-back session holds no record: only the in-process one goes.
            await self.defaults.dropped(None, scope_of(record))

    async def delete_workspace(self, workspace_id: str) -> bool:
        record = await self.adapter.get_workspace_by_id(workspace_id=workspace_id)
        deleted = await self.adapter.delete_workspace(workspace_id=workspace_id)
        if deleted and record is not None:
            await self.memberships.drop_scope(record.organization_id, workspace_id)
            await self.defaults.dropped(defaults_store_of(self.adapter), scope_of(record))
        return deleted

    async def update_workspace(
        self, workspace_id: str, updates: WorkspaceUpdateInput, *, by: Any = None
    ) -> WorkspaceRecord | None:
        """Update the workspace. A new ``owner_id`` becomes an admin of it (owner is
        no longer assigned, #1585): ``by`` is checked (``MembershipDenied`` when IAM
        refuses). A new name renames its access policy and default groups
        (``ContainerDefaults.renamed``)."""
        before = None
        if updates.owner_id is not None or updates.name is not None:
            before = await self.adapter.get_workspace_by_id(workspace_id=workspace_id)
        if updates.owner_id is not None:
            record = before
            scope = await self._scope(workspace_id)
            if record is not None and scope is not None and updates.owner_id != record.owner_id:
                await self.memberships.grant(updates.owner_id, "admin", scope, by=by)
        updated = await self.adapter.update_workspace(workspace_id=workspace_id, updates=updates)
        if updated is not None and before is not None and updated.name != before.name:
            await self.defaults.renamed(
                defaults_store_of(self.adapter),
                scope_of(updated),
                updated.name,
                previous=before.name,
            )
        return updated

    async def get_workspace_stats(self, workspace_id: str) -> WorkspaceStatsRecord | None:
        return await self.adapter.get_workspace_stats(workspace_id=workspace_id)

    async def list_workspace_members(
        self, workspace_id: str, *, with_roles: bool = True
    ) -> list[WorkspaceMemberRecord]:
        """The workspace's members, then the owners and admins of its organization
        who reach it through their org role (``source: "organization"``, read-only:
        that access is managed in Organization > Users). ``with_roles``: each one's
        Role here (``roles``); without it, the list alone."""
        scope = await self._scope(workspace_id)
        if scope is None:
            return []
        members = await self.memberships.members(scope)
        org = org_of(scope)
        inherited = await self.memberships.members(org_below(org)) if org is not None else []
        explicit_ids = {m.user_id for m in members}
        inherited = [m for m in inherited if m.user_id not in explicit_ids]
        users = await self.adapter.get_users_by_ids([m.user_id for m in members + inherited])
        records = [
            WorkspaceMemberRecord(
                id=_member_id(workspace_id, member.user_id),
                workspace_id=workspace_id,
                user_id=member.user_id,
                role=member.role,
                email=users[member.user_id].email,
                name=users[member.user_id].name,
                created_at=member.since,
                principal_id=member.principal_id,
                status=users[member.user_id].status,
                level=member.level,
            )
            for member in members
            if member.user_id in users
        ]
        records += sorted(
            (
                WorkspaceMemberRecord(
                    id=f"org:{member.user_id}",
                    workspace_id=workspace_id,
                    user_id=member.user_id,
                    role=member.role,
                    email=users[member.user_id].email,
                    name=users[member.user_id].name,
                    created_at=None,
                    source="organization",
                    principal_id=member.principal_id,
                    status=users[member.user_id].status,
                    level=member.level,
                )
                for member in inherited
                if member.user_id in users
            ),
            key=lambda record: record.email or "",
        )
        if not with_roles:
            return records
        held = await self.memberships.roles_at(
            scope, [record.principal_id for record in records if record.principal_id]
        )
        for record in records:
            record.roles = [
                MemberRole(role.kind, role.id, role.name, role.scope, role.implied)
                for role in held.get(record.principal_id or "", [])
            ]
        return records

    async def directory_entry(self, workspace_id: str, user_id: str) -> DirectoryEntry | None:
        """The user's place in the directory of the workspace's organization; None
        when they are not in it, or the workspace belongs to no organization."""
        scope = await self._scope(workspace_id)
        org = org_of(scope) if scope is not None else None
        if org is None:
            return None
        directory = await self.memberships.org_directory(org)
        return next((e for e in directory if e.user_id == user_id), None)

    async def member_candidates(
        self, workspace_id: str, q: str, *, people: PeopleServicePort, limit: int = 10
    ) -> list[WorkspaceCandidateRecord]:
        """Who of the workspace's organization may be added to it, matching ``q``
        by name or email: the org directory, minus whoever holds a role in the
        workspace or reaches it through their org role (owners, admins). Nothing
        for fewer than ``MIN_QUERY`` characters or a workspace in no organization;
        at most ``MAX_CANDIDATES``."""
        q = q.strip()
        if len(q) < MIN_QUERY:
            return []
        scope = await self._scope(workspace_id)
        org = org_of(scope) if scope is not None else None
        if org is None:
            return []
        among = {
            entry.user_id: entry
            for entry in await self.memberships.org_directory(org)
            if workspace_id not in entry.workspace_ids and not entry.org_wide
        }
        if not among:
            return []
        limit = min(max(limit, 1), MAX_CANDIDATES)
        # Only the directory is ever shown, whatever the search answers.
        found = [
            u for u in await people.search(q=q, among=set(among), limit=limit) if u.id in among
        ][:limit]
        users = await self.adapter.get_users_by_ids([u.id for u in found])
        return [
            WorkspaceCandidateRecord(
                user_id=u.id,
                email=u.email,
                name=u.name,
                avatar=users[u.id].avatar if u.id in users else None,
                status=people_status(u.status),
                org_role=among[u.id].role,
            )
            for u in found
        ]

    async def remove_workspace_member(self, workspace_id: str, user_id: str, *, by: Any) -> bool:
        scope = await self._scope(workspace_id)
        if scope is None:
            return False
        if await self.memberships.role_at(user_id, scope) == "owner":
            await self.memberships.check(user_id, None, scope, by=by)
            await self._keep_an_owner(scope, user_id)
        return await self.memberships.revoke(user_id, scope, by=by)

    async def update_workspace_member(
        self, workspace_id: str, user_id: str, updates: dict[str, Any], *, by: Any
    ) -> bool:
        role = updates.get("role")
        if role not in ROLE_NAMES:
            return False
        scope = await self._scope(workspace_id)
        if scope is None:
            return False
        held = await self.memberships.role_at(user_id, scope)
        if held is None:
            return False
        if held == "owner" and role != "owner":
            await self.memberships.check(user_id, role, scope, by=by)
            await self._keep_an_owner(scope, user_id)
        await self.memberships.grant(user_id, role, scope, by=by)
        return True

    async def _keep_an_owner(self, scope: str, leaving: str) -> None:
        owners = [m for m in await self.memberships.members(scope) if m.role == "owner"]
        if all(m.user_id == leaving for m in owners):
            raise LastOwnerError(scope)

    async def list_inference_servers(self, workspace_id: str) -> list[InferenceServerRecord]:
        return await self.adapter.list_inference_servers(workspace_id=workspace_id)

    async def create_inference_server(
        self,
        workspace_id: str,
        name: str,
        server_type: str,
        endpoint: str,
        description: str | None,
        enabled: bool,
        api_key: str | None,
        health_path: str | None,
        models_path: str | None,
    ) -> InferenceServerRecord:
        return await self.adapter.create_inference_server(
            InferenceServerCreateInput(
                id=str(uuid4()),
                workspace_id=workspace_id,
                name=name,
                type=server_type,
                endpoint=endpoint.rstrip("/"),
                description=description,
                enabled=enabled,
                api_key=api_key,
                health_path=health_path,
                models_path=models_path,
            )
        )

    async def update_inference_server(
        self,
        workspace_id: str,
        server_id: str,
        name: str | None,
        endpoint: str | None,
        description: str | None,
        enabled: bool | None,
        api_key: str | None,
        health_path: str | None,
        models_path: str | None,
    ) -> InferenceServerRecord | None:
        clean_endpoint = endpoint.rstrip("/") if endpoint is not None else None
        return await self.adapter.update_inference_server(
            workspace_id=workspace_id,
            server_id=server_id,
            updates=InferenceServerUpdateInput(
                name=name,
                endpoint=clean_endpoint,
                description=description,
                enabled=enabled,
                api_key=api_key,
                health_path=health_path,
                models_path=models_path,
            ),
        )

    async def delete_inference_server(self, workspace_id: str, server_id: str) -> bool:
        return await self.adapter.delete_inference_server(
            workspace_id=workspace_id,
            server_id=server_id,
        )

    async def update_workspace_logo(
        self, workspace_id: str, logo_url: str | None
    ) -> WorkspaceRecord | None:
        return await self.adapter.set_workspace_logo(workspace_id=workspace_id, logo_url=logo_url)
