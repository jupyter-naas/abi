from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.core import config
from naas_abi.apps.nexus.apps.api.app.core.config import TenantConfig
from naas_abi.apps.nexus.apps.api.app.services.tenant import TenantService


@pytest.mark.asyncio
async def test_the_tenant_names_the_site(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        config.settings, "tenant", TenantConfig(name="Acme Portal", tab_title="Acme")
    )
    tenant = await TenantService.get_tenant_config()
    assert (tenant.name, tenant.tab_title) == ("Acme Portal", "Acme")


@pytest.mark.asyncio
async def test_without_a_name_the_tenant_has_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config.settings, "tenant", TenantConfig())
    assert (await TenantService.get_tenant_config()).name is None


def test_the_module_configuration_accepts_a_name() -> None:
    from naas_abi import TenantConfig as ModuleTenantConfig

    assert ModuleTenantConfig(name="Acme Portal").name == "Acme Portal"


@pytest.mark.asyncio
async def test_the_tenant_gives_its_domain_and_ontology_namespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.settings, "tenant", TenantConfig(domain="example.org"))
    monkeypatch.setattr(config.settings, "ontology_base_uri", None)
    tenant = await TenantService.get_tenant_config()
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
    tenant = await TenantService.get_tenant_config()
    assert (tenant.domain, tenant.ontology_namespace) == (None, "http://ontology.naas.ai/")


@pytest.mark.asyncio
async def test_a_configured_namespace_wins_over_the_domain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.settings, "tenant", TenantConfig(domain="example.org"))
    monkeypatch.setattr(config.settings, "ontology_base_uri", "https://kg.acme.example/")
    tenant = await TenantService.get_tenant_config()
    assert tenant.ontology_namespace == "https://kg.acme.example/"


def test_get_api_tenant_answers_the_domain_and_namespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import tenant as tenant_endpoint

    monkeypatch.setattr(config.settings, "tenant", TenantConfig(domain="example.org"))
    monkeypatch.setattr(config.settings, "ontology_base_uri", None)
    app = FastAPI()
    app.include_router(tenant_endpoint.router, prefix="/api/tenant")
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
