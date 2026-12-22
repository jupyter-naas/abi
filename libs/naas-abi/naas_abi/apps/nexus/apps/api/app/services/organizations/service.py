from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4

from naas_abi.apps.nexus.apps.api.app.core.configured_slugs import configured_organization_slugs
from naas_abi.apps.nexus.apps.api.app.core.languages import SUPPORTED_LANGUAGES, effective_language
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ, Authz
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    ContainerDefaults,
    OfferSourceNotFoundError,
    defaults_store_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import (
    ADMINS,
    CAPABILITY,
    MEMBERSHIP,
    MEMBERSHIPS,
    ROLE_NAMES,
    DirectoryEntry,
    Memberships,
    Seat,
    best,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    is_workspace_container,
    nexus_resource,
    org_below,
    org_container,
    workspace_container,
    workspace_of,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.domain_proof import (
    domain_token,
    is_public_mail_domain,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.port import (
    OrganizationCreateInput,
    OrganizationDomainCreateInput,
    OrganizationDomainRecord,
    OrganizationMemberAccountRecord,
    OrganizationMemberDetailsRecord,
    OrganizationMemberProfileRecord,
    OrganizationMemberRecord,
    OrganizationPermissionPort,
    OrganizationRecord,
    OrganizationUpdateInput,
    OrganizationWorkspaceMembershipRecord,
    OrganizationWorkspaceRecord,
    UserOrganizationMembershipRecord,
    UserRecord,
)
from naas_abi_core import logger


class OrganizationHasWorkspacesError(Exception):
    """An organization is deleted once it has no workspace: these are left."""

    def __init__(self, org_id: str, workspaces: list[tuple[str, str]]) -> None:
        names = ", ".join(f"{name} ({ws_id})" for ws_id, name in workspaces)
        super().__init__(f"Organization {org_id} still has workspaces: {names}. Delete them first")
        self.org_id = org_id
        self.workspaces = workspaces


@dataclass
class MemberWorkspaceAccess:
    workspace_id: str
    name: str
    slug: str
    role: str
    #: "workspace" for an explicit membership or ownership, "organization" when
    #: the org role (owner/admin) gives the higher role.
    source: str


def member_workspace_access(
    *,
    user_id: str,
    inherited_role: str | None,
    workspaces: list[OrganizationWorkspaceRecord],
    memberships: list[OrganizationWorkspaceMembershipRecord],
) -> list[MemberWorkspaceAccess]:
    """The member's effective role on each workspace of the org: the highest of the
    role they hold in it, ownership of it, and the organization-wide role their
    org role carries (``inherited_role``: an org owner or admin)."""
    explicit = {m.workspace_id: m.role for m in memberships if m.user_id == user_id}
    access: list[MemberWorkspaceAccess] = []
    for workspace in workspaces:
        own = best(
            [
                r
                for r in (
                    explicit.get(workspace.id),
                    "owner" if workspace.owner_id == user_id else None,
                )
                if r
            ]
        )
        role = best([r for r in (own, inherited_role) if r])
        if role is None:
            continue
        source = "workspace" if own == role else "organization"
        access.append(
            MemberWorkspaceAccess(
                workspace_id=workspace.id,
                name=workspace.name,
                slug=workspace.slug,
                role=role,
                source=source,
            )
        )
    return access


@dataclass
class OrganizationPermissionError(PermissionError):
    org_id: str
    user_id: str

    def __str__(self) -> str:
        return "organization_access_denied"


@dataclass
class LastOwnerError(ValueError):
    """The change would leave the organization without an owner."""

    scope: str

    def __str__(self) -> str:
        return "last_owner"


@dataclass
class OrganizationOwnerRemovalError(ValueError):
    """An org owner is not removed from the organization: demoted first, by an owner
    (so the last owner never leaves)."""

    org_id: str
    user_id: str

    def __str__(self) -> str:
        return "owner_removal"


def new_org_id() -> str:
    return f"org-{uuid4().hex[:12]}"


def _member_id(org_id: str, user_id: str) -> str:
    return f"member-{org_id}-{user_id}"


def _member_record(
    org_id: str,
    member: DirectoryEntry,
    user: UserRecord,
    profile: OrganizationMemberProfileRecord | None,
) -> OrganizationMemberRecord:
    """A member as the organization shows them: the full name is always the
    account's; the picture, organization, job title and the rest are what the
    organization set (the account falls back to them, never the other way round);
    the bio falls back to the account's."""
    profile = profile or OrganizationMemberProfileRecord()
    return OrganizationMemberRecord(
        id=_member_id(org_id, member.user_id),
        organization_id=org_id,
        user_id=member.user_id,
        role=member.role,
        source=member.source,
        status=user.status,
        email=user.email,
        name=user.name,
        created_at=member.since,
        principal_id=member.principal_id,
        level=member.level,
        bio=profile.bio if profile.bio is not None else user.bio,
        avatar=profile.avatar,
        organization=profile.organization,
        job_title=profile.job_title,
        service_line=profile.service_line,
        country=profile.country,
        interest=profile.interest,
    )


@dataclass
class OrganizationSlugAlreadyExistsError(ValueError):
    slug: str

    def __str__(self) -> str:
        return f"organization_slug_exists:{self.slug}"


@dataclass
class OrganizationOfferSourceNotFoundError(LookupError):
    """A new organization asked to start from the offer of an organization with none
    (unknown, or its defaults not made); nothing was made."""

    org_id: str

    def __str__(self) -> str:
        return f"organization_offer_source_not_found:{self.org_id}"


@dataclass
class OrganizationMemberAlreadyExistsError(ValueError):
    org_id: str
    user_id: str

    def __str__(self) -> str:
        return "organization_member_already_exists"


@dataclass
class OrganizationDomainAlreadyExistsError(ValueError):
    domain: str

    def __str__(self) -> str:
        return "organization_domain_already_exists"


@dataclass
class OrganizationDomainNotAllowedError(ValueError):
    domain: str

    def __str__(self) -> str:
        return "organization_domain_not_allowed"


class OrganizationService:
    """Organizations and their members.

    Membership is IAM's: a member holds ``builtin.<role>`` at the organization's
    container (``abi:nexus:organization/<org>``), and org membership never grants a
    workspace (owners and admins also hold theirs below it, which reaches each).
    ``by`` names the signed-in user making a change, whose own rights IAM checks
    (an admin can never grant, demote or remove an owner).
    """

    def __init__(
        self,
        adapter: OrganizationPermissionPort,
        memberships: Memberships = MEMBERSHIPS,
        authz: Authz | None = None,
        defaults: ContainerDefaults = CONTAINER_DEFAULTS,
    ):
        self.adapter = adapter
        self.memberships = memberships
        self._authz = authz or AUTHZ
        self.defaults = defaults

    async def get_organization_role(self, user_id: str, org_id: str) -> str | None:
        """Their role at the organization; a platform admin's is admin everywhere
        (``builtin.platform_admin`` covers every container, with no group of it)."""
        if user_id in await self.memberships.platform_admins():
            return "admin"
        return await self.memberships.role_at(user_id, org_container(org_id))

    async def organization_roles(self, user_id: str, org_ids: list[str]) -> dict[str, str]:
        """``get_organization_role`` of each organization, from one read."""
        if user_id in await self.memberships.platform_admins():
            return dict.fromkeys(org_ids, "admin")
        return await self.memberships.scopes_of(user_id, level="org")

    async def require_organization_access(self, user_id: str, org_id: str) -> str:
        role = await self.get_organization_role(user_id=user_id, org_id=org_id)
        if role is None:
            raise OrganizationPermissionError(org_id=org_id, user_id=user_id)
        return role

    async def list_organizations(self, user_id: str) -> list[OrganizationRecord]:
        """The organizations IAM lets the user list (``nexus:ListOrganizations``)."""
        rows = await self.adapter.list_all_organizations()
        return await self._authz.filter(
            "ListOrganizations",
            rows,
            user=user_id,
            resource_of=lambda row: org_container(row.id),
        )

    async def get_organization(self, org_id: str) -> OrganizationRecord | None:
        return await self.adapter.get_organization_by_id(org_id=org_id)

    async def get_organization_by_slug(self, slug: str) -> OrganizationRecord | None:
        return await self.adapter.get_organization_by_slug(slug=slug)

    async def language_of(self, key: str, known: Collection[str] = SUPPORTED_LANGUAGES) -> str:
        """An organization's language, by id, else by slug: always one (``en`` when it has none).
        Unknown: English, so the answer tells nothing of which organizations exist.
        ``known``: the languages Nexus has."""
        record = await self.adapter.get_organization_by_id(org_id=key)
        if record is None:
            record = await self.adapter.get_organization_by_slug(slug=key)
        return effective_language(None, record.default_language if record else None, known)

    async def create_organization(
        self,
        *,
        name: str,
        slug: str,
        owner_id: str,
        now: datetime,
        logo_url: str | None = None,
        logo_rectangle_url: str | None = None,
        logo_emoji: str | None = None,
        primary_color: str | None = "#22c55e",
        accent_color: str | None = None,
        background_color: str | None = None,
        font_family: str | None = None,
        font_url: str | None = None,
        login_card_max_width: str | None = None,
        login_card_padding: str | None = None,
        login_card_color: str | None = None,
        login_text_color: str | None = None,
        login_input_color: str | None = None,
        login_border_radius: str | None = None,
        login_bg_image_url: str | None = None,
        show_terms_footer: bool = True,
        show_powered_by: bool = True,
        login_footer_text: str | None = None,
        secondary_logo_url: str | None = None,
        show_logo_separator: bool = False,
        default_theme: str | None = None,
        org_id: str | None = None,
        identity: Mapping[str, str | None] | None = None,
        offer_from: str | None = None,
    ) -> OrganizationRecord:
        """``org_id``: decided by the caller that checked the create on the new
        organization's own name (``new_org_id``); made here when None. ``identity``:
        the legal name, website, address... (``OrganizationCreateInput``'s identity
        fields), as Organization Settings > General edits them. ``offer_from``: another
        organization whose offer the new one copies (the route checked the caller may
        read it), rather than the platform's default for new organizations
        (``OrganizationOfferSourceNotFoundError`` when it has none: nothing is made)."""
        if slug in configured_organization_slugs() or await self.adapter.organization_slug_exists(
            slug=slug
        ):
            raise OrganizationSlugAlreadyExistsError(slug=slug)
        store = defaults_store_of(self.adapter)
        if offer_from and (store is None or await store.get(org_container(offer_from)) is None):
            raise OrganizationOfferSourceNotFoundError(offer_from)

        org_id = org_id or new_org_id()
        record = await self.adapter.create_organization(
            OrganizationCreateInput(
                id=org_id,
                name=name,
                slug=slug,
                owner_id=owner_id,
                logo_url=logo_url,
                logo_rectangle_url=logo_rectangle_url,
                logo_emoji=logo_emoji,
                primary_color=primary_color,
                accent_color=accent_color,
                background_color=background_color,
                font_family=font_family,
                font_url=font_url,
                login_card_max_width=login_card_max_width,
                login_card_padding=login_card_padding,
                login_card_color=login_card_color,
                login_text_color=login_text_color,
                login_input_color=login_input_color,
                login_border_radius=login_border_radius,
                login_bg_image_url=login_bg_image_url,
                show_terms_footer=show_terms_footer,
                show_powered_by=show_powered_by,
                login_footer_text=login_footer_text,
                secondary_logo_url=secondary_logo_url,
                show_logo_separator=show_logo_separator,
                default_theme=default_theme,
                created_at=now,
                updated_at=now,
                **dict(identity or {}),
            )
        )
        # The row exists before IAM knows it, and memberships live only in IAM:
        # an organization nobody owns could not be administered or deleted, so a
        # failure undoes what was done (the compensation of create_workspace).
        try:
            scope = await self.memberships.register_org(record.id)
            # Its access policy (nothing, the platform admin widens it) and its
            # groups first; its creator is its first admin (owner is no longer
            # assigned, #1585).
            await self.defaults.org_created(store, record.id, name, offer_from=offer_from)
            await self.memberships.grant(owner_id, "admin", scope)
        except OfferSourceNotFoundError as exc:
            await self._undo_create(record.id)
            raise OrganizationOfferSourceNotFoundError(exc.org_id) from exc
        except Exception:
            await self._undo_create(record.id)
            raise
        return record

    async def delete_organization(self, org_id: str) -> bool:
        """Delete an organization that has no workspace left: its row, then its IAM
        container with what it owns (``drop_scope``), then its access policy. One
        with workspaces is refused (``OrganizationHasWorkspacesError``, naming them):
        deleting their data with it is not this call's to decide. The route checked
        ``DeleteOrganization`` on the organization."""
        # Held first, so a workspace made in it meanwhile waits for this transaction,
        # then finds it gone, never survives it with no organization.
        if not await self.adapter.lock_organization(org_id=org_id):
            return False
        workspaces = await self.adapter.list_workspaces_for_org(org_id=org_id)
        if workspaces:
            raise OrganizationHasWorkspacesError(org_id, [(w.id, w.name) for w in workspaces])
        # Deleting the container deletes those inside it: none may be left there.
        inside = await self.memberships.containers_in(org_id)
        if inside:
            raise OrganizationHasWorkspacesError(org_id, [(name, name) for name in inside])
        deleted = await self.adapter.delete_organization(org_id=org_id)
        if deleted:
            await self.memberships.drop_scope(org_id, None)
            await self.defaults.dropped(defaults_store_of(self.adapter), org_container(org_id))
        return deleted

    async def _undo_create(self, org_id: str) -> None:
        for undo in (
            lambda: self.memberships.drop_scope(org_id, None),
            lambda: self.defaults.dropped(defaults_store_of(self.adapter), org_container(org_id)),
            lambda: self.adapter.delete_organization(org_id=org_id),
        ):
            try:
                await undo()
            except Exception:  # noqa: BLE001 - the original failure is what is raised
                logger.exception(f"Could not undo the creation of organization {org_id}")

    async def update_organization(
        self,
        org_id: str,
        updates: OrganizationUpdateInput,
    ) -> OrganizationRecord | None:
        """A new slug is refused when another organization holds it or the
        configuration names it (``OrganizationSlugAlreadyExistsError``). A new name
        renames its access policy and default groups (``ContainerDefaults.renamed``)."""
        before = None
        if updates.name is not None:
            before = await self.adapter.get_organization_by_id(org_id=org_id)
        if "slug" in (updates.set_fields or ()) or updates.slug is not None:
            current = before or await self.adapter.get_organization_by_id(org_id=org_id)
            if current is None:
                return None
            slug = updates.slug
            if not slug:
                raise OrganizationSlugAlreadyExistsError(slug="")
            if slug != current.slug and (
                slug in configured_organization_slugs()
                or await self.adapter.organization_slug_exists(slug=slug)
            ):
                raise OrganizationSlugAlreadyExistsError(slug=slug)
        updated = await self.adapter.update_organization(org_id=org_id, updates=updates)
        if updated is not None and before is not None and updated.name != before.name:
            await self.defaults.renamed(
                defaults_store_of(self.adapter),
                org_container(org_id),
                updated.name,
                previous=before.name,
            )
        return updated

    async def list_workspaces(self, org_id: str, user_id: str) -> list[OrganizationWorkspaceRecord]:
        """The org's workspaces the user may list (``nexus:ListWorkspaces``)."""
        rows = await self.adapter.list_workspaces_for_org(org_id=org_id)
        return await self._authz.filter(
            "ListWorkspaces",
            rows,
            user=user_id,
            resource_of=lambda row: nexus_resource(
                "workspace", container=workspace_container(org_id, row.id)
            ),
        )

    async def list_all_workspaces(self, org_id: str) -> list[OrganizationWorkspaceRecord]:
        return await self.adapter.list_workspaces_for_org(org_id=org_id)

    async def list_workspace_memberships(
        self, org_id: str
    ) -> list[OrganizationWorkspaceMembershipRecord]:
        """Who holds a role in each of the org's workspaces, workspace by workspace: read
        in one pass over IAM's role attachments (``members_of``), not one per workspace."""
        workspaces = await self.adapter.list_workspaces_for_org(org_id=org_id)
        scopes = {ws.id: workspace_container(org_id, ws.id) for ws in workspaces}
        held = await self.memberships.members_of(list(scopes.values())) if scopes else {}
        return [
            OrganizationWorkspaceMembershipRecord(
                user_id=member.user_id, workspace_id=workspace.id, role=member.role
            )
            for workspace in workspaces
            for member in held.get(scopes[workspace.id], [])
        ]

    async def list_all_memberships(self) -> list[UserOrganizationMembershipRecord]:
        """Every user's organizations across the platform (Platform Settings), from
        IAM: their org role, or None when a workspace of the org is all they hold."""
        directories = await self.memberships.org_directories()
        found = [
            UserOrganizationMembershipRecord(
                user_id=member.user_id,
                organization_id=org.id,
                organization_name=org.name,
                role=member.role,
            )
            for org in await self.adapter.list_all_organizations()
            for member in directories.get(org.id, [])
        ]
        return sorted(found, key=lambda m: (m.user_id, m.organization_name))

    async def in_directory(self, org_id: str, user_id: str) -> bool:
        """Whether the user is in the organization's directory: a role in it or in
        one of its workspaces."""
        return await self._directory_entry(org_id, user_id) is not None

    async def _directory_entry(self, org_id: str, user_id: str) -> DirectoryEntry | None:
        return next(
            (e for e in await self.memberships.org_directory(org_id) if e.user_id == user_id),
            None,
        )

    async def list_members(self, org_id: str) -> list[OrganizationMemberRecord]:
        """The organization's directory (``Memberships.org_directory``): its members,
        then whoever holds a role only in one of its workspaces (``role`` None,
        ``source`` "workspace")."""
        members = await self.memberships.org_directory(org_id)
        users = await self.adapter.get_users_by_ids([m.user_id for m in members])
        profiles = await self.adapter.list_organization_member_profiles(org_id)
        return [
            _member_record(org_id, member, users[member.user_id], profiles.get(member.user_id))
            for member in members
            if member.user_id in users
        ]

    async def get_organization_member(
        self, org_id: str, user_id: str
    ) -> OrganizationMemberRecord | None:
        """One member of the directory, as ``list_members`` shows them: their entry, then
        their account and their profile alone, never every member's (#1608)."""
        entry = await self._directory_entry(org_id, user_id)
        if entry is None:
            return None
        user = (await self.adapter.get_users_by_ids([user_id])).get(user_id)
        if user is None:
            return None
        profile = await self.adapter.get_organization_member_profile(org_id, user_id)
        return _member_record(org_id, entry, user, profile)

    async def update_member_role(
        self,
        org_id: str,
        user_id: str,
        role: str,
        *,
        by: Any,
    ) -> OrganizationMemberRecord | None:
        if role not in ROLE_NAMES:
            return None
        scope = org_container(org_id)
        held = await self.memberships.role_at(user_id, scope)
        # Someone with workspace access only is given their first org role here.
        if held is None and not await self.in_directory(org_id, user_id):
            return None
        if held == "owner" and role != "owner":
            await self.memberships.check(user_id, role, scope, by=by)
            await self._keep_an_owner(scope, user_id)
        await self.memberships.grant(user_id, role, scope, by=by)
        return await self.get_organization_member(org_id, user_id)

    async def get_member_details(
        self, org_id: str, user_id: str
    ) -> OrganizationMemberDetailsRecord | None:
        member = await self.get_organization_member(org_id, user_id)
        account = await self.adapter.get_member_account(user_id)
        if member is None or account is None:
            return None
        profile = await self.adapter.get_organization_member_profile(org_id, user_id)
        return OrganizationMemberDetailsRecord(
            member=member,
            account=account,
            organization_profile=profile or OrganizationMemberProfileRecord(),
        )

    async def get_member_profile(
        self, org_id: str | None, user_id: str
    ) -> tuple[OrganizationMemberAccountRecord | None, OrganizationMemberProfileRecord | None]:
        """Someone's account and, in ``org_id``, the profile it set for them (None when it set
        none, or for a workspace in no organization): what a workspace's page shows of them."""
        account = await self.adapter.get_member_account(user_id)
        profile = (
            await self.adapter.get_organization_member_profile(org_id, user_id) if org_id else None
        )
        return account, profile

    async def get_member_workspace_access(
        self, org_id: str, user_id: str
    ) -> list[MemberWorkspaceAccess]:
        return member_workspace_access(
            user_id=user_id,
            inherited_role=await self.memberships.inherited_role(user_id, org_id),
            workspaces=await self.list_all_workspaces(org_id=org_id),
            memberships=await self.list_workspace_memberships(org_id=org_id),
        )

    async def update_member_profile(
        self,
        org_id: str,
        user_id: str,
        *,
        name: str | None = None,
        organization: str | None = None,
        job_title: str | None = None,
        bio: str | None = None,
        service_line: str | None = None,
        country: str | None = None,
        interest: str | None = None,
    ) -> OrganizationMemberRecord | None:
        """Edit the member's profile in this organization only (never the account)."""
        entry = await self._directory_entry(org_id, user_id)
        if entry is None:
            return None
        await self.adapter.update_organization_member_profile(
            org_id=org_id,
            user_id=user_id,
            name=name,
            organization=organization,
            job_title=job_title,
            bio=bio,
            service_line=service_line,
            country=country,
            interest=interest,
            role=entry.role,
        )
        return await self.get_organization_member(org_id, user_id)

    async def set_member_avatar(self, org_id: str, user_id: str, avatar: str | None) -> str | None:
        """Set or clear the org avatar; returns the previous org avatar to clean up."""
        entry = await self._directory_entry(org_id, user_id)
        if entry is None:
            return None
        return await self.adapter.set_organization_member_avatar(
            org_id=org_id, user_id=user_id, avatar=avatar, role=entry.role
        )

    async def remove_member(self, org_id: str, user_id: str, *, by: Any) -> bool:
        """Drop the member's role; the owners are removed by changing their role first."""
        scope = org_container(org_id)
        held = await self.memberships.role_at(user_id, scope)
        if held is None or held == "owner":
            return False
        return await self.memberships.revoke(user_id, scope, by=by)

    async def remove_from_organization(
        self, org_id: str, user_id: str, *, by: Any
    ) -> list[str] | None:
        """Take the person out of the organization in one step (#1589): every group
        of it they are in ("<O> admins", "<O> people", the organization's capability
        groups, and each of its workspaces' "<W> admins" and "<W> workspace"), on
        behalf of ``by`` (IAM decides each). In a container recorded before #1585,
        the role held there. Their account, their level and what they hold in other
        organizations stay. Returns the workspaces they left; None when they are not
        in the organization's directory.

        The organization's last admin is ``LastOrgAdminError`` (409); an org owner of
        before is refused (``OrganizationOwnerRemovalError``), a workspace's last
        owner of before is ``LastOwnerError``. Every change is checked before the
        first is made, so a refusal leaves everything as it was."""
        if not await self.in_directory(org_id, user_id):
            return None
        org_scope, below = org_container(org_id), org_below(org_id)
        roles = await self.memberships.roles_of(user_id)
        if "owner" in (roles.get(org_scope), roles.get(below)):
            raise OrganizationOwnerRemovalError(org_id=org_id, user_id=user_id)
        workspaces = [
            c for c in await self.memberships.containers_in(org_id) if is_workspace_container(c)
        ]
        capabilities = [
            Seat(org_scope, CAPABILITY, str(g.id))
            for g in await self.memberships.capability_groups(org_id)
            if g.owner_scope == org_scope
        ]
        # What they administer first, then the capabilities, then where they work.
        seats = (
            [Seat(org_scope, ADMINS), *(Seat(w, ADMINS) for w in workspaces)]
            + capabilities
            + [*(Seat(w, MEMBERSHIP) for w in workspaces), Seat(org_scope, MEMBERSHIP)]
        )
        held = await self.memberships.held_seats(user_id, seats)
        leaving = [s for s in seats if s in held]
        await self.memberships.check_leaving(user_id, leaving, by=by)
        for scope in workspaces:
            if roles.get(scope) == "owner":
                await self._keep_an_owner(scope, user_id)
        for seat in leaving:
            await self.memberships.leave_seat(user_id, seat, by=by)
        if below in roles and org_scope not in roles:
            # A role below the organization with none at it (attached by hand): taken
            # as ``api``, on the authority the route checked (RemoveOrganizationMember
            # at the organization); an org admin holds nothing below it to detach.
            await self.memberships.revoke(user_id, below)
        return sorted(
            workspace_of(s.container) or s.container
            for s in leaving
            if s.kind == MEMBERSHIP and s.container != org_scope
        )

    async def _keep_an_owner(self, scope: str, leaving: str) -> None:
        owners = [m for m in await self.memberships.members(scope) if m.role == "owner"]
        if all(m.user_id == leaving for m in owners):
            raise LastOwnerError(scope)

    async def list_domains(self, org_id: str) -> list[OrganizationDomainRecord]:
        return await self.adapter.list_organization_domains(org_id=org_id)

    async def add_domain(
        self,
        org_id: str,
        domain: str,
        now: datetime,
    ) -> OrganizationDomainRecord:
        """Claim ``domain`` for the organization, unverified, with its proof token
        (``domain_proof.domain_token``). A public mail domain is refused. A domain
        another organization verified is refused; one it only claimed is not its
        until proven, so the claim moves here (the proof decides)."""
        domain = domain.strip().lower()
        if is_public_mail_domain(domain):
            raise OrganizationDomainNotAllowedError(domain=domain)
        token = domain_token(org_id, domain)
        existing = await self.adapter.get_domain_by_name(domain)
        if existing is not None:
            if existing.is_verified:
                raise OrganizationDomainAlreadyExistsError(domain=domain)
            if existing.organization_id == org_id:
                return existing
            claimed = await self.adapter.claim_unverified_domain(existing.id, org_id, token, now)
            if claimed is None:
                raise OrganizationDomainAlreadyExistsError(domain=domain)
            return claimed
        return await self.adapter.create_organization_domain(
            OrganizationDomainCreateInput(
                id=str(uuid4()),
                organization_id=org_id,
                domain=domain,
                verification_token=token,
                created_at=now,
            )
        )

    async def verify_domain(
        self,
        org_id: str,
        domain_id: str,
        verified_at: datetime,
    ) -> OrganizationDomainRecord | None:
        return await self.adapter.verify_organization_domain(
            org_id=org_id,
            domain_id=domain_id,
            verified_at=verified_at,
        )

    async def get_domain(self, org_id: str, domain_id: str) -> OrganizationDomainRecord | None:
        return await self.adapter.get_organization_domain(org_id=org_id, domain_id=domain_id)

    async def delete_domain(self, org_id: str, domain_id: str) -> bool:
        return await self.adapter.delete_organization_domain(org_id=org_id, domain_id=domain_id)

    async def set_domain_provider(
        self, org_id: str, domain_id: str, provider: str | None
    ) -> OrganizationDomainRecord | None:
        """Route the domain's logins to a configured identity provider; the
        caller checked that ``provider`` is one."""
        return await self.adapter.set_organization_domain_provider(
            org_id=org_id, domain_id=domain_id, provider=provider
        )
