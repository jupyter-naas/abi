"""``/api/tenant`` on a real IAM: anyone reads the platform's effective colors; only the
platform admin changes them (``nexus:UpdatePlatformColors``) or resets them to the
configuration's."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.core import config
from naas_abi.apps.nexus.apps.api.app.core.config import TenantConfig
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (  # noqa: E501
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.tenant.adapters.primary.tenant__primary_adapter__FastAPI import (  # noqa: E501
    router,
)
from naas_abi.apps.nexus.apps.api.app.services.tenant.adapters.secondary.memory import (
    InMemoryPlatformColorsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.tenant.port import PlatformColors
from naas_abi.apps.nexus.apps.api.app.services.tenant.runtime import get_tenant_service
from naas_abi.apps.nexus.apps.api.app.services.tenant.service import TenantService

COLORS = {"primary_color": "#FF5500", "accent_color": "#112233"}


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> InMemoryPlatformColorsStore:
    monkeypatch.setattr(
        config.settings, "tenant", TenantConfig(primary_color="#003366", accent_color="#0055AA")
    )
    return InMemoryPlatformColorsStore()


@pytest.fixture
def world(team, store):
    team.platform_admin("root")
    return team


def client(store: InMemoryPlatformColorsStore, user: str | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api/tenant")
    if user is not None:
        app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
            id=user, email=f"{user}@example.com", name=user
        )
    app.dependency_overrides[get_tenant_service] = lambda: TenantService(store)
    return TestClient(app)


def colors_of(body: dict) -> tuple:
    return (body["primary_color"], body["accent_color"], body["colors_customized"])


def test_anyone_reads_the_configured_colors(store):
    response = client(store).get("/api/tenant")
    assert response.status_code == 200, response.text
    body = response.json()
    assert colors_of(body) == ("#003366", "#0055AA", False)
    assert (body["configured_primary_color"], body["configured_accent_color"]) == (
        "#003366",
        "#0055AA",
    )


def test_the_platform_admin_changes_the_colors_and_anyone_reads_them(world, store):
    response = client(store, "root").put("/api/tenant/colors", json=COLORS)
    assert response.status_code == 200, response.text
    assert colors_of(response.json()) == ("#FF5500", "#112233", True)
    assert colors_of(client(store).get("/api/tenant").json()) == ("#FF5500", "#112233", True)


def test_a_color_sent_as_null_follows_the_configuration(world, store):
    response = client(store, "root").put(
        "/api/tenant/colors", json={"primary_color": "#ff5500", "accent_color": None}
    )
    assert response.status_code == 200, response.text
    assert colors_of(response.json()) == ("#ff5500", "#0055AA", True)


def test_the_platform_admin_resets_the_colors_to_the_configuration(world, store):
    client(store, "root").put("/api/tenant/colors", json=COLORS)
    response = client(store, "root").delete("/api/tenant/colors")
    assert response.status_code == 200, response.text
    assert colors_of(response.json()) == ("#003366", "#0055AA", False)
    assert colors_of(client(store).get("/api/tenant").json()) == ("#003366", "#0055AA", False)


@pytest.mark.parametrize("color", ["red", "#12345", "#GGGGGG", "javascript:alert(1)"])
def test_a_color_that_is_not_hex_is_refused(world, store, color):
    response = client(store, "root").put(
        "/api/tenant/colors", json={"primary_color": color, "accent_color": "#112233"}
    )
    assert response.status_code == 422, response.text
    assert store.saved == []


def test_an_unknown_field_is_refused(world, store):
    response = client(store, "root").put(
        "/api/tenant/colors", json={**COLORS, "background_color": "#000000"}
    )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("user", ["owner", "admin", "member", "viewer", "stranger"])
def test_refused_to_anyone_but_a_platform_admin(world, store, user):
    """``admin`` and ``owner`` hold their roles at the organization and its workspace too:
    an organization's admin changes its own branding, never the platform's."""
    put = client(store, user).put("/api/tenant/colors", json=COLORS)
    assert put.status_code == 403, put.text
    delete = client(store, user).delete("/api/tenant/colors")
    assert delete.status_code == 403, delete.text
    assert store.saved == []


@pytest.mark.asyncio
async def test_the_stored_colors_are_what_the_service_reads(world, store):
    client(store, "root").put("/api/tenant/colors", json=COLORS)
    assert await store.get() == PlatformColors("#FF5500", "#112233")


def test_each_change_is_recorded_as_a_configuration_change(world, store, admin_changes):
    client(store, "root").put("/api/tenant/colors", json=COLORS)
    client(store, "root").delete("/api/tenant/colors")
    assert [
        (r.action.actor_id, r.action.service, r.action.operation, r.action.resource_id, r.phase)
        for r in admin_changes.records
    ] == [
        ("root", "tenant", "set_platform_colors", "platform_branding", "requested"),
        ("root", "tenant", "set_platform_colors", "platform_branding", "succeeded"),
        ("root", "tenant", "reset_platform_colors", "platform_branding", "requested"),
        ("root", "tenant", "reset_platform_colors", "platform_branding", "succeeded"),
    ]


def test_without_a_record_the_colors_do_not_change(world, store, admin_changes):
    admin_changes.fail = "no event log"
    put = client(store, "root").put("/api/tenant/colors", json=COLORS)
    assert put.status_code == 503, put.text
    assert store.saved == []
    assert colors_of(client(store).get("/api/tenant").json()) == ("#003366", "#0055AA", False)
