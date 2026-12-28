"""Workspace writes (#1689): owners and admins create a table from CSV, upload CSV
(append or replace) and drop a table; members and viewers read only. A namespace the
workspace doesn't use (closed in its offer) or doesn't own (shared by the deployment)
is refused. A real IAM (``NexusIam``), a kernel ``DatasetService`` over DuckLake wired
to it, and the real dataset routes."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import get_current_user_required
from naas_abi.apps.nexus.apps.api.app.services.datasets import access
from naas_abi.apps.nexus.apps.api.app.services.datasets.adapters.primary import (
    datasets__primary_adapter__FastAPI as datasets_api,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.adapters.primary.datasets__primary_adapter__dependencies import (  # noqa: E501
    get_datasets_service,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.csv_tables import MAX_CSV_BYTES
from naas_abi.apps.nexus.apps.api.app.services.datasets.service import DatasetsService
from naas_abi.apps.nexus.apps.api.app.services.iam.bootstrap import shared_repo_grants
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.dataset.adapters.secondary.DatasetSecondaryAdapterDuckLake import (
    DatasetSecondaryAdapterDuckLake,
)
from naas_abi_core.services.dataset.DatasetPort import ColumnSpec, DatasetSpec
from naas_abi_core.services.dataset.DatasetService import DatasetService

SHARED = "shared_reference"
CLOSED = "closed_ns"
WS = "ws-A"
CSV = b"id,label\n1,one\n2,two\n"
ROLES = ("owner", "admin", "member", "viewer")


@pytest.fixture
def world(tmp_path, monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    async def offers_of(workspace_id: str):
        return [Offer.of(features=["datasets"], datasets_closed=[CLOSED])]

    monkeypatch.setattr(access, "_offers_of", offers_of)
    monkeypatch.setattr(settings, "shared_dataset_namespaces", [SHARED])
    nexus = NexusIam()
    with nexus.installed():
        scope = nexus.workspace("org-A", WS)
        for role in ROLES:
            nexus.grant(role, role, scope)
        with as_service_account("engine"):
            nexus.iam.set_platform_grants(shared_repo_grants("abi/monorepo", [SHARED]))
        datasets = DatasetService(
            DatasetSecondaryAdapterDuckLake(
                catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
                data_path=str(tmp_path / "warehouse"),
                max_retries=10,
                retry_base_delay_seconds=0.01,
            )
        )
        datasets.set_services(IEngine.Services(iam=nexus.iam))
        with as_service_account("engine"):
            datasets.create(
                DatasetSpec(
                    name="codes",
                    namespace=SHARED,
                    columns=(ColumnSpec(name="v", type="string"),),
                )
            )
        yield SimpleNamespace(nexus=nexus, datasets=datasets, scope=scope)


def _http(world, user: str) -> TestClient:
    context = replace(NexusIam.context(user), container=world.scope)
    app = FastAPI()

    @app.middleware("http")
    async def identity(request, call_next):  # as RequestIdentityMiddleware does
        with use_call_context(context):
            return await call_next(request)

    app.include_router(datasets_api.router, prefix="/datasets")
    app.dependency_overrides[get_current_user_required] = lambda: SimpleNamespace(id=user)
    app.dependency_overrides[get_datasets_service] = lambda: DatasetsService(world.datasets)
    return TestClient(app)


def _create(http, namespace: str, name: str, content: bytes = CSV):
    return http.post(
        f"/datasets/{namespace}/{name}",
        params={"workspace_id": WS},
        content=content,
        headers={"content-type": "text/csv"},
    )


def _upload(http, namespace: str, name: str, content: bytes, mode: str):
    return http.post(
        f"/datasets/{namespace}/{name}/rows",
        params={"workspace_id": WS, "mode": mode},
        content=content,
        headers={"content-type": "text/csv"},
    )


def _rows(http, namespace: str, name: str) -> list[dict]:
    answer = http.get(f"/datasets/{namespace}/{name}/preview", params={"workspace_id": WS})
    assert answer.status_code == 200, answer.text
    return answer.json()["rows"]


@pytest.mark.parametrize("user", ["owner", "admin"])
def test_an_owner_or_admin_creates_uploads_and_drops(world, user) -> None:
    http = _http(world, user)
    created = _create(http, "sales", "orders")
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["namespace"], body["name"]) == ("sales", "orders")
    assert [c["name"] for c in body["columns"]] == ["id", "label"]
    assert body["rows"] == 2

    appended = _upload(http, "sales", "orders", b"id,label\n3,three\n", "append")
    assert appended.status_code == 200, appended.text
    assert sorted(r["id"] for r in _rows(http, "sales", "orders")) == ["1", "2", "3"]

    replaced = _upload(http, "sales", "orders", b"# a comment\nid,label\n9,nine\n", "replace")
    assert replaced.status_code == 200, replaced.text
    assert _rows(http, "sales", "orders") == [{"id": "9", "label": "nine"}]

    dropped = http.delete("/datasets/sales/orders", params={"workspace_id": WS})
    assert dropped.status_code == 204, dropped.text
    gone = http.get("/datasets/sales/orders", params={"workspace_id": WS})
    assert gone.status_code == 404


def test_writes_are_the_workspaces_activity_and_refusals_are_not(world, workspace_activity) -> None:
    owner = _http(world, "owner")
    _create(owner, "sales", "orders")
    _upload(owner, "sales", "orders", b"id,label\n3,three\n", "append")
    _create(_http(world, "member"), "sales", "other")  # refused
    owner.delete("/datasets/sales/orders", params={"workspace_id": WS})
    assert [
        (e.workspace_id, e.actor_id, e.action, e.resource_type, e.resource_id, e.summary)
        for e in workspace_activity.entries
    ] == [
        (WS, "owner", "created", "dataset", "sales/orders", "From CSV"),
        (WS, "owner", "updated", "dataset", "sales/orders", "Rows added from CSV"),
        (WS, "owner", "deleted", "dataset", "sales/orders", ""),
    ]


@pytest.mark.parametrize("user", ["member", "viewer"])
def test_a_member_or_viewer_may_not_write(world, user) -> None:
    _create(_http(world, "owner"), "sales", "orders")
    http = _http(world, user)
    for answer in (
        _create(http, "sales", "other"),
        _upload(http, "sales", "orders", b"id,label\n3,three\n", "append"),
        http.delete("/datasets/sales/orders", params={"workspace_id": WS}),
    ):
        assert answer.status_code == 403, answer.text
        assert answer.json()["detail"] == access.WRITE_REFUSED
    # They still read it, unchanged.
    assert len(_rows(http, "sales", "orders")) == 2


def test_a_namespace_closed_in_the_offer_is_refused(world) -> None:
    refused = _create(_http(world, "owner"), CLOSED, "t")
    assert refused.status_code == 403
    assert refused.json()["detail"] == access.NOT_OFFERED


def test_a_namespace_the_deployment_shares_stays_read_only(world) -> None:
    http = _http(world, "admin")
    assert _rows(http, SHARED, "codes") == []
    for answer in (
        _upload(http, SHARED, "codes", b"v\nx\n", "append"),
        http.delete(f"/datasets/{SHARED}/codes", params={"workspace_id": WS}),
    ):
        assert answer.status_code == 403, answer.text
        assert answer.json()["detail"] == datasets_api.READ_ONLY


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "CSV needs a header row"),
        (b"a,a\n1,2\n", "duplicate CSV columns"),
        (b"a,b\n1\n", "line 2 has 1 cells for 2 columns"),
        (b"my col\n1\n", "Column 'my col' must start with a letter"),
        (b"\xff\xfe", "CSV must be UTF-8 text"),
    ],
)
def test_a_bad_csv_is_a_400_with_the_reason(world, content, message) -> None:
    answer = _create(_http(world, "owner"), "sales", "bad", content)
    assert answer.status_code == 400, answer.text
    assert message in answer.json()["detail"]
    # No half-made table (nor namespace: a namespace that does not exist is no one's).
    with as_service_account("engine"):
        assert world.datasets.list(namespace="sales") == []


def test_an_upload_converts_to_the_column_types_or_says_which_line(world) -> None:
    with use_call_context(replace(NexusIam.context("owner"), container=world.scope)):
        world.datasets.create(
            DatasetSpec(
                name="typed",
                namespace="sales",
                columns=(
                    ColumnSpec(name="n", type="integer"),
                    ColumnSpec(name="ok", type="boolean"),
                ),
            )
        )
    http = _http(world, "owner")
    assert _upload(http, "sales", "typed", b"n,ok\n1,yes\n2,\n", "append").status_code == 200
    assert _rows(http, "sales", "typed") == [{"n": 1, "ok": True}, {"n": 2, "ok": None}]
    bad = _upload(http, "sales", "typed", b"n,ok\n1,yes\nx,no\n", "append")
    assert bad.status_code == 400
    assert "line 3" in bad.json()["detail"]
    unknown = _upload(http, "sales", "typed", b"n,extra\n1,2\n", "append")
    assert unknown.status_code == 400
    assert "unknown columns: extra" in unknown.json()["detail"]


def test_a_create_over_an_existing_table_is_a_conflict(world) -> None:
    http = _http(world, "owner")
    assert _create(http, "sales", "orders").status_code == 201
    again = _create(http, "sales", "orders")
    assert again.status_code == 409
    assert "already exists" in again.json()["detail"]


def test_an_unknown_table_is_a_404(world) -> None:
    http = _http(world, "owner")
    assert _create(http, "sales", "orders").status_code == 201  # the workspace's own
    assert http.delete("/datasets/sales/nope", params={"workspace_id": WS}).status_code == 404
    assert _upload(http, "sales", "nope", CSV, "replace").status_code == 404


def test_a_csv_past_the_limit_is_refused(world) -> None:
    big = b"a\n" + b"x\n" * (MAX_CSV_BYTES // 2 + 1)
    answer = _create(_http(world, "owner"), "sales", "big", big)
    assert answer.status_code == 413
