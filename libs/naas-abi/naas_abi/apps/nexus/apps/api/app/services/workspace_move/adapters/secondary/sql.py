"""``MoveRowsPort`` on Nexus's database (PostgreSQL or SQLite), in the session of the
request: the service commits it or rolls it back."""

from __future__ import annotations

import json
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.models import (
    AnalyticsEventModel,
    AnalyticsHourlyModel,
    ContainerDefaultModel,
    InvitationModel,
    OrganizationModel,
    SkillModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.view_as.adapters.secondary.sql import VIEWS
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.port import (
    InvitationRow,
    KeptSkill,
    MoveRowsPort,
    WorkspaceRow,
)
from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

PENDING = "pending"
REVOKED = "revoked"


def _grants(raw: str | None) -> tuple[str, ...]:
    try:
        return tuple(str(g) for g in json.loads(raw or "[]"))
    except ValueError:
        return ()


class WorkspaceMoveRowsSql(MoveRowsPort):
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def workspace(self, workspace_id: str) -> WorkspaceRow | None:
        row = (
            await self.db.execute(
                select(
                    WorkspaceModel.id, WorkspaceModel.name, WorkspaceModel.organization_id
                ).where(WorkspaceModel.id == workspace_id)
            )
        ).first()
        if row is None:
            return None
        return WorkspaceRow(str(row.id), str(row.name), row.organization_id or None)

    async def organization_exists(self, organization_id: str) -> bool:
        found = await self.db.scalar(
            select(exists().where(OrganizationModel.id == organization_id))
        )
        return bool(found)

    async def pending_invitations(self, workspace_id: str) -> list[InvitationRow]:
        rows = await self.db.execute(
            select(
                InvitationModel.id,
                InvitationModel.email,
                InvitationModel.organization_id,
                InvitationModel.org_role,
                InvitationModel.grant_ids,
            )
            .where(
                InvitationModel.workspace_id == workspace_id,
                InvitationModel.status == PENDING,
            )
            .order_by(InvitationModel.created_at, InvitationModel.id)
        )
        return [
            InvitationRow(
                str(row.id),
                str(row.email),
                row.organization_id or None,
                row.org_role or None,
                _grants(row.grant_ids),
            )
            for row in rows.all()
        ]

    async def organization_skills(self, workspace_id: str) -> list[KeptSkill]:
        rows = await self.db.execute(
            select(SkillModel.id, SkillModel.name)
            .where(SkillModel.workspace_id == workspace_id, SkillModel.scope == "organization")
            .order_by(SkillModel.name, SkillModel.id)
        )
        return [KeptSkill(str(row.id), str(row.name)) for row in rows.all()]

    async def has_analytics(self, workspace_id: str) -> bool:
        for model in (AnalyticsHourlyModel, AnalyticsEventModel):
            if await self.db.scalar(select(exists().where(model.workspace_id == workspace_id))):
                return True
        return False

    async def active_views(self, workspace_id: str, now: datetime) -> int:
        found = await self.db.scalar(
            select(func.count())
            .select_from(VIEWS)
            .where(
                VIEWS.c.workspace_id == workspace_id,
                VIEWS.c.ended_at.is_(None),
                VIEWS.c.ends_at > now,
            )
        )
        return int(found or 0)

    async def set_organization(self, workspace_id: str, organization_id: str) -> None:
        # Through the ORM, not a bulk update: ``identity_events`` reads the change.
        workspace = await self.db.get(WorkspaceModel, workspace_id)
        if workspace is None:
            raise LookupError(f"No workspace {workspace_id}")
        workspace.organization_id = organization_id  # type: ignore[assignment]
        await self.db.flush()

    async def move_defaults(self, before: str, after: str) -> None:
        await self.db.execute(
            update(ContainerDefaultModel)
            .where(ContainerDefaultModel.container == before)
            .values(container=after)
        )
        await self.db.flush()

    async def end_views(self, workspace_id: str, at: datetime) -> int:
        ended = await self.db.execute(
            update(VIEWS)
            .where(VIEWS.c.workspace_id == workspace_id, VIEWS.c.ended_at.is_(None))
            .values(ended_at=at)
        )
        return int(getattr(ended, "rowcount", 0) or 0)

    async def people(self, user_ids: tuple[str, ...]) -> dict[str, tuple[str | None, str | None]]:
        if not user_ids:
            return {}
        rows = await self.db.execute(
            select(UserModel.id, UserModel.name, UserModel.email).where(UserModel.id.in_(user_ids))
        )
        return {str(r.id): (r.name or None, r.email or None) for r in rows}

    async def cancel_invitation(
        self, invitation: InvitationRow, *, whole: bool, kept_grants: tuple[str, ...], at: datetime
    ) -> None:
        values: dict[str, object] = {"updated_at": at, "grant_ids": json.dumps(list(kept_grants))}
        if whole:
            values["status"] = REVOKED
        else:
            # The organization part stays pending; the policies it carried were at the
            # workspace (``invites.service.policy_scope``).
            values.update(workspace_id=None, workspace_role=None, policy_ids=None)
        await self.db.execute(
            update(InvitationModel)
            .where(InvitationModel.id == invitation.id, InvitationModel.status == PENDING)
            .values(**values)
        )
        await self.db.flush()

    async def commit(self) -> None:
        await self.db.commit()

    async def rollback(self) -> None:
        await self.db.rollback()
