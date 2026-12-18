"""``WorkspaceMoveService``: the plan (dry run) and the move of a workspace from its
organization O1 to another, O2 (epic #1856, S2 #1858; ADR
``20261207_workspace_move_between_organizations``).

**Who may move.** The platform admin, or an owner or admin of both organizations; a
workspace in no organization, the platform admin only.

**The plan** (``plan``) changes nothing. It names the blockers (``port.BLOCKERS``), or
what the move would do:
- the statements of "<W> access" naming O1's resources, dropped;
- what "<W> access" offers that "<O2> access" does not, removed;
- the O1-owned policies attached at W, detached;
- the pending invitations to W, cancelled;
- what stays with O1 by design (its organization-scoped skills, the analytics history);
- the view-as sessions on W, ended;
- the people who reach W only through their owner or admin role in O1 (``losing``): the
  move takes W from them, unless it keeps them.

For a caller who may not move the workspace it names nothing but the blocker.

**The move** (``move``) recomputes the plan and refuses on any blocker. Then, in this
order:
1. IAM moves W's container under O2 (``move_container``: every name below it);
2. "<W> access" becomes a sub-policy of "<O2> access", with its new document, and the
   O1-owned attachments at W are detached;
2b. the people of ``losing`` the caller keeps (``keep``; None: all of them) become
   members of W in O2: its membership group, their level kept, no mail; never an
   owner or admin, of W or of O2;
3. the rows: ``workspaces.organization_id`` (through the ORM, so the identity events
   see it), ``container_defaults`` under W's new name, the view-as sessions on W ended,
   the invitations cancelled (and their pending grants at W dropped from IAM);
4. the commit.

A failure at any of these steps rolls the session back and restores IAM from the
snapshot taken before step 1 (the container back in O1, "<W> access" as it was, the
attachments and pending grants back under their ids): the move is refused
(``WorkspaceMoveRefused``), IAM and the database as before.

After the commit, and never undoing it: the caches are forgotten
(``MoveCachesPort``), the activity log records ``workspace.moved``, and the identity
graph follows the workspace row's identity event (``identity_events``, then its
scheduled sync).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from naas_abi.apps.nexus.apps.api.app.services.workspace_move.port import (
    FORBIDDEN,
    ORGANIZATION_NOT_READY,
    SAME_ORGANIZATION,
    UNKNOWN_ORGANIZATION,
    UNKNOWN_WORKSPACE,
    AccessChange,
    AccessSnapshot,
    CancelledInvitation,
    InvitationRow,
    LosingPerson,
    MoveAccessPort,
    MoveActivityPort,
    MoveCachesPort,
    MovedWorkspace,
    MovePlan,
    MoveRowsPort,
    WorkspaceMoveRefused,
)
from naas_abi_core import logger


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@dataclass(frozen=True)
class _Prepared:
    """A plan without blockers, and what the move needs of it."""

    plan: MovePlan
    container: str
    change: AccessChange
    invitations: tuple[tuple[InvitationRow, CancelledInvitation, tuple[str, ...]], ...]


class WorkspaceMoveService:
    def __init__(
        self,
        rows: MoveRowsPort,
        access: MoveAccessPort,
        caches: MoveCachesPort,
        activity: MoveActivityPort,
        *,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.rows = rows
        self.access = access
        self.caches = caches
        self.activity = activity
        self._clock = clock

    async def plan(self, workspace_id: str, to_organization: str, caller: str) -> MovePlan:
        """What moving ``workspace_id`` to ``to_organization`` would change, and what
        blocks it. Changes nothing."""
        found = await self._prepare(workspace_id, to_organization, caller)
        return found.plan if isinstance(found, _Prepared) else found

    async def _prepare(
        self, workspace_id: str, to_organization: str, caller: str
    ) -> MovePlan | _Prepared:
        row = await self.rows.workspace(workspace_id)
        if row is None:
            return MovePlan(workspace_id, to_organization, blockers=(UNKNOWN_WORKSPACE,))
        from_organization = row.organization_id
        refused = MovePlan(
            workspace_id,
            to_organization,
            from_organization=from_organization,
            workspace_name=row.name,
        )
        if not await self.access.may_move(caller, from_organization, to_organization):
            return MovePlan(workspace_id, to_organization, blockers=(FORBIDDEN,))
        if from_organization == to_organization:
            return _blocked(refused, SAME_ORGANIZATION)
        if not await self.rows.organization_exists(to_organization):
            return _blocked(refused, UNKNOWN_ORGANIZATION)
        container = await self.access.container_of(workspace_id)
        if container is None:
            return _blocked(refused, UNKNOWN_WORKSPACE)
        to_access = await self.access.organization_access(to_organization)
        if to_access is None:
            return _blocked(refused, ORGANIZATION_NOT_READY)
        change = await self.access.access_change(container, from_organization, to_access)
        invitations = []
        for invitation in await self.rows.pending_invitations(workspace_id):
            at_workspace = await self.access.grants_at(invitation.grant_ids, container)
            whole = not (invitation.organization_id and invitation.org_role)
            invitations.append(
                (
                    invitation,
                    CancelledInvitation(invitation.id, invitation.email, whole),
                    at_workspace,
                )
            )
        losing = await self.access.losing(container, from_organization, to_organization)
        known = await self.rows.people(tuple(user_id for user_id, _role in losing))
        people = sorted(
            (
                LosingPerson(user_id, *known.get(user_id, (None, None)), role)
                for user_id, role in losing
            ),
            key=lambda p: ((p.name or p.email or p.user_id).lower(), p.user_id),
        )
        plan = MovePlan(
            workspace_id,
            to_organization,
            from_organization=from_organization,
            workspace_name=row.name,
            dropped=change.dropped,
            trimmed=change.trimmed,
            detached=change.detached,
            invitations=tuple(cancelled for _row, cancelled, _grants in invitations),
            skills_kept=tuple(await self.rows.organization_skills(workspace_id)),
            analytics_history=await self.rows.has_analytics(workspace_id),
            active_views=await self.rows.active_views(workspace_id, self._clock()),
            losing=tuple(people),
        )
        return _Prepared(plan, container, change, tuple(invitations))

    async def move(
        self,
        workspace_id: str,
        to_organization: str,
        caller: str,
        *,
        keep: Iterable[str] | None = None,
    ) -> MovedWorkspace:
        """Move it, all or nothing: ``WorkspaceMoveRefused`` on a blocker (nothing
        done) or on a failed step (everything undone). ``keep``: of the plan's
        ``losing``, the user ids kept as members (None: every one; anyone else is
        ignored)."""
        found = await self._prepare(workspace_id, to_organization, caller)
        if not isinstance(found, _Prepared):
            raise WorkspaceMoveRefused(found.blockers[0], found)
        plan, before = found.plan, found.container
        asked = None if keep is None else set(keep)
        kept = tuple(p.user_id for p in plan.losing if asked is None or p.user_id in asked)
        snapshot = await self.access.snapshot(before, found.change)
        now = self._clock()
        try:
            after = await self.access.move_container(snapshot, to_organization)
            await self.access.apply(after, found.change, snapshot)
            if kept:
                await self.access.keep(before, after, kept, snapshot)
            await self.rows.set_organization(workspace_id, to_organization)
            await self.rows.move_defaults(before, after)
            await self.rows.end_views(workspace_id, now)
            for invitation, cancelled, at_workspace in found.invitations:
                dropped = invitation.grant_ids if cancelled.whole else at_workspace
                kept_grants = tuple(g for g in invitation.grant_ids if g not in dropped)
                await self.rows.cancel_invitation(
                    invitation, whole=cancelled.whole, kept_grants=kept_grants, at=now
                )
                await self.access.drop_grants(dropped, snapshot)
            await self.rows.commit()
        except Exception as exc:
            logger.exception(f"Moving workspace {workspace_id} to {to_organization} failed")
            await self._undo(workspace_id, snapshot)
            raise WorkspaceMoveRefused(f"move_failed: {exc}", plan) from exc
        moved = MovedWorkspace(
            workspace_id,
            plan.from_organization,
            to_organization,
            before,
            after,
            plan,
            now,
            kept,
        )
        self._forget(workspace_id, before, after)
        try:
            await self.activity.moved(moved, caller)
        except Exception:  # noqa: BLE001 - the move stands; its record is lost
            logger.exception(f"The move of workspace {workspace_id} is not in the activity log")
        return moved

    async def _undo(self, workspace_id: str, snapshot: AccessSnapshot) -> None:
        moved_to = snapshot.moved_to or snapshot.container
        try:
            await self.rows.rollback()
        except Exception:  # noqa: BLE001 - IAM is restored whatever the session did
            logger.exception(f"Rolling back the move of workspace {workspace_id} failed")
        try:
            await self.access.restore(snapshot)
        except Exception:  # noqa: BLE001 - said loudly: an operator repairs it
            logger.exception(
                f"Restoring IAM after the failed move of workspace {workspace_id} failed: "
                f"its container may be at {snapshot.moved_to}, not {snapshot.container}"
            )
        # Whatever was read of the new name meanwhile names nothing now.
        self._forget(workspace_id, moved_to, snapshot.moved_to or snapshot.container)

    def _forget(self, workspace_id: str, before: str, after: str) -> None:
        try:
            self.caches.forget(workspace_id, before, after)
        except Exception:  # noqa: BLE001 - caches expire on their own (30 s)
            logger.exception(f"Forgetting the caches of workspace {workspace_id} failed")


def _blocked(plan: MovePlan, blocker: str) -> MovePlan:
    return replace(plan, blockers=(blocker,))


__all__ = ["WorkspaceMoveService"]
