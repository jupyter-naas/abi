"""``/api/workspaces/{id}/home-widgets``: members read, admins write (workspace,
organization, platform), each sees the widgets of their features. A real IAM decides
(``knowledge_team``: ``ws-1`` and ``ws-2`` of ``org-1``, a user of each role, ``root``
the platform admin, ``stranger``)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import (
    acting_as_header,
    client,
    knowledge_team,
)
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.adapters.primary import (
    home_widgets__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.adapters.secondary.iam_features import (  # noqa: E501
    IamFeatureAccess,
)
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.adapters.secondary.memory import (
    InMemoryHomeWidgetsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.service import HomeWidgetsService

LAYOUT = {
    "widgets": [
        {"id": "hello", "type": "note", "size": "medium", "config": {"text": "Welcome"}},
        {"id": "time", "type": "clock"},
    ]
}


@pytest.fixture
def service() -> Iterator[HomeWidgetsService]:
    with knowledge_team():
        yield HomeWidgetsService(InMemoryHomeWidgetsStore(), IamFeatureAccess())


def app_for(service: HomeWidgetsService) -> FastAPI:
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/workspaces")
    app.dependency_overrides[routes.get_home_widgets_service] = lambda: service
    return acting_as_header(app)


async def call(service, user: str, method: str = "GET", workspace: str = "ws-1", **kw):
    async with client(app_for(service), user) as http:
        return await http.request(method, f"/api/workspaces/{workspace}/home-widgets", **kw)


@pytest.mark.parametrize("user", ["owner", "admin", "root"])
async def test_admins_save_the_widgets_and_members_read_them(service, user) -> None:
    saved = await call(service, user, "PUT", json=LAYOUT)
    assert saved.status_code == 200, saved.text
    read = await call(service, "member")
    assert read.status_code == 200
    assert [w["id"] for w in read.json()["widgets"]] == ["hello", "time"]


@pytest.mark.parametrize("user", ["member", "viewer", "owner2", "stranger"])
async def test_who_does_not_administer_the_workspace_cannot_save(service, user) -> None:
    assert (await call(service, user, "PUT", json=LAYOUT)).status_code == 403


async def test_who_is_not_in_the_workspace_cannot_read(service) -> None:
    assert (await call(service, "stranger")).status_code == 403


async def test_a_widget_comes_back_on_the_cell_it_was_dropped_on(service) -> None:
    layout = {
        "widgets": [{"id": "time", "type": "clock", "x": 6, "y": 2}, {"id": "n", "type": "note"}]
    }
    saved = await call(service, "admin", "PUT", json=layout)
    assert saved.json()["widgets"][0] == {
        "id": "time",
        "type": "clock",
        "size": "small",
        "config": {},
        "x": 6,
        "y": 2,
    }
    read = (await call(service, "member")).json()["widgets"]
    assert [(w["id"], w.get("x"), w.get("y")) for w in read] == [("time", 6, 2), ("n", None, None)]
    assert "x" not in read[1]


async def test_a_bad_layout_is_a_422_that_says_why(service) -> None:
    bad = {"widgets": [{"id": "x", "type": "weather"}]}
    response = await call(service, "admin", "PUT", json=bad)
    assert response.status_code == 422
    assert "weather" in response.json()["detail"]
