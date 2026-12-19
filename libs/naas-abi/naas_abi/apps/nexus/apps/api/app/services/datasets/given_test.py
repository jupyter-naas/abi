"""What a workspace uses of the datasets (#1935): its own namespaces (placed in it), the
shared ones and what its offer gives, less what it closes; nothing else, on every path
(list, describe, preview, query and the SQL a query reads), for the routes and for the
agents' tools alike.

``ws-1`` is given ``sales`` whole and ``ops/runs`` alone, and closes ``sales/secret``;
``hr`` is no one's and given to no one; ``ref`` the deployment shares. ``ws-2`` is given
nothing. ``ann`` is a member of ws-1, ``carol`` of both, ``wadmin`` ws-1's admin. A real
IAM (``NexusIam``) with the workspaces made as Nexus makes them, a kernel
``DatasetService`` over DuckLake wired to it, the real routes and tools."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import naas_abi
import pytest
import pytest_asyncio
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
from naas_abi.apps.nexus.apps.api.app.services.datasets.service import DatasetsService
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.bootstrap import shared_repo_grants
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import CONTAINER_DEFAULTS
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_of,
    with_offer,
)
from naas_abi.tools import datasets_tools
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.dataset.adapters.secondary.DatasetSecondaryAdapterDuckLake import (
    DatasetSecondaryAdapterDuckLake,
)
from naas_abi_core.services.dataset.DatasetPort import ColumnSpec, DatasetSpec
from naas_abi_core.services.dataset.DatasetService import DatasetService

OFFER = Offer.of(features=["datasets"])
SECRET = "a row no one in ws-1 reads"
TABLES = (
    ("sales", "orders"),
    ("sales", "secret"),
    ("hr", "pay"),
    ("ops", "runs"),
    ("ops", "audit"),
    ("ref", "codes"),
)


@pytest.fixture
def team(tmp_path, monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    monkeypatch.setattr(settings, "shared_dataset_namespaces", ["ref"])
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        # In no organization: "<W> access" alone bounds what each offers.
        nexus.records = {  # type: ignore[attr-defined]
            ws: nexus.grouped_workspace(None, ws, ws.title(), offer=OFFER)
            for ws in ("ws-1", "ws-2")
        }
        for person in ("ann", "carol", "wadmin", "stranger"):
            nexus.user(person)
        with as_service_account("engine"):
            nexus.iam.set_platform_grants(shared_repo_grants("abi/monorepo", ["ref"]))
        datasets = DatasetService(
            DatasetSecondaryAdapterDuckLake(
                catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
                data_path=str(tmp_path / "warehouse"),
                max_retries=10,
                retry_base_delay_seconds=0.01,
            )
        )
        datasets.set_services(IEngine.Services(iam=nexus.iam))
        spec = (ColumnSpec(name="who", type="string"), ColumnSpec(name="note", type="string"))
        with as_service_account("engine"):
            for namespace, name in TABLES:
                datasets.create(DatasetSpec(name=name, namespace=namespace, columns=spec))
                datasets.write(name, [{"who": "ann", "note": SECRET}], namespace=namespace)
        nexus.datasets = datasets  # type: ignore[attr-defined]
        _offer(nexus, "ws-1", datasets=["sales", "ops/runs"], datasets_closed=["sales/secret"])
        yield nexus
    CONTAINER_DEFAULTS.forget_grouped()


def _offer(nexus, workspace: str, **fields) -> None:
    record = nexus.records[workspace]
    with as_service_account("api"):
        policy = nexus.iam.get_policy(record.access_policy_id)
        offer = replace(offer_of(policy.document), **{k: frozenset(v) for k, v in fields.items()})
        nexus.iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document=with_offer(policy.document, offer),
        )
    AUTHZ.forget_offers()


@pytest_asyncio.fixture
async def world(team):
    w1, w2 = team.records["ws-1"].container, team.records["ws-2"].container
    await MEMBERSHIPS.grant("ann", "member", w1)
    await MEMBERSHIPS.grant("carol", "member", w1)
    await MEMBERSHIPS.grant("carol", "member", w2)
    await MEMBERSHIPS.grant("wadmin", "admin", w1)
    return team


def _http(world, user: str) -> TestClient:
    app = FastAPI()

    @app.middleware("http")
    async def identity(request, call_next):  # as RequestIdentityMiddleware does
        with use_call_context(NexusIam.context(user)):
            return await call_next(request)

    app.include_router(datasets_api.router, prefix="/datasets")
    app.dependency_overrides[get_current_user_required] = lambda: SimpleNamespace(id=user)
    app.dependency_overrides[get_datasets_service] = lambda: DatasetsService(world.datasets)
    return TestClient(app)


def _listed(http, workspace: str = "ws-1") -> set[str]:
    answer = http.get("/datasets/", params={"workspace_id": workspace})
    assert answer.status_code == 200, answer.text
    return {f"{d['namespace']}/{d['name']}" for d in answer.json()["datasets"]}


def _query(http, namespace: str, sql: str, workspace: str = "ws-1"):
    return http.post(f"/datasets/{namespace}/query", json={"workspace_id": workspace, "sql": sql})


@pytest.mark.asyncio
async def test_a_workspace_lists_what_is_given_shared_or_its_own_and_nothing_else(world):
    ann = _http(world, "ann")
    assert _listed(ann) == {"sales/orders", "ops/runs", "ref/codes"}
    params = {"workspace_id": "ws-1"}
    assert ann.get("/datasets/sales/orders", params=params).status_code == 200
    assert ann.get("/datasets/ops/runs/preview", params=params).status_code == 200
    # Not given: no one's namespace, a dataset of a namespace given one by one, a closed one.
    for path in ("/datasets/hr/pay", "/datasets/ops/audit", "/datasets/Sales/SECRET/preview"):
        refused = ann.get(path, params=params)
        assert refused.status_code == 403, (path, refused.text)
        assert SECRET not in refused.text
    # ws-2 is given nothing: carol, a member of both, sees there what is shared alone.
    assert _listed(_http(world, "carol"), "ws-2") == {"ref/codes"}
    assert _query(_http(world, "carol"), "sales", "SELECT * FROM orders", "ws-2").status_code == 403


@pytest.mark.asyncio
async def test_a_query_reads_no_namespace_or_dataset_the_workspace_is_not_given(world):
    ann = _http(world, "ann")
    assert _query(ann, "sales", "SELECT * FROM orders").status_code == 200
    joined = "SELECT o.who FROM orders o JOIN ref.codes c ON c.who = o.who"
    assert _query(ann, "sales", joined).status_code == 200
    for namespace, sql in (
        ("sales", "SELECT o.who FROM orders o JOIN hr.pay p ON p.who = o.who"),
        ("sales", "SELECT * FROM HR.pay"),
        ("sales", "SELECT * FROM secret"),
        ("ref", "SELECT * FROM ops.audit"),
        ("ops", "WITH x AS (SELECT * FROM hr.pay) SELECT * FROM x"),
        ("hr", "SELECT * FROM pay"),
    ):
        refused = _query(ann, namespace, sql)
        assert refused.status_code == 403, (namespace, sql, refused.text)
        assert SECRET not in refused.text


@pytest.mark.asyncio
async def test_a_namespace_created_from_the_workspace_is_its_own_there_only(world):
    made = _http(world, "wadmin").post(
        "/datasets/lab/runs",
        params={"workspace_id": "ws-1"},
        content=b"who,note\nann,first\n",
        headers={"content-type": "text/csv"},
    )
    assert made.status_code == 201, made.text
    placed = await access.owners().placements(["lab"])
    assert placed["lab"] == world.records["ws-1"].container
    # Its own, whatever its offer says: closing it there changes nothing.
    _offer(world, "ws-1", datasets=["sales", "ops/runs"], datasets_closed=["lab"])
    assert "lab/runs" in _listed(_http(world, "ann"))
    assert _query(_http(world, "ann"), "lab", "SELECT * FROM runs").status_code == 200
    # Never another workspace's, even to who is in both.
    carol = _http(world, "carol")
    assert "lab/runs" not in _listed(carol, "ws-2")
    assert _query(carol, "lab", "SELECT * FROM runs", "ws-2").status_code == 403
    # A table in a namespace another workspace owns is not created from ws-2.
    again = carol.post(
        "/datasets/lab/other",
        params={"workspace_id": "ws-2"},
        content=b"who\nx\n",
        headers={"content-type": "text/csv"},
    )
    assert again.status_code == 403


@pytest.mark.asyncio
async def test_a_stranger_reads_nothing(world):
    stranger = _http(world, "stranger")
    assert stranger.get("/datasets/", params={"workspace_id": "ws-1"}).status_code == 403
    assert _query(stranger, "sales", "SELECT * FROM orders").status_code == 403


@pytest.fixture
def tools(world, monkeypatch):
    monkeypatch.setattr(datasets_tools, "_service", lambda: DatasetsService(world.datasets))
    monkeypatch.setattr(datasets_tools, "check_member", lambda user_id, ws: "member")
    engine = SimpleNamespace(
        services=SimpleNamespace(dataset_available=lambda: True, dataset=world.datasets)
    )
    monkeypatch.setattr(
        naas_abi.ABIModule, "get_instance", staticmethod(lambda: SimpleNamespace(engine=engine))
    )
    context = replace(NexusIam.context("ann"), container=world.records["ws-1"].container)
    with use_call_context(context):
        yield {t.name: t for t in datasets_tools.datasets_tools()}


@pytest.mark.asyncio
async def test_the_agents_tools_use_what_the_workspace_uses(tools):
    listed = tools["list_datasets"].invoke({})
    assert {row["dataset"] for row in listed["datasets"]} == {
        "sales/orders",
        "ops/runs",
        "ref/codes",
    }
    for name in ("describe_dataset", "preview_dataset"):
        for dataset in ("hr/pay", "sales/secret", "ops/audit"):
            refused = tools[name].invoke({"dataset": dataset})
            assert "error" in refused and SECRET not in str(refused), (name, dataset)
    used = tools["query_datasets"].invoke({"sql": "SELECT who FROM orders", "namespace": "sales"})
    assert used["rows"] == [{"who": "ann"}]
    refused = tools["query_datasets"].invoke(
        {"sql": "SELECT * FROM orders JOIN hr.pay USING (who)", "namespace": "sales"}
    )
    assert "error" in refused and SECRET not in str(refused)


@pytest.mark.asyncio
async def test_the_listing_says_what_the_deployment_declares_of_its_namespaces(world, monkeypatch):
    """A namespace's label and description (``dataset_namespaces``) come with the listing,
    for the namespaces the workspace uses alone."""
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings, settings

    declared = Settings(
        dataset_namespaces=[
            {"name": "sales", "label": "Sales", "description": "Orders, by day."},
            {"name": "hr", "description": "Pay: never shown where it is not given."},
            {"name": "re*", "description": "Reference tables."},
        ]
    ).dataset_namespaces
    monkeypatch.setattr(settings, "dataset_namespaces", declared)
    answer = _http(world, "ann").get("/datasets/", params={"workspace_id": "ws-1"})
    assert answer.status_code == 200, answer.text
    said = {row["namespace"]: row for row in answer.json()["namespaces"]}
    assert said == {
        "sales": {"namespace": "sales", "label": "Sales", "description": "Orders, by day."},
        "ref": {"namespace": "ref", "label": None, "description": "Reference tables."},
    }


@pytest.mark.asyncio
async def test_a_registry_a_module_writes_describes_what_the_workspace_sees_and_no_more(
    world, monkeypatch
):
    """The registry is read as Nexus (``api``), not as the caller: ann reads no registry,
    yet sees what it says of her namespaces; the registry itself stays unlisted."""
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings, settings
    from naas_abi.apps.nexus.apps.api.app.services.datasets import namespaces

    spec = tuple(
        ColumnSpec(name=n, type="string") for n in ("graph", "namespace", "label", "description")
    )
    rows = [
        {"graph": "g1", "namespace": "sales", "label": "Sales", "description": "Orders, by day."},
        {"graph": "g2", "namespace": "hr", "label": "HR", "description": "Pay."},
    ]
    with as_service_account("engine"):
        world.datasets.create(
            DatasetSpec(name="graph_namespaces", namespace="people_registry", columns=spec)
        )
        world.datasets.write("graph_namespaces", rows, namespace="people_registry")
    monkeypatch.setattr(
        settings,
        "dataset_namespaces",
        Settings(
            dataset_namespaces=[{"name": "sales", "label": "Sales (config)"}]
        ).dataset_namespaces,
    )
    monkeypatch.setattr(
        settings,
        "dataset_namespace_registries",
        Settings(
            dataset_namespace_registries=[
                {"namespace": "people_registry", "table": "graph_namespaces"}
            ]
        ).dataset_namespace_registries,
    )
    previous = namespaces.configure_registry_reader(
        namespaces.registry_reader(lambda: world.datasets)
    )
    try:
        ann = _http(world, "ann")
        answer = ann.get("/datasets/", params={"workspace_id": "ws-1"})
        assert answer.status_code == 200, answer.text
        said = {row["namespace"]: row for row in answer.json()["namespaces"]}
        # The config's exact entry says the label first; the registry the description.
        assert said == {
            "sales": {
                "namespace": "sales",
                "label": "Sales (config)",
                "description": "Orders, by day.",
            }
        }
        assert not any(d["namespace"] == "people_registry" for d in answer.json()["datasets"])
    finally:
        namespaces.configure_registry_reader(previous)


def _create(http, namespace: str, name: str, workspace: str = "ws-1"):
    return http.post(
        f"/datasets/{namespace}/{name}",
        params={"workspace_id": workspace},
        content=b"who,note\nann,first\n",
        headers={"content-type": "text/csv"},
    )


@pytest.mark.asyncio
async def test_another_workspaces_namespace_is_never_used_even_given_or_shared(world, monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    assert _create(_http(world, "wadmin"), "lab", "runs").status_code == 201
    carol = _http(world, "carol")
    # ws-2 is given it: still ws-1's.
    _offer(world, "ws-2", datasets=["lab"])
    assert "lab/runs" not in _listed(carol, "ws-2")
    assert _query(carol, "lab", "SELECT * FROM runs", "ws-2").status_code == 403
    # The deployment shares its name: still ws-1's.
    monkeypatch.setattr(settings, "shared_dataset_namespaces", ["ref", "lab"])
    with as_service_account("engine"):
        world.iam.set_platform_grants(shared_repo_grants("abi/monorepo", ["ref", "lab"]))
    assert "lab/runs" not in _listed(carol, "ws-2")
    assert _query(carol, "lab", "SELECT * FROM runs", "ws-2").status_code == 403
    # Its own people still use it.
    assert _query(_http(world, "ann"), "lab", "SELECT * FROM runs").status_code == 200


@pytest.mark.asyncio
async def test_a_create_never_takes_a_name_declared_anothers_or_shared(world, monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings, settings
    from naas_abi.apps.nexus.apps.api.app.services.datasets.owners import (
        IamNamespaceOwners,
        _Tokens,
    )

    class Owners(IamNamespaceOwners):
        async def _known_tokens(self):
            return _Tokens.of(["ws-1", "ws-2"], ["bob"], {})

    monkeypatch.setattr(access, "_owners", Owners())
    monkeypatch.setattr(
        settings,
        "dataset_namespaces",
        Settings(dataset_namespaces=["people_{workspace}", "notes_{user}"]).dataset_namespaces,
    )
    monkeypatch.setattr(settings, "shared_dataset_namespaces", ["ref", "pub"])
    wadmin = _http(world, "wadmin")
    # ws-2's, a person's, or shared by the deployment: not created from ws-1.
    for namespace in ("people_2", "People_2", "notes_bob", "pub", "PUB"):
        refused = _create(wadmin, namespace, "x")
        assert refused.status_code == 403, (namespace, refused.text)
    placed = await access.owners().placements(["people_2", "notes_bob", "pub"])
    assert set(placed.values()) == {None}
    # Its own, declared by the template: created, and placed in ws-1.
    assert _create(wadmin, "people_1", "x").status_code == 201
    assert (await access.owners().placements(["people_1"]))["people_1"] == (
        world.records["ws-1"].container
    )


@pytest.mark.asyncio
async def test_an_own_namespace_spelled_with_capitals_is_read(world):
    assert _create(_http(world, "wadmin"), "Lab", "runs").status_code == 201
    ann = _http(world, "ann")
    params = {"workspace_id": "ws-1"}
    assert "Lab/runs" in _listed(ann)
    assert ann.get("/datasets/Lab/runs", params=params).status_code == 200
    assert ann.get("/datasets/Lab/runs/preview", params=params).status_code == 200
    assert _query(ann, "Lab", "SELECT * FROM runs").status_code == 200
    # Never through another workspace.
    assert _query(_http(world, "carol"), "Lab", "SELECT * FROM runs", "ws-2").status_code == 403
