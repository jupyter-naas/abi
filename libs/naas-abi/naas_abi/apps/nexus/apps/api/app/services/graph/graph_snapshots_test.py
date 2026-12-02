"""Platform Settings › Knowledge graph › Snapshots: ``/api/graph/admin/snapshots``.

Driven as each role against a real IAM (``knowledge_team``), over a real snapshot
service (embedded Oxigraph, filesystem object storage); the Orchestrations jobs
are a recording double.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import Depends, FastAPI
from naas_abi import ABIModule
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.snapshot_jobs_admin import (  # noqa: E501
    SnapshotJobsAdmin,
    get_snapshot_jobs,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.snapshots import (
    JOBS_OWNER,
    RESTORE_JOB,
    SNAPSHOT_JOB,
    SnapshotJobsUnavailable,
    SnapshotRun,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import (
    acting_as_header,
    client,
    knowledge_team,
)
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService
from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__OxigraphEmbedded import (  # noqa: E501
    TripleStoreService__SecondaryAdaptor__OxigraphEmbedded as OxigraphEmbedded,
)
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from naas_abi_core.services.triple_store_snapshot.adapters.secondary.SnapshotCodecNQuadsGzip import (  # noqa: E501
    SnapshotCodecNQuadsGzip,
)
from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotService import (
    TripleStoreSnapshotService,
)
from rdflib import Graph, Literal, URIRef

# The graph package reads the platform module's configuration when imported.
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
        graph__primary_adapter__snapshots as snapshots_api,
    )

SALES = "https://ontology.example.org/graph/sales"
BASE = "/api/graph/admin/snapshots"


class RecordingJobs:
    def __init__(self, *, down: bool = False) -> None:
        self.started: list[tuple[str, str, dict[str, Any]]] = []
        self.down = down

    async def start(self, actor_id: str, job: str, payload: dict[str, Any]) -> str:
        if self.down:
            raise SnapshotJobsUnavailable("jobs unavailable: NATS mode is off")
        self.started.append((actor_id, job, payload))
        return f"run-{len(self.started)}"

    async def recent(self, limit: int) -> list[SnapshotRun]:
        if self.down:
            raise SnapshotJobsUnavailable("runs unavailable: NATS mode is off")
        return [
            SnapshotRun(
                run_id="run-9",
                job=RESTORE_JOB,
                status="RUNNING",
                payload={"snapshot_id": "20261202T010000Z", "graph": SALES},
            )
        ]


@pytest.fixture
def service(tmp_path) -> TripleStoreSnapshotService:
    pytest.importorskip("pyoxigraph")
    store = TripleStoreService(OxigraphEmbedded(str(tmp_path / "oxigraph")))
    graph = Graph()
    graph.add((URIRef("https://example.org/deal/1"), URIRef("https://example.org/p"), Literal(1)))
    store.insert(graph, URIRef(SALES))
    storage = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "storage")))
    return TripleStoreSnapshotService(store, storage, SnapshotCodecNQuadsGzip())


def make_app(service: Any, jobs: Any) -> FastAPI:
    app = FastAPI()
    app.include_router(
        snapshots_api.router,
        prefix="/api/graph",
        dependencies=[Depends(get_current_user_required)],
    )
    app.dependency_overrides[snapshots_api.get_snapshot_service] = lambda: service
    app.dependency_overrides[get_snapshot_jobs] = lambda: jobs
    app.dependency_overrides[snapshots_api.get_snapshot_settings] = lambda: {
        "schedule": "0 0 1 * * *",
        "time_zone": "UTC",
        "retention": 7,
    }
    return acting_as_header(app)


@pytest.fixture
def team():
    with knowledge_team() as nexus:
        yield nexus


def test_the_graph_router_serves_the_snapshot_routes():
    paths = {(m, r.path) for r in graph_api.router.routes for m in getattr(r, "methods", ())}
    assert ("GET", "/admin/snapshots") in paths
    assert ("POST", "/admin/snapshots") in paths
    assert ("POST", "/admin/snapshots/{snapshot_id}/restore") in paths


@pytest.mark.asyncio
async def test_only_the_platform_admin_lists_takes_or_restores_snapshots(team, service):
    jobs = RecordingJobs()
    snapshot = service.take_snapshot()
    app = make_app(service, jobs)
    restore = {"graph": SALES, "confirm": snapshot.id}
    # Workspace owners and admins administer their workspace, not the platform.
    for user in ("owner", "admin", "member", "viewer", "stranger"):
        async with client(app, user) as http:
            assert (await http.get(BASE)).status_code == 403, user
            assert (await http.post(BASE)).status_code == 403, user
            response = await http.post(f"{BASE}/{snapshot.id}/restore", json=restore)
            assert response.status_code == 403, user
    assert jobs.started == []
    async with client(app, "root") as root:
        assert (await root.get(BASE)).status_code == 200
        assert (await root.post(BASE)).status_code == 202
        response = await root.post(f"{BASE}/{snapshot.id}/restore", json=restore)
        assert response.status_code == 202, response.text


@pytest.mark.asyncio
async def test_the_list_shows_each_snapshot_and_the_recent_runs(team, service):
    snapshot = service.take_snapshot()
    async with client(make_app(service, RecordingJobs()), "root") as root:
        body = (await root.get(BASE)).json()
    assert body["available"] is True
    assert body["supported"] is True
    assert body["jobs_available"] is True
    assert (body["schedule"], body["retention"]) == ("0 0 1 * * *", 7)
    (listed,) = body["snapshots"]
    assert listed["id"] == snapshot.id
    assert listed["status"] == "complete"
    assert listed["graph_count"] == len(snapshot.graphs)
    assert listed["size_bytes"] == snapshot.size_bytes > 0
    assert SALES in [g["iri"] for g in listed["graphs"]]
    assert body["runs"] == [
        {
            "run_id": "run-9",
            "job": RESTORE_JOB,
            "status": "RUNNING",
            "started_at": None,
            "finished_at": None,
            "error": "",
            "snapshot_id": "20261202T010000Z",
            "graph": SALES,
        }
    ]


@pytest.mark.asyncio
async def test_snapshot_now_starts_the_job_and_answers_its_run(team, service):
    jobs = RecordingJobs()
    async with client(make_app(service, jobs), "root") as root:
        response = await root.post(BASE)
    assert response.status_code == 202
    assert response.json() == {"run_id": "run-1", "job": SNAPSHOT_JOB}
    assert jobs.started == [("root", SNAPSHOT_JOB, {})]


@pytest.mark.asyncio
async def test_a_restore_names_one_graph_or_all_and_confirms_the_snapshot(team, service):
    jobs = RecordingJobs()
    snapshot = service.take_snapshot()
    url = f"{BASE}/{snapshot.id}/restore"
    async with client(make_app(service, jobs), "root") as root:
        assert (await root.post(url, json={"graph": SALES, "confirm": "yes"})).status_code == 400
        assert (await root.post(url, json={"graph": SALES})).status_code == 400
        both = {"graph": SALES, "all": True, "confirm": snapshot.id}
        assert (await root.post(url, json=both)).status_code == 422
        assert (await root.post(url, json={"confirm": snapshot.id})).status_code == 422
        unknown = {"graph": "https://example.org/graph/none", "confirm": snapshot.id}
        assert (await root.post(url, json=unknown)).status_code == 404
        missing = await root.post(
            f"{BASE}/20200101T000000Z/restore",
            json={"all": True, "confirm": "20200101T000000Z"},
        )
        assert missing.status_code == 404
        assert jobs.started == []

        one = await root.post(url, json={"graph": SALES, "confirm": snapshot.id})
        every = await root.post(url, json={"all": True, "confirm": snapshot.id})
    assert one.status_code == every.status_code == 202
    assert one.json() == {"run_id": "run-1", "job": RESTORE_JOB}
    assert jobs.started == [
        ("root", RESTORE_JOB, {"snapshot_id": snapshot.id, "confirm": snapshot.id, "graph": SALES}),
        ("root", RESTORE_JOB, {"snapshot_id": snapshot.id, "confirm": snapshot.id, "all": True}),
    ]


@pytest.mark.asyncio
async def test_an_unfinished_snapshot_is_not_restored(team, service):
    storage = service.object_storage
    storage.put_object("triple_store/snapshots/20261201T000000Z", "part.nq.gz", b"x")
    async with client(make_app(service, RecordingJobs()), "root") as root:
        response = await root.post(
            f"{BASE}/20261201T000000Z/restore",
            json={"all": True, "confirm": "20261201T000000Z"},
        )
    # No manifest: there is no such snapshot to restore.
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_a_failed_snapshot_is_not_restored(team, service):
    service.object_storage.put_object(
        "triple_store/snapshots/20261201T000000Z",
        "manifest.json",
        b'{"id": "20261201T000000Z", "status": "failed", "created_at": "", "codec": "c"}',
    )
    async with client(make_app(service, RecordingJobs()), "root") as root:
        response = await root.post(
            f"{BASE}/20261201T000000Z/restore",
            json={"all": True, "confirm": "20261201T000000Z"},
        )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_a_store_that_cannot_clear_one_graph_answers_501(team, tmp_path):
    class NoGraphs:
        supports_graph_management = False

    storage = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "s")))
    service = TripleStoreSnapshotService(
        NoGraphs(),  # type: ignore[arg-type]
        storage,
        SnapshotCodecNQuadsGzip(),
    )
    jobs = RecordingJobs()
    async with client(make_app(service, jobs), "root") as root:
        taken = await root.post(BASE)
        restored = await root.post(
            f"{BASE}/20261202T010000Z/restore",
            json={"all": True, "confirm": "20261202T010000Z"},
        )
        listed = (await root.get(BASE)).json()
    assert taken.status_code == restored.status_code == 501
    assert "named graphs" in taken.json()["detail"]
    assert listed["supported"] is False
    assert jobs.started == []


@pytest.mark.asyncio
async def test_without_a_snapshot_service_or_job_host_the_routes_say_why(team, service):
    async with client(make_app(None, RecordingJobs()), "root") as root:
        assert (await root.post(BASE)).status_code == 503
        listed = (await root.get(BASE)).json()
    assert listed["available"] is False
    async with client(make_app(service, RecordingJobs(down=True)), "root") as root:
        assert (await root.post(BASE)).status_code == 503
        listed = (await root.get(BASE)).json()
    assert listed["jobs_available"] is False


@pytest.mark.asyncio
async def test_the_jobs_admin_adapter_starts_the_kernel_jobs():
    class Admin:
        def __init__(self) -> None:
            self.triggered: list[tuple] = []

        async def trigger(self, actor_id, module_id, job, payload):
            self.triggered.append((actor_id, module_id, job, payload))
            return "r1"

        async def runs(self, *, module, limit):
            run = SimpleNamespace(
                run_id="r1",
                job=SNAPSHOT_JOB,
                status="SUCCEEDED",
                started_at="s",
                finished_at="f",
                error="",
                payload={},
                result={"snapshot_id": "x"},
            )
            other = SimpleNamespace(**{**vars(run), "job": "something_else"})
            return SimpleNamespace(runs=(run, other))

    admin = Admin()
    jobs = SnapshotJobsAdmin(admin)
    assert await jobs.start("root", SNAPSHOT_JOB, {}) == "r1"
    assert admin.triggered == [("root", JOBS_OWNER, SNAPSHOT_JOB, {})]
    assert [r.job for r in await jobs.recent(5)] == [SNAPSHOT_JOB]
