from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.core import config
from naas_abi.apps.nexus.apps.api.app.core.config import TenantConfig
from naas_abi.apps.nexus.apps.api.app.services.tenant import (
    InvalidColorError,
    PlatformColors,
    TenantService,
)
from naas_abi.apps.nexus.apps.api.app.services.tenant.adapters.secondary.memory import (
    InMemoryPlatformColorsStore,
)

CONFIGURED = TenantConfig(primary_color="#003366", accent_color="#0055AA")


@pytest.fixture
def store() -> InMemoryPlatformColorsStore:
    return InMemoryPlatformColorsStore()


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch, store) -> TenantService:
    monkeypatch.setattr(config.settings, "tenant", CONFIGURED)
    return TenantService(store)


@pytest.mark.asyncio
async def test_the_tenant_names_the_site(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setattr(
        config.settings, "tenant", TenantConfig(name="Acme Portal", tab_title="Acme")
    )
    tenant = await TenantService(store).get_tenant_config()
    assert (tenant.name, tenant.tab_title) == ("Acme Portal", "Acme")


@pytest.mark.asyncio
async def test_without_a_name_the_tenant_has_none(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setattr(config.settings, "tenant", TenantConfig())
    assert (await TenantService(store).get_tenant_config()).name is None


@pytest.mark.asyncio
async def test_the_tenant_names_the_default_theme(monkeypatch: pytest.MonkeyPatch, store) -> None:
    monkeypatch.setattr(config.settings, "tenant", TenantConfig(default_theme="light"))
    assert (await TenantService(store).get_tenant_config()).default_theme == "light"
    monkeypatch.setattr(config.settings, "tenant", TenantConfig())
    assert (await TenantService(store).get_tenant_config()).default_theme is None


def test_the_default_theme_is_light_dark_or_system() -> None:
    from naas_abi import TenantConfig as ModuleTenantConfig
    from pydantic import ValidationError

    assert ModuleTenantConfig(default_theme="system").default_theme == "system"
    with pytest.raises(ValidationError):
        ModuleTenantConfig(default_theme="blue")
    with pytest.raises(ValidationError):
        TenantConfig(default_theme="blue")


def test_the_module_configuration_accepts_a_name() -> None:
    from naas_abi import TenantConfig as ModuleTenantConfig

    assert ModuleTenantConfig(name="Acme Portal").name == "Acme Portal"


@pytest.mark.asyncio
async def test_the_tenant_gives_its_domain_and_ontology_namespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.settings, "tenant", TenantConfig(domain="example.org"))
    monkeypatch.setattr(config.settings, "ontology_base_uri", None)
    tenant = await TenantService(InMemoryPlatformColorsStore()).get_tenant_config()
    assert (tenant.domain, tenant.ontology_namespace) == (
        "example.org",
        "https://ontology.example.org/",
    )


@pytest.mark.asyncio
async def test_without_a_domain_the_namespace_is_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.settings, "tenant", TenantConfig())
    monkeypatch.setattr(config.settings, "ontology_base_uri", None)
    tenant = await TenantService(InMemoryPlatformColorsStore()).get_tenant_config()
    assert (tenant.domain, tenant.ontology_namespace) == (None, "http://ontology.naas.ai/")


@pytest.mark.asyncio
async def test_a_configured_namespace_wins_over_the_domain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.settings, "tenant", TenantConfig(domain="example.org"))
    monkeypatch.setattr(config.settings, "ontology_base_uri", "https://kg.acme.example/")
    tenant = await TenantService(InMemoryPlatformColorsStore()).get_tenant_config()
    assert tenant.ontology_namespace == "https://kg.acme.example/"


def test_get_api_tenant_answers_the_domain_and_namespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from naas_abi.apps.nexus.apps.api.app.services.tenant.adapters.primary import (
        tenant__primary_adapter__FastAPI as tenant_endpoint,
    )
    from naas_abi.apps.nexus.apps.api.app.services.tenant.runtime import get_tenant_service

    monkeypatch.setattr(config.settings, "tenant", TenantConfig(domain="example.org"))
    monkeypatch.setattr(config.settings, "ontology_base_uri", None)
    app = FastAPI()
    app.include_router(tenant_endpoint.router, prefix="/api/tenant")
    app.dependency_overrides[get_tenant_service] = lambda: TenantService(
        InMemoryPlatformColorsStore()
    )
    body = TestClient(app).get("/api/tenant").json()
    assert (body["domain"], body["ontology_namespace"]) == (
        "example.org",
        "https://ontology.example.org/",
    )


