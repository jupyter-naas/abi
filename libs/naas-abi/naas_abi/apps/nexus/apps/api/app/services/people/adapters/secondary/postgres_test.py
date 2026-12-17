"""``PeopleSecondaryAdapterPostgres`` on SQLite: the provider a verified domain routes
to is found whatever spelling of the domain an address uses (#906 review, A1)."""

from __future__ import annotations

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.core.database import Base
from naas_abi.apps.nexus.apps.api.app.models import (
    OrganizationDomainModel,
    OrganizationModel,
    UserModel,
)
from naas_abi.apps.nexus.apps.api.app.services.people.adapters.secondary.postgres import (
    PeopleSecondaryAdapterPostgres,
)
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@pytest_asyncio.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'people.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        session.add(UserModel(id="owner", email="owner@example.com", name="O"))
        session.add(OrganizationModel(id="org-a", name="A", slug="a", owner_id="owner"))
        for index, (domain, verified) in enumerate(
            [("exämple.com", True), ("xn--bcher-kva.com", True), ("other.com", False)]
        ):
            session.add(
                OrganizationDomainModel(
                    id=f"d-{index}",
                    organization_id="org-a",
                    domain=domain,
                    is_verified=verified,
                    provider="corp",
                )
            )
        await session.commit()
        yield session
    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "domain",
    ["exämple.com", "xn--exmple-cua.com", "EXÄMPLE.COM", "bücher.com", "xn--bcher-kva.com"],
)
async def test_a_verified_domain_routes_in_either_spelling(db, domain) -> None:
    assert await PeopleSecondaryAdapterPostgres(db).provider_for_domain(domain) == "corp"


@pytest.mark.asyncio
async def test_an_unverified_or_unknown_domain_routes_nowhere(db) -> None:
    adapter = PeopleSecondaryAdapterPostgres(db)
    assert await adapter.provider_for_domain("other.com") is None
    assert await adapter.provider_for_domain("example.com") is None
