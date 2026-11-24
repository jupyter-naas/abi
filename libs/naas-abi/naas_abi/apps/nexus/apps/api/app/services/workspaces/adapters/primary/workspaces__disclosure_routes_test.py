"""What the workspaces routes tell a caller who may see less (#904, Bn2, Bn5).

The real router on a real IAM and database (the world of
``workspaces__cross_organization_routes_test``): Mallory administers ws-a, where Bob
and Carol work; Dan works in ws-b only.
"""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary.workspaces__cross_organization_routes_test import (  # noqa: E501, F401
    api,
    world,
)


@pytest.mark.asyncio
async def test_a_slug_tells_a_stranger_nothing_of_its_workspace(api) -> None:  # noqa: F811
    """403 for a workspace that exists and 404 for one that does not told anyone which
    slugs are taken (#904, Bn5)."""
    async with api.as_("dan") as http:
        hidden = await http.get("/api/workspaces/slug/ws-a")
        missing = await http.get("/api/workspaces/slug/no-such-workspace")
        assert hidden.status_code == missing.status_code == 404
        assert hidden.json() == missing.json()
    async with api.as_("bob") as http:
        assert (await http.get("/api/workspaces/slug/ws-a")).json()["id"] == "ws-a"


@pytest.mark.asyncio
async def test_an_inference_servers_key_is_never_listed() -> None:
    """The listing (a viewer's) returned each server's stored, encrypted ``api_key``
    (#904, Bn2): it says whether one is set, never what it is."""
    from types import SimpleNamespace

    from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary import (
        workspaces__primary_adapter__FastAPI as routes,
    )
    from naas_abi.apps.nexus.apps.api.app.services.workspaces.port import (
        InferenceServerRecord,
    )

    keyed = InferenceServerRecord(
        id="s1",
        workspace_id="ws-a",
        name="Local",
        type="ollama",
        endpoint="http://o:1",
        api_key="gAAAAAB-a-stored-ciphertext",
    )
    open_ = InferenceServerRecord(
        id="s2", workspace_id="ws-a", name="Open", type="ollama", endpoint="http://o:2"
    )

    async def servers(workspace_id: str):
        return [keyed, open_]

    service = SimpleNamespace(list_inference_servers=servers)
    listed = await routes.list_inference_servers(
        "ws-a", current_user=SimpleNamespace(id="bob"), service=service
    )
    rows = [row.model_dump() for row in listed]
    assert {row["name"]: row["has_api_key"] for row in rows} == {"Local": True, "Open": False}
    assert all("api_key" not in row for row in rows)
    assert "ciphertext" not in repr(rows)
