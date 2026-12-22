"""The deck theme columns of organizations (migration 0088, #2203)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from naas_abi.apps.nexus.apps.api.app.core.database import (
    run_migration_statements,
    split_statements,
)
from naas_abi.apps.nexus.apps.api.app.models import OrganizationModel, UserModel
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.secondary.postgres import (  # noqa: E501
    OrganizationSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.port import (
    OrganizationUpdateInput,
)
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

MIGRATION = Path(__file__).parents[5] / "migrations" / "0088_organization_deck_theme.sql"
COLUMNS = {
    "palette_ink",
    "palette_background",
    "palette_accents",
    "heading_font",
    "body_font",
    "logo_light_url",
    "logo_dark_url",
}
NOW = datetime(2026, 1, 1)


@pytest.mark.asyncio
async def test_the_migration_adds_the_columns_of_the_model_and_runs_again(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}")
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE organizations (id TEXT PRIMARY KEY)"))
    for _ in range(2):  # at every start
        await run_migration_statements(split_statements(MIGRATION.read_text()), "sqlite", engine)
    async with engine.connect() as conn:
        columns = await conn.run_sync(
            lambda sync: {c["name"] for c in inspect(sync).get_columns("organizations")}
        )
    await engine.dispose()
    assert COLUMNS <= columns
    assert COLUMNS <= {c.name for c in OrganizationModel.__table__.columns}


@pytest.mark.asyncio
async def test_the_deck_fields_are_stored_and_read_back() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        for model in (UserModel, OrganizationModel):
            await conn.run_sync(lambda sync, m=model: m.__table__.create(sync))
    async with AsyncSession(engine) as db:
        db.add(
            UserModel(id="alice", email="a@example.com", name="A", created_at=NOW, updated_at=NOW)
        )
        db.add(
            OrganizationModel(
                id="org-a",
                name="Acme",
                slug="acme",
                owner_id="alice",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        await db.commit()
        adapter = OrganizationSecondaryAdapterPostgres(db=db)
        before = await adapter.get_organization_by_id("org-a")
        assert before is not None and before.palette_accents is None
        fields = {
            "palette_ink": "#222222",
            "palette_accents": ["#171c8f", None, None, None, None, "#ff375f"],
            "heading_font": "Georgia",
            "logo_light_url": "/api/organizations/org-a/logo/light?v=1",
        }
        await adapter.update_organization(
            "org-a", OrganizationUpdateInput(**fields, set_fields=set(fields))
        )
        await db.commit()
        after = await adapter.get_organization_by_id("org-a")
        assert after is not None
        assert after.palette_accents == fields["palette_accents"]
        assert (after.palette_ink, after.heading_font, after.body_font) == (
            "#222222",
            "Georgia",
            None,
        )
        stored = (await db.execute(text("SELECT palette_accents FROM organizations"))).scalar()
        assert stored == '["#171c8f", null, null, null, null, "#ff375f"]'
        # Cleared: derived again.
        await adapter.update_organization(
            "org-a", OrganizationUpdateInput(palette_accents=None, set_fields={"palette_accents"})
        )
        assert (await adapter.get_organization_by_id("org-a")).palette_accents is None
    await engine.dispose()
