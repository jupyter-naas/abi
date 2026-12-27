from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.secondary.postgres import (
    AuthSecondaryAdapterPostgres,
)
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@pytest_asyncio.fixture
async def org_db():
    from naas_abi.apps.nexus.apps.api.app.models import OrganizationMemberModel, WorkspaceModel

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: WorkspaceModel.__table__.create(sync))
        await conn.run_sync(lambda sync: OrganizationMemberModel.__table__.create(sync))
    async with AsyncSession(engine) as session:
        now = datetime(2026, 1, 1)
        session.add_all(
            [
                WorkspaceModel(
                    id="ws-a",
                    name="A",
                    slug="a",
                    owner_id="owner",
                    organization_id="org-a",
                    created_at=now,
                    updated_at=now,
                ),
                WorkspaceModel(
                    id="ws-b",
                    name="B",
                    slug="b",
                    owner_id="owner",
                    organization_id="org-b",
                    created_at=now,
                    updated_at=now,
                ),
                WorkspaceModel(
                    id="ws-none",
                    name="N",
                    slug="n",
                    owner_id="owner",
                    organization_id=None,
                    created_at=now,
                    updated_at=now,
                ),
                OrganizationMemberModel(
                    id="m-a",
                    organization_id="org-a",
                    user_id="user-1",
                    role="member",
                    created_at=now,
                    organization_name="Acme",
                    job_title="CTO",
                    bio="Bikes.",
                ),
                OrganizationMemberModel(
                    id="m-b",
                    organization_id="org-b",
                    user_id="user-1",
                    role="member",
                    created_at=now,
                    organization_name="Beta Corp",
                ),
            ]
        )
        await session.commit()
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_workspace_member_profile_is_the_one_of_the_workspace_organization(org_db) -> None:
    adapter = AuthSecondaryAdapterPostgres(db=org_db)

    assert await adapter.get_workspace_member_profile("user-1", "ws-a") == {
        "organization": "Acme",
        "job_title": "CTO",
        "bio": "Bikes.",
    }
    assert await adapter.get_workspace_member_profile("user-1", "ws-b") == {
        "organization": "Beta Corp",
        "job_title": None,
        "bio": None,
    }


@pytest.mark.asyncio
async def test_workspace_member_profile_is_none_outside_an_organization(org_db) -> None:
    adapter = AuthSecondaryAdapterPostgres(db=org_db)

    assert await adapter.get_workspace_member_profile("user-1", "ws-none") is None
    assert await adapter.get_workspace_member_profile("user-2", "ws-a") is None
    assert await adapter.get_workspace_member_profile("user-1", "missing") is None


@pytest_asyncio.fixture
async def user_db() -> AsyncIterator[AsyncSession]:
    from naas_abi.apps.nexus.apps.api.app.models import UserModel

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: UserModel.metadata.create_all(sync, [UserModel.__table__]))
    async with AsyncSession(engine) as session:
        now = datetime(2026, 1, 1)
        session.add(
            UserModel(id="user-1", email="a@example.com", name="A", created_at=now, updated_at=now)
        )
        await session.commit()
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_the_language_is_none_until_chosen_then_kept_then_cleared(
    user_db: AsyncSession,
) -> None:
    adapter = AuthSecondaryAdapterPostgres(db=user_db)
    unchanged = {"name": None, "organization": None, "job_title": None, "bio": None}

    before = await adapter.get_user_by_id("user-1")
    assert before is not None and before.language is None
    chosen = await adapter.update_user_profile("user-1", **unchanged, language="fr")
    assert chosen is not None and chosen.language == "fr"
    # Another edit of the profile leaves it alone.
    kept = await adapter.update_user_profile(
        "user-1", name="B", organization=None, job_title=None, bio=None
    )
    assert kept is not None and kept.language == "fr"
    cleared = await adapter.update_user_profile("user-1", **unchanged, language="")
    assert cleared is not None and cleared.language is None
