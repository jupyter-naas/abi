from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.graph.query.port import Binding, IGraphQueryStore
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import acting_as_header, knowledge_team
from naas_abi.apps.nexus.apps.api.app.services.maps.feed_layers.adapters.secondary.memory import (
    InMemoryMapsFeedLayerStore,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.feed_layers.service import (
    MapsFeedLayerService,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.layouts.adapters.primary import (
    maps_layouts__primary_adapter__FastAPI as api,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.layouts.adapters.secondary.memory import (
    InMemoryMapsLayoutStore,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.layouts.service import MapsLayoutService
from naas_abi.apps.nexus.apps.api.app.services.maps.settings.adapters.secondary.memory import (
    InMemoryMapsSettingsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.workspace_config import WorkspaceMapsDefaults

QUERY = "SELECT ?uri ?label ?lat ?lng WHERE { ?uri <http://ex/name> ?label ; <http://ex/lat> ?lat ; <http://ex/lng> ?lng }"
BODY = {"title": "Offices", "query": QUERY, "graphs": ["http://g/a"]}


class _Store(IGraphQueryStore):
    def select(self, sparql):
        return [
            {
                "uri": Binding("http://ex/p", True),
                "label": Binding("Paris", False),
                "lat": Binding("48.8", False),
                "lng": Binding("2.3", False),
            }
        ]

    def count(self, sparql):
        return 1

    def supports_fulltext(self):
        return False


@pytest.fixture
def client_for(monkeypatch):
    """A client acting as the workspace's user of that role (``ws-1``)."""
    settings = InMemoryMapsSettingsStore()
    service = MapsLayoutService(InMemoryMapsLayoutStore(), settings)
    layers = MapsFeedLayerService(InMemoryMapsFeedLayerStore(), settings, service)
    scoped_calls: list[tuple] = []

    async def scoped(user_id, workspace_id, graphs):
        scoped_calls.append((workspace_id, tuple(graphs)))
        return _Store()

    monkeypatch.setattr(api, "_scoped_store", scoped)
    app = FastAPI()
    app.include_router(api.router, prefix="/api/maps/layouts")
    app.dependency_overrides[api.get_maps_layout_service] = lambda: service
    app.dependency_overrides[api.get_maps_feed_layer_service] = lambda: layers
    app.dependency_overrides[api.maps_workspace_defaults] = WorkspaceMapsDefaults
    acting_as_header(app)

    def make(user: str) -> TestClient:
        return TestClient(app, headers={"x-user": user})

    make.scoped_calls = scoped_calls  # type: ignore[attr-defined]
    with knowledge_team() as team:
        make.team = team  # type: ignore[attr-defined]
        yield make


def test_admin_creates_layout_and_member_reads_its_feed(client_for) -> None:
    admin = client_for("admin")
    saved = admin.put("/api/maps/layouts/offices?workspace_id=ws-1", json=BODY)
    assert saved.status_code == 200, saved.text

    member = client_for("member")
    listed = member.get("/api/maps/layouts?workspace_id=ws-1").json()
    assert [layout["id"] for layout in listed["layouts"]] == ["offices"]
    assert listed["can_edit"] is False

    feed = member.get("/api/maps/layouts/offices/feed?workspace_id=ws-1")
    assert feed.status_code == 200
    assert feed.json()["features"][0]["properties"]["entityUri"] == "http://ex/p"
    # The query is narrowed to the layout's graphs.
    assert client_for.scoped_calls[-1] == ("ws-1", ("http://g/a",))


def test_viewers_read_the_feed_and_nothing_else(client_for) -> None:
    client_for("admin").put("/api/maps/layouts/offices?workspace_id=ws-1", json=BODY)
    viewer = client_for("viewer")
    assert viewer.get("/api/maps/layouts?workspace_id=ws-1").json()["can_edit"] is False
    assert viewer.get("/api/maps/layouts/offices/feed?workspace_id=ws-1").status_code == 200
    assert viewer.put("/api/maps/layouts/o2?workspace_id=ws-1", json=BODY).status_code == 403
    assert viewer.delete("/api/maps/layouts/offices?workspace_id=ws-1").status_code == 403


def test_strangers_and_other_workspaces_get_nothing(client_for) -> None:
    client_for("admin").put("/api/maps/layouts/offices?workspace_id=ws-1", json=BODY)
    for user, workspace in (("stranger", "ws-1"), ("admin2", "ws-1"), ("admin", "ws-2")):
        other = client_for(user)
        assert other.get(f"/api/maps/layouts?workspace_id={workspace}").status_code == 403
        feed = other.get(f"/api/maps/layouts/offices/feed?workspace_id={workspace}")
        assert feed.status_code == 403
        assert (
            other.put(f"/api/maps/layouts/o2?workspace_id={workspace}", json=BODY).status_code
            == 403
        )
        assert (
            other.post(
                "/api/maps/layouts/preview", json={**BODY, "workspace_id": workspace}
            ).status_code
            == 403
        )


def test_members_cannot_edit_hide_or_preview(client_for) -> None:
    member = client_for("member")

    assert member.put("/api/maps/layouts/offices?workspace_id=ws-1", json=BODY).status_code == 403
    assert (
        member.put(
            "/api/maps/layouts/earthquakes/visibility?workspace_id=ws-1", json={"hidden": True}
        ).status_code
        == 403
    )
    assert (
        member.post("/api/maps/layouts/preview", json={**BODY, "workspace_id": "ws-1"}).status_code
        == 403
    )
    assert member.delete("/api/maps/layouts/offices?workspace_id=ws-1").status_code == 403


def test_invalid_layouts_and_builtin_ids_are_refused(client_for) -> None:
    admin = client_for("owner")

    bad = admin.put(
        "/api/maps/layouts/offices?workspace_id=ws-1",
        json={**BODY, "query": "SELECT ?x WHERE { ?x ?p ?o }"},
    )
    assert bad.status_code == 422
    assert any("?lat" in e for e in bad.json()["detail"]["errors"])
    taken = admin.put("/api/maps/layouts/earthquakes?workspace_id=ws-1", json=BODY)
    assert taken.status_code == 422


def test_hiding_builtin_and_custom_layouts(client_for) -> None:
    admin = client_for("admin")
    admin.put("/api/maps/layouts/offices?workspace_id=ws-1", json=BODY)

    admin.put("/api/maps/layouts/earthquakes/visibility?workspace_id=ws-1", json={"hidden": True})
    hidden = admin.put(
        "/api/maps/layouts/offices/visibility?workspace_id=ws-1", json={"hidden": True}
    ).json()

    assert hidden["hidden"] == ["earthquakes", "offices"]
    assert admin.get("/api/maps/layouts?workspace_id=ws-1").json()["hidden"] == [
        "earthquakes",
        "offices",
    ]


def test_switching_whole_feeds_off(client_for) -> None:
    admin = client_for("admin")
    url = "/api/maps/layouts/{}/feed-visibility?workspace_id=ws-1"

    admin.put(url.format("earthquakes"), json={"hidden": True})
    switched = admin.put(url.format("offices"), json={"hidden": True}).json()
    assert switched == {"hidden_feeds": ["earthquakes", "offices"]}
    assert admin.put(url.format("offices"), json={"hidden": False}).json() == {
        "hidden_feeds": ["earthquakes"]
    }
    member = client_for("member")
    assert member.put(url.format("offices"), json={"hidden": True}).status_code == 403


def test_switching_feeds_in_bulk(client_for) -> None:
    admin = client_for("admin")
    url = "/api/maps/layouts/feed-visibility?workspace_id=ws-1"

    off = admin.post(url, json={"ids": ["earthquakes", "iss", "offices"], "hidden": True})
    assert off.json() == {"hidden_feeds": ["earthquakes", "iss", "offices"]}
    on = admin.post(url, json={"ids": ["iss", "offices"], "hidden": False})
    assert on.json() == {"hidden_feeds": ["earthquakes"]}
    assert admin.post(url, json={"ids": [], "hidden": True}).status_code == 422
    assert client_for("member").post(url, json={"ids": ["iss"], "hidden": True}).status_code == 403


def test_switching_feeds_in_bulk_is_decided_for_each_feed(client_for) -> None:
    """The bulk route was decided on ``layout/-`` and applied to every id sent: a feed
    its admin may not switch went with the others (#904, B6)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container

    client_for.team.deny(
        "admin",
        ["nexus:SetLayoutVisibility"],
        ["${scope}/nexus:layout/offices"],
        workspace_container("org-1", "ws-1"),
    )
    admin = client_for("admin")
    url = "/api/maps/layouts/feed-visibility?workspace_id=ws-1"
    refused = admin.post(url, json={"ids": ["iss", "offices"], "hidden": True})
    assert refused.status_code == 403, refused.text
    single = "/api/maps/layouts/offices/feed-visibility?workspace_id=ws-1"
    assert admin.put(single, json={"hidden": True}).status_code == 403
    hidden = admin.post(url, json={"ids": ["iss"], "hidden": True}).json()["hidden_feeds"]
    assert "iss" in hidden and "offices" not in hidden


def test_preview_reports_errors_or_pins(client_for) -> None:
    admin = client_for("admin")

    invalid = admin.post(
        "/api/maps/layouts/preview", json={**BODY, "workspace_id": "ws-1", "query": "nope"}
    ).json()
    assert invalid["errors"] and invalid["count"] == 0
    ok = admin.post("/api/maps/layouts/preview", json={**BODY, "workspace_id": "ws-1"}).json()
    assert ok["errors"] == [] and ok["count"] == 1 and ok["type"] == "FeatureCollection"
    assert ok["features"][0]["properties"]["label"] == "Paris"


def test_delete_unknown_layout_is_404(client_for) -> None:
    assert client_for("admin").delete("/api/maps/layouts/nope?workspace_id=ws-1").status_code == 404


def test_feed_layer_record_and_colors(client_for) -> None:
    admin = client_for("admin")
    body = {
        "title": "Acme",
        "feed_type": "geojson_url",
        "feed_url": "/api/maps/organization-facilities/acme",
        "category": "organizations-facility",
        "color": "#171c8f",
    }
    assert admin.put("/api/maps/layouts/acme?workspace_id=ws-1", json=body).status_code == 200
    # A legacy category slug is stored as its group label; group wins when sent.
    assert admin.get("/api/maps/layouts/acme?workspace_id=ws-1").json()["group"] == (
        "Organizations Facilities"
    )
    renamed = {**body, "group": "Partners"}
    assert admin.put("/api/maps/layouts/acme?workspace_id=ws-1", json=renamed).status_code == 200
    assert admin.get("/api/maps/layouts/acme?workspace_id=ws-1").json()["group"] == "Partners"

    member = client_for("member")
    record = member.get("/api/maps/layouts/acme?workspace_id=ws-1").json()
    assert record["feed_url"] == "/api/maps/organization-facilities/acme"
    assert member.get("/api/maps/layouts/nope?workspace_id=ws-1").status_code == 404
    assert (
        member.put(
            "/api/maps/layouts/earthquakes/color?workspace_id=ws-1", json={"color": "#000000"}
        ).status_code
        == 403
    )

    admin = client_for("admin")
    colored = admin.put(
        "/api/maps/layouts/earthquakes/color?workspace_id=ws-1", json={"color": "#112233"}
    )
    assert colored.json() == {"colors": {"earthquakes": "#112233"}}
    assert admin.get("/api/maps/layouts?workspace_id=ws-1").json()["colors"] == {
        "earthquakes": "#112233"
    }
