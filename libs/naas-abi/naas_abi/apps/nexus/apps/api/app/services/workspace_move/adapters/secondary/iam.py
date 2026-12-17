"""``MoveAccessPort`` on the engine's IAM (in process, ``services/iam/runtime``).

Reads and writes are made as Nexus (``api``) for no user, as ``container_defaults``
does: the service decided first whether the caller may move the workspace. IAM's own
work is in core (``IAMService.move_container``); this adapter adds what Nexus knows:
which policy is "<W> access" and "<O> access" (``container_defaults``), what an offer
is (``workspace_offer``) and who administers an organization (``memberships``).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import authz as authz_module
from naas_abi.apps.nexus.apps.api.app.services.iam import runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    ContainerDefaults,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.levels import LEVELS, MEMBER, top_of
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS, Memberships
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    ORGANIZATION,
    SERVICE,
    WORKSPACE,
    org_below,
    org_container,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.offer_cut import next_document
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.port import (
    AccessChange,
    AccessSnapshot,
    DetachedPolicy,
    MoveAccessPort,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, ResourceNotFoundError
from naas_abi_core.services.iam.names import (
    is_membership_scope,
    rebased,
    rebased_json,
    within,
)
from starlette.concurrency import run_in_threadpool

# How far up a chain of policies is read (core ``policy.MAX_DEPTH``).
MAX_CHAIN = 8
ADMIN_ROLES = frozenset({"owner", "admin"})


def _as_api(work: Any) -> Any:
    with as_service_account("api"):
        return work(runtime.iam())


class WorkspaceMoveAccessIam(MoveAccessPort):
    def __init__(
        self,
        *,
        defaults: ContainerDefaults = CONTAINER_DEFAULTS,
        memberships: Memberships = MEMBERSHIPS,
        authz: Any = None,
    ) -> None:
        self.defaults = defaults
        self.memberships = memberships
        self.authz = authz or authz_module.AUTHZ

    async def _run(self, work: Any) -> Any:
        return await run_in_threadpool(lambda: _as_api(work))

    async def may_move(
        self, caller: str, from_organization: str | None, to_organization: str
    ) -> bool:
        try:
            if await self.authz.allowed("ManageSystem", user=caller):
                return True  # the platform admin
        except runtime.IAMUnavailableError:
            return False
        if from_organization is None:
            return False
        for organization in (from_organization, to_organization):
            role = await self.memberships.role_at(caller, org_container(organization))
            if role not in ADMIN_ROLES:
                return False
        return True

    async def container_of(self, workspace_id: str) -> str | None:
        return await self._run(lambda iam: iam.container(SERVICE, WORKSPACE, workspace_id))

    async def organization_access(self, organization_id: str) -> str | None:
        known = await self._run(lambda iam: iam.container(SERVICE, ORGANIZATION, organization_id))
        if known is None:
            return None
        record = await self.defaults.record_of(org_container(organization_id))
        # "<O2> access": a moved workspace goes under it.
        return getattr(record, "access_policy_id", None) or None

    async def access_change(
        self, container: str, from_organization: str | None, to_access: str | None
    ) -> AccessChange:
        record = await self.defaults.record_of(container)
        policy_id = getattr(record, "access_policy_id", None) or None
        organization = org_container(from_organization) if from_organization else None

        def work(iam: Any) -> AccessChange:
            detached = _detached(iam, container, organization)
            policy = _policy(iam, policy_id)
            if policy is None:
                return AccessChange(None, None, to_access, detached=detached)
            chain = [p.document for p in _chain(iam, to_access)]
            document, dropped, trimmed = next_document(
                policy.document, organization=organization, workspace=container, chain=chain
            )
            return AccessChange(policy.id, document, to_access, dropped, trimmed, detached)

        return await self._run(work)

    async def losing(
        self, container: str, from_organization: str | None, to_organization: str
    ) -> list[tuple[str, str]]:
        if from_organization is None:
            return []
        inherited = await self.memberships.members(org_below(from_organization))
        if not inherited:
            return []
        stay = {m.user_id for m in await self.memberships.members(container)}
        stay |= {m.user_id for m in await self.memberships.members(org_below(to_organization))}
        stay |= await self.memberships.platform_admins()
        return [(m.user_id, m.role) for m in inherited if m.user_id not in stay]

    async def keep(
        self, before: str, after: str, user_ids: tuple[str, ...], snapshot: AccessSnapshot
    ) -> None:
        # The record is still under its old name: the rows follow the move later.
        record = await self.defaults.record_of(before)
        grouped = record is not None and await self.defaults.is_grouped(record)
        for user_id in user_ids:
            if not grouped:
                # A workspace recorded before #1585: the member role attached at it.
                await self.memberships.grant(user_id, MEMBER, after)
                snapshot.roles.append((user_id, after))
                continue
            group = str(record.members_group_id)  # type: ignore[union-attr]
            principal = await self.memberships.principal_id(user_id)

            def join(iam: Any, group: str = group, principal: str = principal) -> bool:
                # As Nexus for no user: the move's caller was decided first, and the
                # person's first tie to O2 is this membership.
                if principal in iam.list_group_members(group):
                    return False
                iam.add_group_member(group, principal)
                return True

            if await self._run(join):
                snapshot.joined.append((group, principal))
            top = top_of(after)
            if top is not None and await self.memberships.level_of(user_id, after) is None:
                # In a workspace, someone with no level is a Member: of the
                # organization it moved into (#905).
                if top not in snapshot.made_levels and not await self._run(
                    lambda iam, top=top: LEVELS.peek_of(iam, top) is not None
                ):
                    snapshot.made_levels.append(top)
                await self.memberships.set_level(user_id, MEMBER, top=top, by=None)
                snapshot.levels.append((user_id, top))

    async def grants_at(self, grant_ids: tuple[str, ...], container: str) -> tuple[str, ...]:
        def work(iam: Any) -> tuple[str, ...]:
            found = []
            for grant_id in grant_ids:
                grant = iam.store.get_pending_grant(grant_id)
                if grant is not None and grant.scope and within(grant.scope, container):
                    found.append(grant_id)
            return tuple(found)

        return await self._run(work)

    async def snapshot(self, container: str, change: AccessChange) -> AccessSnapshot:
        from naas_abi_core.services.iam.names import parent_of

        def work(iam: Any) -> AccessSnapshot:
            return AccessSnapshot(
                container=container,
                parent=parent_of(container),
                policy=_policy(iam, change.policy_id),
            )

        return await self._run(work)

    async def move_container(self, snapshot: AccessSnapshot, to_organization: str) -> str:
        def work(iam: Any) -> str:
            moved = iam.move_container(snapshot.container, org_container(to_organization))
            snapshot.moved_to = moved.after
            return str(moved.after)

        return await self._run(work)

    async def apply(self, container: str, change: AccessChange, snapshot: AccessSnapshot) -> None:
        before = snapshot.container

        def work(iam: Any) -> None:
            if change.policy_id is not None and change.document is not None:
                current = iam.get_policy(change.policy_id)
                iam.update_policy(
                    change.policy_id,
                    expected_revision=current.revision,
                    document=rebased_json(change.document, before, container),
                    parent=change.parent_id or "",
                )
            for detached in change.detached:
                scope = rebased(detached.scope, before, container)
                if iam.detach_policy(detached.policy_id, detached.principal_id, scope):
                    snapshot.detached.append(detached)

        await self._run(work)

    async def drop_grants(self, grant_ids: tuple[str, ...], snapshot: AccessSnapshot) -> None:
        def work(iam: Any) -> None:
            for grant_id in grant_ids:
                grant = iam.store.get_pending_grant(grant_id)
                if grant is None:
                    continue
                if iam.revoke_pending_grant(grant_id):
                    # Its scope as it was before the move: restored after it is undone.
                    snapshot.grants.append(replace(grant, scope=_before(grant.scope, snapshot)))

        await self._run(work)

    async def restore(self, snapshot: AccessSnapshot) -> None:
        for user_id, top in snapshot.levels:
            await self.memberships.clear_level(user_id, top)

        def unmake(iam: Any) -> None:
            for top in snapshot.made_levels:
                found = LEVELS.peek_of(iam, top)
                if found is not None:
                    for group in found.level_groups:
                        iam.delete_group(group)
                LEVELS.forget_top(top)

        if snapshot.made_levels:
            await self._run(unmake)
        for user_id, container in snapshot.roles:
            await self.memberships.revoke(user_id, container)

        def work(iam: Any) -> None:
            for group, principal in snapshot.joined:
                iam.remove_group_member(group, principal)
            if snapshot.moved_to is not None:
                iam.move_container(snapshot.moved_to, snapshot.parent)
                snapshot.moved_to = None
            for grant in snapshot.grants:
                # Under its own id: the invitation rows (rolled back) name it.
                if iam.store.get_pending_grant(grant.id) is None:
                    iam.store.add_pending_grant(grant)
            for detached in snapshot.detached:
                iam.attach_policy(detached.policy_id, detached.principal_id, detached.scope)
            policy = snapshot.policy
            if policy is not None:
                current = iam.get_policy(policy.id)
                if current.document != policy.document or current.parent_id != policy.parent_id:
                    iam.update_policy(
                        policy.id,
                        expected_revision=current.revision,
                        document=policy.document,
                        parent=policy.parent_id or "",
                    )
            iam.invalidate()

        await self._run(work)


def _before(scope: str | None, snapshot: AccessSnapshot) -> str | None:
    if scope is None or snapshot.moved_to is None:
        return scope
    return rebased(scope, snapshot.moved_to, snapshot.container)


def _policy(iam: Any, policy_id: str | None) -> Any:
    if not policy_id:
        return None
    try:
        return iam.get_policy(policy_id)
    except (IAMNotFoundError, ResourceNotFoundError):
        return None


def _chain(iam: Any, policy_id: str | None) -> list[Any]:
    """``policy_id`` and the policies above it, nearest first."""
    chain: list[Any] = []
    while policy_id and len(chain) < MAX_CHAIN:
        policy = _policy(iam, policy_id)
        if policy is None:
            break
        chain.append(policy)
        policy_id = policy.parent_id
    return chain


def _detached(iam: Any, container: str, organization: str | None) -> tuple[DetachedPolicy, ...]:
    """The attachments at ``container`` (or below it) of policies owned by
    ``organization`` outside the workspace."""
    if organization is None:
        return ()
    owners: dict[str, Any] = {}
    found: list[DetachedPolicy] = []
    for attachment in iam.list_attachments():
        scope = attachment.scope
        if not scope or is_membership_scope(scope) or not within(scope, container):
            continue
        if attachment.policy_id not in owners:
            owners[attachment.policy_id] = _policy(iam, attachment.policy_id)
        policy = owners[attachment.policy_id]
        if policy is None:
            continue
        owner = policy.owner_scope
        if within(owner, organization) and not within(owner, container):
            found.append(DetachedPolicy(policy.id, policy.name, attachment.principal_id, scope))
    return tuple(sorted(found, key=lambda d: (d.policy_id, d.principal_id, d.scope)))
