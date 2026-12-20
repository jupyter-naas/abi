"""The ``workspace_home_widgets`` table: a layout written, replaced, read back."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.adapters.secondary.sql import (
    SqlHomeWidgetsStore,
)


async def test_a_layout_is_replaced_and_read_back(nexus_db) -> None:
    async with nexus_db() as db:
        db.add(WorkspaceModel(id="ws-1", name="One", slug="one", owner_id="alice"))
        await db.commit()
    store = SqlHomeWidgetsStore(lambda: nexus_db.kw["bind"])
    assert await store.get("ws-1") is None
    await store.put("ws-1", [{"id": "a", "type": "clock"}], by="alice")
    await store.put("ws-1", [{"id": "b", "type": "note", "config": {"text": "Hi"}}], by="bob")
    assert await store.get("ws-1") == [{"id": "b", "type": "note", "config": {"text": "Hi"}}]
