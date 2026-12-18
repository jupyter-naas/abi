"""Platform settings › Resources › Workflows: every workflow and pipeline, read only."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    require_superadmin,
)
from naas_abi.apps.nexus.apps.api.app.services.modules import scopes
from naas_abi.apps.nexus.apps.api.app.services.modules.scopes import Exposed
from naas_abi.apps.nexus.apps.api.app.services.sysadmin import factory
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.primary.sysadmin__primary_adapter__FastAPI import (  # noqa: E501
    router,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import JobDefinition


def test_lists_every_workflow_and_pipeline_and_which_run_as_orchestrations(monkeypatch) -> None:
    async def workflows(service=None):
        return [
            Exposed("workflow", "acme.flows", "ingest", "ingest", "Fetches."),
            Exposed(
                "pipeline",
                "naas_abi",
                "pipeline.add_individual_pipeline",
                "pipeline.add_individual_pipeline",
            ),
        ]

    class Admin:
        async def definitions(self):
            return [JobDefinition("acme.flows", "ingest", "", "remote", kind="workflow")], {}

    monkeypatch.setattr(scopes, "workflows", workflows)
    monkeypatch.setattr(factory, "get_jobs_admin", lambda: Admin())
    app = FastAPI()
    app.include_router(router, prefix="/api/admin/system")
    app.dependency_overrides[require_superadmin] = lambda: SimpleNamespace(id="root")
    body = TestClient(app).get("/api/admin/system/workflows").json()

    assert [
        (w["module_id"], w["name"], w["type"], w["orchestration"]) for w in body["workflows"]
    ] == [
        ("acme.flows", "ingest", "workflow", True),
        ("naas_abi", "pipeline.add_individual_pipeline", "pipeline", False),
    ]
    assert body["workflows"][0]["description"] == "Fetches."
