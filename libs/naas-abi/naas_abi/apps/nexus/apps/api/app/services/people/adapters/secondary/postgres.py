"""``PeopleStorePort`` on Nexus's database (PostgreSQL or SQLite)."""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.models import (
    MembershipInvitationModel,
    OrganizationDomainModel,
    OrganizationModel,
    ProvisionedIdentityModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.secondary.postgres import (
    OrganizationSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.domain_proof import domain_spellings
from naas_abi.apps.nexus.apps.api.app.services.people.port import (
    EmailTakenError,
    Grant,
    InvitationStatus,
    NewUser,
    PendingInvitation,
    PeopleStorePort,
    PlatformUser,
    UserStatus,
    WorkspaceAccess,
)
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


def _user(row: UserModel) -> PlatformUser:
    status = str(row.status or "")
    return PlatformUser(
        id=str(row.id),
        email=str(row.email),
        name=str(row.name) if row.name is not None else None,
        # A value no release writes reads as the default (``active``).
        status=UserStatus(status) if status in UserStatus._value2member_map_ else UserStatus.ACTIVE,
        provider=str(row.idp_provider) if row.idp_provider is not None else None,
    )


def grant_to_json(grant: Grant) -> str:
    return json.dumps(
        {
            "organization_id": grant.organization_id,
            "level": grant.level,
            "org_admin": grant.org_admin,
            "workspaces": [{"id": w.id, "admin": w.admin} for w in grant.workspaces],
            "capabilities": list(grant.capabilities),
        },
        sort_keys=True,
    )


def grant_from_json(raw: str) -> Grant:
    data = json.loads(raw or "{}")
    level = data.get("level")
    return Grant(
        organization_id=data.get("organization_id"),
        level=level if level in ("viewer", "member") else None,
        org_admin=bool(data.get("org_admin")),
        workspaces=tuple(
            WorkspaceAccess(str(w["id"]), bool(w.get("admin"))) for w in data.get("workspaces", [])
        ),
        capabilities=tuple(str(c) for c in data.get("capabilities", [])),
    )


def _invitation(row: MembershipInvitationModel) -> PendingInvitation:
    status = str(row.status or "")
    try:
        profile = json.loads(row.profile) if row.profile else {}
    except ValueError:
        profile = {}
    return PendingInvitation(
        id=str(row.id),
        user_id=str(row.user_id),
        top=str(row.top),
        grant=grant_from_json(str(row.grant_json)),
        invited_by=str(row.invited_by) if row.invited_by else None,
        status=(
            InvitationStatus(status)
            if status in InvitationStatus._value2member_map_
            else InvitationStatus.DECLINED
        ),
        created_at=row.created_at,
        profile={str(k): str(v) for k, v in profile.items() if v is not None},
    )


class PeopleSecondaryAdapterPostgres(PeopleStorePort):
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get(self, user_id: str) -> PlatformUser | None:
        row = (
            await self.db.execute(
                select(UserModel).where(UserModel.id == user_id, UserModel.deleted_at.is_(None))
            )
        ).scalar_one_or_none()
        return _user(row) if row is not None else None

    async def by_email(self, email: str) -> PlatformUser | None:
        row = (
            await self.db.execute(
                select(UserModel).where(
                    func.lower(UserModel.email) == email.strip().lower(),
                    UserModel.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        return _user(row) if row is not None else None

    async def search(self, q: str, among: Collection[str], limit: int) -> list[PlatformUser]:
        ids = list(dict.fromkeys(among))
        if not ids:
            return []
        needle = q.lower()
        rows = await self.db.execute(
            select(UserModel)
            .where(
                UserModel.id.in_(ids),
                UserModel.deleted_at.is_(None),
                or_(
                    func.lower(UserModel.name).contains(needle, autoescape=True),
                    func.lower(UserModel.email).contains(needle, autoescape=True),
                ),
            )
            .order_by(func.lower(UserModel.name), func.lower(UserModel.email))
            .limit(limit)
        )
        return [_user(row) for row in rows.scalars()]

    async def add(self, user: NewUser, *, now: datetime) -> PlatformUser:
        taken = (
            await self.db.execute(
                select(UserModel.id).where(func.lower(UserModel.email) == user.email.lower())
            )
        ).first()
        if taken is not None:
            raise EmailTakenError(user.email)
        model = UserModel(
            id=user.id,
            email=user.email.lower(),
            name=user.name,
            principal_id=user.principal_id,
            idp_provider=user.provider,
            idp_issuer=user.issuer,
            idp_subject=user.subject,
            status=UserStatus.INVITED.value,
            created_at=now,
            updated_at=now,
        )
        self.db.add(model)
        try:
            await self.db.flush()
        except IntegrityError as exc:
            # Another row took the email (or this identity) meanwhile.
            await self.db.rollback()
            raise EmailTakenError(user.email) from exc
        return _user(model)

    async def _invited(self, user_id: str) -> UserModel | None:
        """The row, held for writing until the transaction ends, when it is still
        ``invited``. Written through the ORM, so the identity events log the change
        (#1956); the lock keeps "once" true when two calls race (PostgreSQL)."""
        row = (
            await self.db.execute(
                select(UserModel)
                .where(UserModel.id == user_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if row is None or row.status != UserStatus.INVITED.value:
            return None
        return row

    async def remove(self, user_id: str) -> None:
        row = await self._invited(user_id)
        if row is not None:
            await self.db.delete(row)
            await self.db.flush()

    async def activate(self, user_id: str, *, now: datetime) -> bool:
        row = await self._invited(user_id)
        if row is None:
            return False
        row.status = UserStatus.ACTIVE.value  # type: ignore[assignment]
        row.activated_at = now  # type: ignore[assignment]
        row.updated_at = now  # type: ignore[assignment]
        await self.db.flush()
        return True

    async def write_profile(
        self,
        organization_id: str,
        user_id: str,
        profile: Mapping[str, str],
        *,
        role: str | None = None,
    ) -> None:
        await OrganizationSecondaryAdapterPostgres(self.db).update_organization_member_profile(
            organization_id,
            user_id,
            name=None,
            role=role,
            organization=profile.get("organization"),
            job_title=profile.get("job_title"),
            bio=profile.get("bio"),
            service_line=profile.get("service_line"),
            country=profile.get("country"),
            interest=profile.get("interest"),
        )

    async def record_provisioned(
        self, provider: str, subject: str, email: str, *, now: datetime
    ) -> None:
        if await self.db.get(ProvisionedIdentityModel, (provider, subject)) is None:
            self.db.add(
                ProvisionedIdentityModel(
                    provider=provider, subject=subject, email=email.lower(), created_at=now
                )
            )
            await self.db.flush()

    async def forget_provisioned(self, provider: str, subject: str) -> None:
        await self.db.execute(
            delete(ProvisionedIdentityModel).where(
                ProvisionedIdentityModel.provider == provider,
                ProvisionedIdentityModel.subject == subject,
            )
        )
        await self.db.commit()

    async def provider_for_domain(self, domain: str) -> str | None:
        """The provider a verified domain routes to, whichever organization verified
        it: the same answer as the sign-in's routing (``services/oidc``), so a person
        is invited where they sign in and where their address is trusted (#904 A1)."""
        return (
            await self.db.execute(
                select(OrganizationDomainModel.provider)
                .where(
                    func.lower(OrganizationDomainModel.domain).in_(domain_spellings(domain)),
                    OrganizationDomainModel.is_verified.is_(True),
                    OrganizationDomainModel.provider.is_not(None),
                )
                .order_by(OrganizationDomainModel.verified_at, OrganizationDomainModel.id)
                .limit(1)
            )
        ).scalar_one_or_none()

    async def names(
        self, organization_id: str | None, workspace_id: str | None
    ) -> tuple[str | None, str | None]:
        org_name = (
            (
                await self.db.execute(
                    select(OrganizationModel.name).where(OrganizationModel.id == organization_id)
                )
            ).scalar_one_or_none()
            if organization_id
            else None
        )
        ws_name = (
            (
                await self.db.execute(
                    select(WorkspaceModel.name).where(WorkspaceModel.id == workspace_id)
                )
            ).scalar_one_or_none()
            if workspace_id
            else None
        )
        return org_name, ws_name

    async def offer(self, invitation: PendingInvitation, *, now: datetime) -> PendingInvitation:
        await self.db.execute(
            update(MembershipInvitationModel)
            .where(
                MembershipInvitationModel.user_id == invitation.user_id,
                MembershipInvitationModel.top == invitation.top,
                MembershipInvitationModel.status == InvitationStatus.PENDING.value,
            )
            .values(status=InvitationStatus.REPLACED.value, decided_at=now, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        grant = invitation.grant
        model = MembershipInvitationModel(
            id=invitation.id,
            user_id=invitation.user_id,
            top=invitation.top,
            organization_id=grant.organization_id,
            # A workspace only when the invitation is to a workspace in no organization:
            # the row goes with it (ON DELETE CASCADE), never with one workspace of an
            # organization's invitation.
            workspace_id=(
                grant.workspaces[0].id
                if grant.organization_id is None and grant.workspaces
                else None
            ),
            grant_json=grant_to_json(grant),
            profile=json.dumps(dict(invitation.profile)) if invitation.profile else None,
            invited_by=invitation.invited_by,
            status=InvitationStatus.PENDING.value,
            created_at=now,
            updated_at=now,
        )
        self.db.add(model)
        await self.db.flush()
        return _invitation(model)

    async def invitation(self, invitation_id: str) -> PendingInvitation | None:
        row = await self.db.get(MembershipInvitationModel, invitation_id)
        return _invitation(row) if row is not None else None

    async def invitations_of(self, user_id: str) -> list[PendingInvitation]:
        rows = await self.db.execute(
            select(MembershipInvitationModel)
            .where(
                MembershipInvitationModel.user_id == user_id,
                MembershipInvitationModel.status == InvitationStatus.PENDING.value,
            )
            .order_by(MembershipInvitationModel.created_at.desc(), MembershipInvitationModel.id)
        )
        return [_invitation(row) for row in rows.scalars()]

    async def decide(
        self,
        invitation_id: str,
        status: InvitationStatus,
        *,
        now: datetime,
        expected: InvitationStatus = InvitationStatus.PENDING,
    ) -> bool:
        result = await self.db.execute(
            update(MembershipInvitationModel)
            .where(
                MembershipInvitationModel.id == invitation_id,
                MembershipInvitationModel.status == expected.value,
            )
            .values(status=status.value, decided_at=now, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def commit(self) -> None:
        await self.db.commit()

    async def rollback(self) -> None:
        await self.db.rollback()
