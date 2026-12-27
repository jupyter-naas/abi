from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from uuid import uuid4

from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.core.languages import DEFAULT_LANGUAGE
from naas_abi.apps.nexus.apps.api.app.models import (
    OrganizationDomainModel,
    OrganizationMemberModel,
    OrganizationModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import SqlDefaultsStore
from naas_abi.apps.nexus.apps.api.app.services.iam.new_workspace_features import (
    parse as parse_new_workspace_features,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.port import (
    OrganizationCreateInput,
    OrganizationDomainCreateInput,
    OrganizationDomainRecord,
    OrganizationMemberAccountRecord,
    OrganizationMemberProfileRecord,
    OrganizationPermissionPort,
    OrganizationRecord,
    OrganizationUpdateInput,
    OrganizationWorkspaceRecord,
    UserRecord,
)
from naas_abi.apps.nexus.apps.api.app.services.people.port import status_of_row
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

AsyncSessionGetter = Callable[[], AsyncSession | None]


def _accents_of(stored: str | None) -> list[str | None] | None:
    """The deck accents as stored (JSON), None for none or anything unreadable."""
    if not stored:
        return None
    try:
        value = json.loads(stored)
    except ValueError:
        return None
    if not isinstance(value, list):
        return None
    return [v if isinstance(v, str) else None for v in value]


class OrganizationSecondaryAdapterPostgres(OrganizationPermissionPort):
    def __init__(self, db: AsyncSession | None = None, db_getter: AsyncSessionGetter | None = None):
        self._db = db
        self._db_getter = db_getter

    @property
    def db(self) -> AsyncSession:
        if self._db is not None:
            return self._db
        if self._db_getter is None:
            raise RuntimeError("OrganizationSecondaryAdapterPostgres has no database binding")
        db = self._db_getter()
        if db is None:
            raise RuntimeError("No database session bound in ServiceRegistry context")
        return db

    def container_defaults(self) -> SqlDefaultsStore:
        """Where the access policy and default groups of what this adapter creates
        are recorded: this adapter's session, so in the same transaction."""
        return SqlDefaultsStore(self.db)

    async def list_all_organizations(self) -> list[OrganizationRecord]:
        result = await self.db.execute(select(OrganizationModel).order_by(OrganizationModel.name))
        return [self._to_organization_record(row) for row in result.scalars().all()]

    async def get_users_by_ids(self, user_ids: list[str]) -> dict[str, UserRecord]:
        if not user_ids:
            return {}
        result = await self.db.execute(select(UserModel).where(UserModel.id.in_(user_ids)))
        return {
            user.id: UserRecord(
                id=user.id,
                email=user.email,
                name=user.name,
                bio=user.bio,
                status=status_of_row(user),
            )
            for user in result.scalars().all()
        }

    @staticmethod
    def _to_organization_record(row: OrganizationModel) -> OrganizationRecord:
        return OrganizationRecord(
            id=row.id,
            name=row.name,
            slug=row.slug,
            owner_id=row.owner_id,
            logo_url=row.logo_url,
            logo_rectangle_url=row.logo_rectangle_url,
            logo_emoji=row.logo_emoji,
            primary_color=row.primary_color,
            accent_color=row.accent_color,
            background_color=row.background_color,
            font_family=row.font_family,
            font_url=row.font_url,
            login_card_max_width=row.login_card_max_width,
            login_card_padding=row.login_card_padding,
            login_card_color=row.login_card_color,
            login_text_color=row.login_text_color,
            login_input_color=row.login_input_color,
            login_border_radius=row.login_border_radius,
            login_bg_image_url=row.login_bg_image_url,
            show_terms_footer=row.show_terms_footer,
            show_powered_by=row.show_powered_by,
            login_footer_text=row.login_footer_text,
            secondary_logo_url=row.secondary_logo_url,
            show_logo_separator=row.show_logo_separator,
            default_theme=row.default_theme,
            palette_ink=row.palette_ink,
            palette_background=row.palette_background,
            palette_accents=_accents_of(row.palette_accents),
            heading_font=row.heading_font,
            body_font=row.body_font,
            logo_light_url=row.logo_light_url,
            logo_dark_url=row.logo_dark_url,
            legal_name=row.legal_name,
            registration_number=row.registration_number,
            vat_number=row.vat_number,
            website=row.website,
            contact_email=row.contact_email,
            address_line1=row.address_line1,
            address_line2=row.address_line2,
            postal_code=row.postal_code,
            city=row.city,
            country=row.country,
            timezone=row.timezone or "UTC",
            default_language=row.default_language or DEFAULT_LANGUAGE,
            new_workspace_features=parse_new_workspace_features(row.new_workspace_features),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def get_organization_by_id(self, org_id: str) -> OrganizationRecord | None:
        result = await self.db.execute(
            select(OrganizationModel).where(OrganizationModel.id == org_id)
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None
        return self._to_organization_record(row)

    async def get_organization_by_slug(self, slug: str) -> OrganizationRecord | None:
        result = await self.db.execute(
            select(OrganizationModel).where(OrganizationModel.slug == slug)
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None
        return self._to_organization_record(row)

    async def organization_slug_exists(self, slug: str) -> bool:
        result = await self.db.execute(
            select(OrganizationModel.id).where(OrganizationModel.slug == slug)
        )
        return result.scalar_one_or_none() is not None

    async def create_organization(
        self, organization: OrganizationCreateInput
    ) -> OrganizationRecord:
        row = OrganizationModel(
            id=organization.id,
            name=organization.name,
            slug=organization.slug,
            owner_id=organization.owner_id,
            logo_url=organization.logo_url,
            logo_rectangle_url=organization.logo_rectangle_url,
            logo_emoji=organization.logo_emoji,
            primary_color=organization.primary_color,
            accent_color=organization.accent_color,
            background_color=organization.background_color,
            font_family=organization.font_family,
            font_url=organization.font_url,
            login_card_max_width=organization.login_card_max_width,
            login_card_padding=organization.login_card_padding,
            login_card_color=organization.login_card_color,
            login_text_color=organization.login_text_color,
            login_input_color=organization.login_input_color,
            login_border_radius=organization.login_border_radius,
            login_bg_image_url=organization.login_bg_image_url,
            show_terms_footer=organization.show_terms_footer,
            show_powered_by=organization.show_powered_by,
            login_footer_text=organization.login_footer_text,
            secondary_logo_url=organization.secondary_logo_url,
            show_logo_separator=organization.show_logo_separator,
            default_theme=organization.default_theme,
            legal_name=organization.legal_name,
            registration_number=organization.registration_number,
            vat_number=organization.vat_number,
            website=organization.website,
            contact_email=organization.contact_email,
            address_line1=organization.address_line1,
            address_line2=organization.address_line2,
            postal_code=organization.postal_code,
            city=organization.city,
            country=organization.country,
            timezone=organization.timezone or "UTC",
            default_language=organization.default_language or DEFAULT_LANGUAGE,
            created_at=organization.created_at,
            updated_at=organization.updated_at,
        )
        self.db.add(row)
        await self.db.flush()
        return self._to_organization_record(row)

    async def update_organization(
        self, org_id: str, updates: OrganizationUpdateInput
    ) -> OrganizationRecord | None:
        result = await self.db.execute(
            select(OrganizationModel).where(OrganizationModel.id == org_id)
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None

        update_data = updates.__dict__.copy()
        set_fields = update_data.pop("set_fields", None)
        for field in ("palette_accents", "new_workspace_features"):
            if update_data.get(field) is not None:
                update_data[field] = json.dumps(update_data[field])
        if set_fields:
            for field in set_fields:
                setattr(row, field, update_data[field])
        else:
            for field, value in update_data.items():
                if value is not None:
                    setattr(row, field, value)
        await self.db.flush()
        return self._to_organization_record(row)

    async def list_workspaces_for_org(self, org_id: str) -> list[OrganizationWorkspaceRecord]:
        result = await self.db.execute(
            select(WorkspaceModel)
            .where(WorkspaceModel.organization_id == org_id)
            .order_by(WorkspaceModel.name)
        )
        return [self._to_workspace_record(row) for row in result.scalars().all()]

    def _to_workspace_record(self, row: WorkspaceModel) -> OrganizationWorkspaceRecord:
        return OrganizationWorkspaceRecord(
            id=row.id,
            name=row.name,
            slug=row.slug,
            owner_id=row.owner_id,
            organization_id=row.organization_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
            logo_url=row.logo_url,
            logo_emoji=row.logo_emoji,
            workspace_group=row.workspace_group,
        )

    async def get_user_by_email(self, email: str) -> UserRecord | None:
        normalized = email.lower().strip()
        result = await self.db.execute(select(UserModel).where(UserModel.email == normalized))
        user = result.scalar_one_or_none()
        if user is None:
            return None
        return UserRecord(
            id=user.id,
            email=user.email,
            name=user.name,
            bio=user.bio,
            status=status_of_row(user),
        )

    async def get_member_account(self, user_id: str) -> OrganizationMemberAccountRecord | None:
        user = (
            await self.db.execute(select(UserModel).where(UserModel.id == user_id))
        ).scalar_one_or_none()
        if user is None:
            return None
        return OrganizationMemberAccountRecord(
            user_id=user_id,
            email=user.email,
            name=user.name,
            avatar=user.avatar,
            organization=user.organization,
            job_title=user.job_title,
            bio=user.bio,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )

    @staticmethod
    def _to_profile(row: OrganizationMemberModel) -> OrganizationMemberProfileRecord:
        return OrganizationMemberProfileRecord(
            name=row.name,
            avatar=row.avatar,
            organization=row.organization_name,
            job_title=row.job_title,
            bio=row.bio,
            service_line=row.service_line,
            country=row.country,
            interest=row.interest,
        )

    async def _find_profile_row(self, org_id: str, user_id: str) -> OrganizationMemberModel | None:
        result = await self.db.execute(
            select(OrganizationMemberModel).where(
                (OrganizationMemberModel.organization_id == org_id)
                & (OrganizationMemberModel.user_id == user_id)
            )
        )
        return result.scalar_one_or_none()

    async def _profile_row(
        self, org_id: str, user_id: str, role: str | None
    ) -> OrganizationMemberModel:
        """The row a member's profile is kept in, made on the first edit. Who holds
        which role is IAM's: the row keeps the one its person held when it was made
        (``role``; None, someone with workspace access only: the column's default),
        so its ``AddUserToOrganization`` names it (#1956). Never changed after."""
        row = await self._find_profile_row(org_id, user_id)
        if row is None:
            row = OrganizationMemberModel(
                id=str(uuid4()),
                organization_id=org_id,
                user_id=user_id,
                role=role or "member",
                created_at=datetime.now(UTC).replace(tzinfo=None),
            )
            self.db.add(row)
        return row

    async def get_organization_member_profile(
        self, org_id: str, user_id: str
    ) -> OrganizationMemberProfileRecord | None:
        row = await self._find_profile_row(org_id, user_id)
        return self._to_profile(row) if row is not None else None

    async def list_organization_member_profiles(
        self, org_id: str
    ) -> dict[str, OrganizationMemberProfileRecord]:
        result = await self.db.execute(
            select(OrganizationMemberModel).where(OrganizationMemberModel.organization_id == org_id)
        )
        return {row.user_id: self._to_profile(row) for row in result.scalars().all()}

    async def update_organization_member_profile(
        self,
        org_id: str,
        user_id: str,
        *,
        name: str | None,
        organization: str | None,
        job_title: str | None,
        bio: str | None,
        service_line: str | None = None,
        country: str | None = None,
        interest: str | None = None,
        role: str | None = None,
    ) -> OrganizationMemberProfileRecord:
        row = await self._profile_row(org_id, user_id, role)
        for field, value in (
            ("name", name),
            ("organization_name", organization),
            ("job_title", job_title),
            ("bio", bio),
            ("service_line", service_line),
            ("country", country),
            ("interest", interest),
        ):
            if value is not None:
                setattr(row, field, value)
        await self.db.flush()
        return self._to_profile(row)

    async def set_organization_member_avatar(
        self, org_id: str, user_id: str, avatar: str | None, *, role: str | None = None
    ) -> str | None:
        row = await self._profile_row(org_id, user_id, role)
        previous = row.avatar
        row.avatar = avatar
        await self.db.flush()
        return previous

    async def list_organization_domains(self, org_id: str) -> list[OrganizationDomainRecord]:
        result = await self.db.execute(
            select(OrganizationDomainModel)
            .where(OrganizationDomainModel.organization_id == org_id)
            .order_by(OrganizationDomainModel.created_at)
        )
        return [
            OrganizationDomainRecord(
                id=row.id,
                organization_id=row.organization_id,
                domain=row.domain,
                is_verified=row.is_verified,
                verification_token=row.verification_token,
                created_at=row.created_at,
                verified_at=row.verified_at,
            )
            for row in result.scalars().all()
        ]

    async def domain_exists(self, domain: str) -> bool:
        result = await self.db.execute(
            select(OrganizationDomainModel.id).where(OrganizationDomainModel.domain == domain)
        )
        return result.scalar_one_or_none() is not None

    @staticmethod
    def _domain_record(row: OrganizationDomainModel) -> OrganizationDomainRecord:
        return OrganizationDomainRecord(
            id=row.id,
            organization_id=row.organization_id,
            domain=row.domain,
            is_verified=row.is_verified,
            verification_token=row.verification_token,
            created_at=row.created_at,
            verified_at=row.verified_at,
            provider=row.provider,
        )

    async def get_domain_by_name(self, domain: str) -> OrganizationDomainRecord | None:
        """Without case, as sign-ins route: of rows that differ only in case, a
        verified one first."""
        result = await self.db.execute(
            select(OrganizationDomainModel)
            .where(func.lower(OrganizationDomainModel.domain) == domain.lower())
            .order_by(OrganizationDomainModel.is_verified.desc(), OrganizationDomainModel.id)
            .limit(1)
        )
        row = result.scalar_one_or_none()
        return self._domain_record(row) if row is not None else None

    async def claim_unverified_domain(
        self, domain_id: str, org_id: str, verification_token: str, created_at: datetime
    ) -> OrganizationDomainRecord | None:
        result = await self.db.execute(
            select(OrganizationDomainModel)
            .where(
                (OrganizationDomainModel.id == domain_id)
                & (OrganizationDomainModel.is_verified.is_(False))
            )
            .with_for_update()
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None
        row.organization_id = org_id
        row.verification_token = verification_token
        row.provider = None
        row.created_at = created_at
        await self.db.flush()
        return self._domain_record(row)

    async def create_organization_domain(
        self, domain: OrganizationDomainCreateInput
    ) -> OrganizationDomainRecord:
        row = OrganizationDomainModel(
            id=domain.id,
            organization_id=domain.organization_id,
            domain=domain.domain,
            is_verified=False,
            verification_token=domain.verification_token,
            created_at=domain.created_at,
        )
        self.db.add(row)
        await self.db.flush()
        return OrganizationDomainRecord(
            id=row.id,
            organization_id=row.organization_id,
            domain=row.domain,
            is_verified=row.is_verified,
            verification_token=row.verification_token,
            created_at=row.created_at,
            verified_at=row.verified_at,
            provider=row.provider,
        )

    async def get_organization_domain(
        self, org_id: str, domain_id: str
    ) -> OrganizationDomainRecord | None:
        result = await self.db.execute(
            select(OrganizationDomainModel).where(
                (OrganizationDomainModel.id == domain_id)
                & (OrganizationDomainModel.organization_id == org_id)
            )
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None
        return OrganizationDomainRecord(
            id=row.id,
            organization_id=row.organization_id,
            domain=row.domain,
            is_verified=row.is_verified,
            verification_token=row.verification_token,
            created_at=row.created_at,
            verified_at=row.verified_at,
            provider=row.provider,
        )

    async def verify_organization_domain(
        self, org_id: str, domain_id: str, verified_at: datetime
    ) -> OrganizationDomainRecord | None:
        result = await self.db.execute(
            select(OrganizationDomainModel).where(
                (OrganizationDomainModel.id == domain_id)
                & (OrganizationDomainModel.organization_id == org_id)
            )
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None
        row.is_verified = True
        row.verification_token = None
        row.verified_at = verified_at
        await self.db.flush()
        return OrganizationDomainRecord(
            id=row.id,
            organization_id=row.organization_id,
            domain=row.domain,
            is_verified=row.is_verified,
            verification_token=row.verification_token,
            created_at=row.created_at,
            verified_at=row.verified_at,
            provider=row.provider,
        )

    async def set_organization_domain_provider(
        self, org_id: str, domain_id: str, provider: str | None
    ) -> OrganizationDomainRecord | None:
        result = await self.db.execute(
            select(OrganizationDomainModel).where(
                (OrganizationDomainModel.id == domain_id)
                & (OrganizationDomainModel.organization_id == org_id)
            )
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None
        row.provider = provider
        await self.db.flush()
        return OrganizationDomainRecord(
            id=row.id,
            organization_id=row.organization_id,
            domain=row.domain,
            is_verified=row.is_verified,
            verification_token=row.verification_token,
            created_at=row.created_at,
            verified_at=row.verified_at,
            provider=row.provider,
        )

    async def lock_organization(self, org_id: str) -> bool:
        # PostgreSQL: FOR UPDATE conflicts with the FOR KEY SHARE a workspace
        # insert's foreign key check takes, so the insert waits for this
        # transaction, then fails its key once the organization is gone (a plain
        # UPDATE takes FOR NO KEY UPDATE, which does not stop it).
        found = (
            await self.db.execute(
                select(OrganizationModel.id).where(OrganizationModel.id == org_id).with_for_update()
            )
        ).first()
        if found is None:
            return False
        connection = await self.db.connection()
        if connection.dialect.name == "sqlite":
            # SQLite has no row locks (FOR UPDATE is not emitted): a write takes the
            # database for this transaction, so another writer waits for it. A lock,
            # not a change: run on the connection, never as an ORM statement, so the
            # identity events neither log it nor warn of a bypass (#1956).
            await connection.execute(
                update(OrganizationModel)
                .where(OrganizationModel.id == org_id)
                .values(updated_at=OrganizationModel.updated_at)
            )
        return True

    async def delete_organization(self, org_id: str) -> bool:
        row = (
            await self.db.execute(select(OrganizationModel).where(OrganizationModel.id == org_id))
        ).scalar_one_or_none()
        if row is None:
            return False
        await self.db.delete(row)
        await self.db.flush()
        return True

    async def delete_organization_domain(self, org_id: str, domain_id: str) -> bool:
        result = await self.db.execute(
            select(OrganizationDomainModel).where(
                (OrganizationDomainModel.id == domain_id)
                & (OrganizationDomainModel.organization_id == org_id)
            )
        )
        row = result.scalar_one_or_none()
        if row is None:
            return False
        await self.db.delete(row)
        await self.db.flush()
        return True
