"""Platform Settings › Knowledge graph › Read model: ``/api/graph/admin/read-model``.

Driven as each role against a real IAM (``knowledge_team``), over an in-memory read
model; the Orchestrations jobs are a recording double, as for the snapshots.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import Depends, FastAPI
from naas_abi import ABIModule
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import (
    acting_as_header,
    client,
    knowledge_team,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.adapters.secondary.rebuild_jobs_admin import (  # noqa: E501
    RebuildRun,
    get_read_model_jobs,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.factory import (
    build_graph_read_model,
    get_graph_read_model,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    GraphRecord,
    GraphStats,
    GraphTerm,
    IGraphSource,
    IReadModelJobs,
    ReadModelJobsUnavailable,
)

_CONFIG = SimpleNamespace(
    configuration=SimpleNamespace(
        nexus_config=SimpleNamespace(ontology_base_uri="http://ontology.naas.ai/nexus/")
    )
)
with patch.object(ABIModule, "get_instance", return_value=_CONFIG):
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary import (
        graph__primary_adapter__FastAPI as graph_api,
    )
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary import (
        graph__primary_adapter__read_model as read_model_api,
    )

BASE = "/api/graph/admin/read-model"
SALES = "http://example.org/graph/sales"


class RecordingJobs(IReadModelJobs):
    def __init__(self, *, down: bool = False) -> None:
        self.started: list[tuple[str, dict[str, Any]]] = []
        self.down = down

    async def start(self, actor_id: str, payload: dict[str, Any]) -> str:
        if self.down:
            raise ReadModelJobsUnavailable("NATS mode is off")
        self.started.append((actor_id, payload))
        return f"run-{len(self.started)}"

    async def recent(self, limit: int) -> list[RebuildRun]:
        if self.down:
            raise ReadModelJobsUnavailable("NATS mode is off")
        return [RebuildRun(run_id="run-7", status="SUCCEEDED", payload={"full": True})]


class OneGraph(IGraphSource):
    def knowledge_graphs(self) -> list[GraphRecord]:
        return [GraphRecord(iri=SALES, label="Sales")]

    def knowledge_graph(self, iri: str) -> GraphRecord | None:
        return GraphRecord(iri=SALES, label="Sales") if iri == SALES else None

    def stats(self, iri: str) -> GraphStats:
        from datetime import UTC, datetime

        return GraphStats(subject=iri, kind="graph", computed_at=datetime.now(UTC), instances=1)

    def terms(self, iri: str) -> list[GraphTerm]:
        return []


def make_app(service: Any, jobs: Any) -> FastAPI:
    app = FastAPI()
    app.include_router(
        read_model_api.router,
        prefix="/api/graph",
        dependencies=[Depends(get_current_user_required)],
    )
    app.dependency_overrides[get_graph_read_model] = lambda: service
    app.dependency_overrides[get_read_model_jobs] = lambda: jobs
    return acting_as_header(app)


@pytest.fixture
def team():
    with knowledge_team() as nexus:
        yield nexus


@pytest.fixture
def service():
    built = build_graph_read_model("memory")
    built.bind_sources(OneGraph())
    return built


def test_the_graph_router_serves_the_read_model_routes():
    paths = {(m, r.path) for r in graph_api.router.routes for m in getattr(r, "methods", ())}
    assert ("GET", "/admin/read-model") in paths
    assert ("POST", "/admin/read-model/rebuild") in paths
    assert ("GET", "/terms/search") in paths


@pytest.mark.asyncio
async def test_only_the_platform_admin_reads_or_rebuilds_the_read_model(team, service):
    jobs = RecordingJobs()
    app = make_app(service, jobs)
    for user in ("owner", "admin", "member", "viewer", "stranger"):
        async with client(app, user) as http:
            assert (await http.get(BASE)).status_code == 403, user
            assert (await http.post(f"{BASE}/rebuild", json={})).status_code == 403, user
    assert jobs.started == []
    async with client(app, "root") as root:
        assert (await root.get(BASE)).status_code == 200
        response = await root.post(f"{BASE}/rebuild", json={"full": True})
    assert response.status_code == 202, response.text
    assert response.json() == {
        "run_id": "run-1",
        "job": "graph_read_model_rebuild",
        "inline": False,
    }
    assert jobs.started == [("root", {"full": True})]


@pytest.mark.asyncio
async def test_the_status_counts_the_rows_and_lists_the_runs(team, service):
    await service.rebuild()
    async with client(make_app(service, RecordingJobs()), "root") as root:
        body = (await root.get(BASE)).json()
    assert body["jobs_available"] is True
    assert body["job"] == "graph_read_model_rebuild"
    assert body["status"]["graphs"] == 1
    assert body["status"]["graphs_counted"] == 1
    assert body["status"]["last_rebuild"]["graphs"] == 1
    assert body["runs"] == [
        {
            "run_id": "run-7",
            "status": "SUCCEEDED",
            "started_at": None,
            "finished_at": None,
            "error": "",
            "full": True,
        }
    ]


@pytest.mark.asyncio
async def test_without_a_jobs_host_rebuild_runs_in_the_api(team, service):
    app = make_app(service, RecordingJobs(down=True))
    async with client(app, "root") as root:
        status = (await root.get(BASE)).json()
        response = await root.post(f"{BASE}/rebuild", json={})
        assert response.status_code == 202, response.text
        assert response.json()["inline"] is True
        assert response.json()["run_id"] is None
        for _ in range(50):
            if service.last_rebuild is not None:
                break
            await asyncio.sleep(0.02)
    assert status["jobs_available"] is False
    assert service.last_rebuild is not None
    assert (await service.catalog.get_graph(SALES)) is not None
