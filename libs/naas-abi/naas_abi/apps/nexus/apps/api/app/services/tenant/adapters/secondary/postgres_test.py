"""The platform's colors in ``platform_settings`` (migration 0082), on the Nexus tables
as ``abi dev`` runs them."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.models import PlatformSettingModel
from naas_abi.apps.nexus.apps.api.app.services.tenant.adapters.secondary.postgres import (
    COLORS_KEY,
    PostgresPlatformColorsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.tenant.port import PlatformColors


@pytest.mark.asyncio
async def test_nothing_stored_is_no_color(nexus_db) -> None:
    assert await PostgresPlatformColorsStore(nexus_db).get() == PlatformColors()


@pytest.mark.asyncio
async def test_colors_are_stored_and_replaced(nexus_db) -> None:
    store = PostgresPlatformColorsStore(nexus_db)
    await store.save(PlatformColors("#111111", "#222222"), user_id="root")
    assert await store.get() == PlatformColors("#111111", "#222222")

    await store.save(PlatformColors(primary_color="#333333"), user_id="other")
    assert await store.get() == PlatformColors(primary_color="#333333")
    async with nexus_db() as db:
        row = await db.get(PlatformSettingModel, COLORS_KEY)
        assert row is not None and row.updated_by == "other"


@pytest.mark.asyncio
async def test_reset_removes_the_row(nexus_db) -> None:
    store = PostgresPlatformColorsStore(nexus_db)
    await store.reset()  # nothing stored: nothing to do
    await store.save(PlatformColors("#111111", "#222222"), user_id="root")
    await store.reset()
    assert await store.get() == PlatformColors()
    async with nexus_db() as db:
        assert await db.get(PlatformSettingModel, COLORS_KEY) is None


@pytest.mark.asyncio
async def test_a_row_that_is_not_a_colors_document_is_no_color(nexus_db) -> None:
    async with nexus_db() as db:
        db.add(PlatformSettingModel(key=COLORS_KEY, value="not json"))
        await db.commit()
    assert await PostgresPlatformColorsStore(nexus_db).get() == PlatformColors()