def test_the_tenant_domain_must_be_a_host_name() -> None:
    from pydantic import ValidationError

    assert TenantConfig(domain=" Example.org ").domain == "example.org"
    with pytest.raises(ValidationError):
        TenantConfig(domain="https://example.org/")


@pytest.mark.asyncio
async def test_without_stored_colors_the_configuration_decides(service) -> None:
    tenant = await service.get_tenant_config()
    assert (tenant.primary_color, tenant.accent_color) == ("#003366", "#0055AA")
    assert (tenant.configured_primary_color, tenant.configured_accent_color) == (
        "#003366",
        "#0055AA",
    )
    assert tenant.colors_customized is False


@pytest.mark.asyncio
async def test_stored_colors_take_over_the_configuration(service, store) -> None:
    tenant = await service.set_colors(
        PlatformColors(primary_color="#FF5500", accent_color="#112233"), user_id="root"
    )
    assert (tenant.primary_color, tenant.accent_color) == ("#FF5500", "#112233")
    assert (tenant.configured_primary_color, tenant.configured_accent_color) == (
        "#003366",
        "#0055AA",
    )
    assert tenant.colors_customized is True
    assert await store.get() == PlatformColors(primary_color="#FF5500", accent_color="#112233")
    assert (await service.get_tenant_config()).primary_color == "#FF5500"


@pytest.mark.asyncio
async def test_a_color_left_out_follows_the_configuration(service) -> None:
    tenant = await service.set_colors(PlatformColors(primary_color="#ff5500"), user_id="root")
    assert (tenant.primary_color, tenant.accent_color) == ("#ff5500", "#0055AA")
    assert tenant.colors_customized is True


@pytest.mark.asyncio
async def test_reset_falls_back_to_the_configuration(service, store) -> None:
    await service.set_colors(
        PlatformColors(primary_color="#FF5500", accent_color="#112233"), user_id="root"
    )
    tenant = await service.reset_colors(user_id="root")
    assert (tenant.primary_color, tenant.accent_color) == ("#003366", "#0055AA")
    assert tenant.colors_customized is False
    assert await store.get() == PlatformColors()


@pytest.mark.asyncio
async def test_colors_are_trimmed(service) -> None:
    tenant = await service.set_colors(PlatformColors(primary_color="  #ABCDEF "), user_id="root")
    assert tenant.primary_color == "#ABCDEF"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "color", ["red", "#12345", "#1234567", "123456", "#GGGGGG", "", "url(x)", "#fff"]
)
async def test_only_hex_colors_are_stored(service, store, color: str) -> None:
    with pytest.raises(InvalidColorError):
        await service.set_colors(PlatformColors(accent_color=color), user_id="root")
    assert await store.get() == PlatformColors()


@pytest.mark.asyncio
async def test_a_new_accent_too_light_to_read_is_refused(service, store) -> None:
    with pytest.raises(InvalidColorError, match="too light"):
        await service.set_colors(
            PlatformColors(primary_color="#003366", accent_color="#FCE500"), user_id="u-1"
        )
    assert (await store.get()).accent_color is None


@pytest.mark.asyncio
async def test_the_accent_in_force_passes_unchanged(monkeypatch: pytest.MonkeyPatch, store) -> None:
    # A configuration with a pale accent: changing only the primary still saves.
    monkeypatch.setattr(
        config.settings, "tenant", TenantConfig(primary_color="#003366", accent_color="#1FA574")
    )
    tenant = await TenantService(store).set_colors(
        PlatformColors(primary_color="#112233", accent_color="#1FA574"), user_id="u-1"
    )
    assert (tenant.primary_color, tenant.accent_color) == ("#112233", "#1FA574")


@pytest.mark.asyncio
async def test_the_tenant_names_the_default_language(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryPlatformColorsStore
) -> None:
    monkeypatch.setattr(config.settings, "tenant", TenantConfig(default_language="fr"))
    assert (await TenantService(store).get_tenant_config()).default_language == "fr"
    monkeypatch.setattr(config.settings, "tenant", TenantConfig())
    assert (await TenantService(store).get_tenant_config()).default_language is None


def test_the_default_language_is_one_the_web_app_has() -> None:
    from naas_abi import TenantConfig as ModuleTenantConfig
    from pydantic import ValidationError

    assert ModuleTenantConfig(default_language="fr").default_language == "fr"
    for code in ("es", "FR", ""):
        with pytest.raises(ValidationError):
            ModuleTenantConfig(default_language=code)
        with pytest.raises(ValidationError):
            TenantConfig(default_language=code)
