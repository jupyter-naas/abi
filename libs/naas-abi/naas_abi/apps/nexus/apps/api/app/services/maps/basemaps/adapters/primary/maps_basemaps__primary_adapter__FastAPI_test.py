from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import acting_as_header, knowledge_team
from naas_abi.apps.nexus.apps.api.app.services.maps.basemaps.adapters.primary import (
    maps_basemaps__primary_adapter__FastAPI as api,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.basemaps.adapters.secondary.memory import (
    InMemoryMapsBasemapStore,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.basemaps.basemaps__schema import (
    MapsBasemap,
    MapsBasemapPreview,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.basemaps.service import MapsBasemapService
from naas_abi.apps.nexus.apps.api.app.services.maps.seeds import (
    MapsBasemapSeed,
    register_maps_seeds,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.settings.adapters.secondary.memory import (
    InMemoryMapsSettingsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.workspace_config import WorkspaceMapsDefaults

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>'
BODY = {"title": "EMEA", "renderer": {"kind": "countries"}}


@pytest.fixture
def client_for(monkeypatch):
    service = MapsBasemapService(InMemoryMapsBasemapStore(), InMemoryMapsSettingsStore())
    app = FastAPI()
    register_maps_seeds(
        app,
        basemaps=[
            MapsBasemapSeed(
                MapsBasemap(
                    id="group-countries",
                    title="Group",
                    category="organization",
                    renderer={"kind": "countries", "palette": {"fill": "#e2e8f0"}},
                ),
                MapsBasemapPreview("image/svg+xml", SVG),
            )
        ],
    )
    app.include_router(api.router, prefix="/api/maps/basemaps")
    app.dependency_overrides[api.get_maps_basemap_service] = lambda: service
    app.dependency_overrides[api.maps_workspace_defaults] = WorkspaceMapsDefaults

    acting_as_header(app)

    def make(role: str) -> TestClient:
        """A client acting as the workspace's user of that role (``ws-1``)."""
        return TestClient(app, headers={"x-user": role})

    with knowledge_team():
        yield make


def test_member_lists_core_and_deployment_seeds_with_previews(client_for) -> None:
    member = client_for("member")
    listed = member.get("/api/maps/basemaps?workspace_id=ws-1").json()

    ids = [b["id"] for b in listed["basemaps"]]
    assert ids[:4] == ["openstreetmap", "natural-earth", "esri-imagery", "opentopomap"]
    assert ids[4] == "group-countries"
    assert listed["can_edit"] is False

    preview = member.get("/api/maps/basemaps/group-countries/preview?workspace_id=ws-1")
    assert preview.status_code == 200
    assert preview.headers["content-type"] == "image/svg+xml"
    assert preview.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in preview.headers["content-security-policy"]
    assert preview.content == SVG


def test_admin_full_lifecycle(client_for) -> None:
    admin = client_for("admin")
    admin.get("/api/maps/basemaps?workspace_id=ws-1")

    assert admin.put("/api/maps/basemaps/emea?workspace_id=ws-1", json=BODY).status_code == 200
    uploaded = admin.put(
        "/api/maps/basemaps/emea/preview?workspace_id=ws-1",
        content=SVG,
        headers={"Content-Type": "image/svg+xml"},
    )
    assert uploaded.status_code == 200 and uploaded.json()["preview_version"] == 1
    renamed = admin.put(
        "/api/maps/basemaps/emea?workspace_id=ws-1", json={**BODY, "title": "Europe"}
    ).json()
    assert renamed["title"] == "Europe" and renamed["preview_version"] == 1

    hidden = admin.put(
        "/api/maps/basemaps/group-countries/visibility?workspace_id=ws-1", json={"hidden": True}
    ).json()
    assert hidden == {"hidden": ["group-countries"]}
    # Another session reads the same flags from the server.
    assert client_for("member").get("/api/maps/basemaps?workspace_id=ws-1").json()["hidden"] == [
        "group-countries"
    ]

    admin = client_for("admin")
    assert admin.delete("/api/maps/basemaps/group-countries?workspace_id=ws-1").status_code == 409
    assert admin.delete("/api/maps/basemaps/emea?workspace_id=ws-1").status_code == 200
    assert admin.get("/api/maps/basemaps/emea/preview?workspace_id=ws-1").status_code == 404


def test_members_cannot_write(client_for) -> None:
    member = client_for("member")
    assert member.put("/api/maps/basemaps/emea?workspace_id=ws-1", json=BODY).status_code == 403
    assert (
        member.put(
            "/api/maps/basemaps/openstreetmap/visibility?workspace_id=ws-1", json={"hidden": True}
        ).status_code
        == 403
    )
    assert (
        member.put(
            "/api/maps/basemaps/openstreetmap/preview?workspace_id=ws-1",
            content=SVG,
            headers={"Content-Type": "image/svg+xml"},
        ).status_code
        == 403
    )
    assert member.delete("/api/maps/basemaps/emea?workspace_id=ws-1").status_code == 403


def test_bad_previews_and_renderers_are_422(client_for) -> None:
    admin = client_for("owner")
    admin.put("/api/maps/basemaps/emea?workspace_id=ws-1", json=BODY)

    wrong_type = admin.put(
        "/api/maps/basemaps/emea/preview?workspace_id=ws-1",
        content=SVG,
        headers={"Content-Type": "image/png"},
    )
    assert wrong_type.status_code == 422
    too_big = admin.put(
        "/api/maps/basemaps/emea/preview?workspace_id=ws-1",
        content=b"\x89PNG\r\n\x1a\n" + b"\x00" * 600_000,
        headers={"Content-Type": "image/png"},
    )
    assert too_big.status_code == 413
    bad = admin.put(
        "/api/maps/basemaps/emea?workspace_id=ws-1",
        json={"title": "x", "renderer": {"kind": "tile", "url": "javascript:x"}},
    )
    assert bad.status_code == 422


@pytest.fixture
def maps_for(monkeypatch):
    """Basemap routes and the catalog read on one app; ``make(role)`` gives a client."""
    from naas_abi.apps.nexus.apps.api.app.services.maps.catalog.adapters.primary import (
        maps_catalog__primary_adapter__FastAPI as catalog_api,
    )
    from naas_abi.apps.nexus.apps.api.app.services.maps.feed_layers import dependencies
    from naas_abi.apps.nexus.apps.api.app.services.maps.feed_layers.adapters.secondary.memory import (  # noqa: E501
        InMemoryMapsFeedLayerStore,
    )
    from naas_abi.apps.nexus.apps.api.app.services.maps.feed_layers.service import (
        MapsFeedLayerService,
    )
    from naas_abi.apps.nexus.apps.api.app.services.maps.layouts.adapters.primary import (
        maps_layouts__primary_adapter__FastAPI as layouts_api,
    )
    from naas_abi.apps.nexus.apps.api.app.services.maps.layouts.adapters.secondary.memory import (
        InMemoryMapsLayoutStore,
    )
    from naas_abi.apps.nexus.apps.api.app.services.maps.layouts.service import MapsLayoutService

    settings = InMemoryMapsSettingsStore()
    basemaps = MapsBasemapService(InMemoryMapsBasemapStore(), settings)
    layouts = MapsLayoutService(InMemoryMapsLayoutStore(), settings)
    feed_layers = MapsFeedLayerService(InMemoryMapsFeedLayerStore(), settings, layouts)
    app = FastAPI()
    register_maps_seeds(app)
    app.include_router(api.router, prefix="/api/maps/basemaps")
    app.include_router(catalog_api.router, prefix="/api/maps/catalog")
    app.dependency_overrides[api.get_maps_basemap_service] = lambda: basemaps
    app.dependency_overrides[layouts_api.get_maps_layout_service] = lambda: layouts
    app.dependency_overrides[dependencies.get_maps_feed_layer_service] = lambda: feed_layers
    app.dependency_overrides[api.maps_workspace_defaults] = WorkspaceMapsDefaults
    acting_as_header(app)

    def make(role: str) -> TestClient:
        return TestClient(app, headers={"x-user": role})

    make.settings = settings  # type: ignore[attr-defined]
    make.view = lambda on: monkeypatch.setattr(catalog_api, "viewing", lambda: on)  # type: ignore[attr-defined]
    with knowledge_team():
        yield make


DEFAULT = "/api/maps/basemaps/default?workspace_id=ws-1"
CATALOG = "/api/maps/catalog?workspace_id=ws-1"


def test_admin_sets_and_resets_the_workspace_default(maps_for) -> None:
    admin = maps_for("admin")
    catalog = admin.get(CATALOG).json()
    assert catalog["default_basemap_id"] == "openstreetmap"
    assert catalog["workspace_default_basemap_id"] is None

    saved = admin.post(DEFAULT, json={"basemap_id": "natural-earth"})
    assert saved.status_code == 200
    assert saved.json() == {
        "default_basemap_id": "natural-earth",
        "workspace_default_basemap_id": "natural-earth",
    }
    # Every member's map opens on it; another workspace keeps the deployment default.
    member = maps_for("member")
    assert member.get(CATALOG).json()["default_basemap_id"] == "natural-earth"
    assert member.get("/api/maps/basemaps?workspace_id=ws-1").json()["default_basemap_id"] == (
        "natural-earth"
    )
    assert admin.get("/api/maps/catalog?workspace_id=ws-2").json()["default_basemap_id"] == (
        "openstreetmap"
    )

    reset = admin.post(DEFAULT, json={"basemap_id": None})
    assert reset.json() == {
        "default_basemap_id": "openstreetmap",
        "workspace_default_basemap_id": None,
    }
    assert member.get(CATALOG).json()["default_basemap_id"] == "openstreetmap"


def test_the_default_is_refused_for_unknown_or_hidden_basemaps(maps_for) -> None:
    admin = maps_for("admin")
    admin.get(CATALOG)

    assert admin.post(DEFAULT, json={"basemap_id": "Bad Id"}).status_code == 422
    assert admin.post(DEFAULT, json={"basemap_id": "nowhere"}).status_code == 404
    assert admin.post(DEFAULT, json={}).status_code == 422
    admin.put("/api/maps/basemaps/esri-imagery/visibility?workspace_id=ws-1", json={"hidden": True})
    assert admin.post(DEFAULT, json={"basemap_id": "esri-imagery"}).status_code == 409
    assert admin.get(CATALOG).json()["workspace_default_basemap_id"] is None


def test_members_cannot_choose_the_default(maps_for) -> None:
    member = maps_for("member")
    assert member.post(DEFAULT, json={"basemap_id": "natural-earth"}).status_code == 403
    assert member.post(DEFAULT, json={"basemap_id": None}).status_code == 403


def test_hiding_or_deleting_the_default_falls_back_in_the_catalog(maps_for) -> None:
    admin = maps_for("admin")
    admin.get(CATALOG)
    admin.put("/api/maps/basemaps/emea?workspace_id=ws-1", json=BODY)
    admin.post(DEFAULT, json={"basemap_id": "emea"})
    assert admin.get(CATALOG).json()["default_basemap_id"] == "emea"

    admin.put("/api/maps/basemaps/emea/visibility?workspace_id=ws-1", json={"hidden": True})
    hidden = admin.get(CATALOG).json()
    assert hidden["default_basemap_id"] == "openstreetmap"
    assert hidden["workspace_default_basemap_id"] == "emea"  # kept, not applied

    admin.put("/api/maps/basemaps/emea/visibility?workspace_id=ws-1", json={"hidden": False})
    assert admin.delete("/api/maps/basemaps/emea?workspace_id=ws-1").status_code == 200
    assert admin.get(CATALOG).json()["default_basemap_id"] == "openstreetmap"


def test_the_catalog_in_a_view_answers_the_stored_default_and_writes_nothing(maps_for) -> None:
    admin = maps_for("admin")
    admin.get(CATALOG)
    admin.post(DEFAULT, json={"basemap_id": "natural-earth"})
    before = asyncio.run(maps_for.settings.get("ws-1"))
    fresh = asyncio.run(maps_for.settings.get("ws-3"))
    maps_for.view(True)

    member = maps_for("member")
    assert member.get(CATALOG).json()["default_basemap_id"] == "natural-earth"
    assert member.get("/api/maps/catalog?workspace_id=ws-3").json()["default_basemap_id"] == (
        "openstreetmap"
    )
    assert asyncio.run(maps_for.settings.get("ws-1")) == before
    assert asyncio.run(maps_for.settings.get("ws-3")) == fresh
