from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import get_current_user_required
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.datasets.adapters.primary import (
    datasets__primary_adapter__FastAPI as datasets_api,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.adapters.primary.datasets__primary_adapter__dependencies import (  # noqa: E501
    get_datasets_service,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.service import DatasetsService
from naas_abi.apps.nexus.apps.api.app.services.iam.bootstrap import shared_repo_grants
from naas_abi.apps.nexus.apps.api.app.services.iam.names import nexus_resource
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.dataset.DatasetFactory import DatasetFactory
from naas_abi_core.services.dataset.DatasetPort import ColumnSpec, DatasetSpec


def share(monkeypatch, nexus: NexusIam, namespaces=("clockify", "hr")) -> None:
    """The deployment shares ``namespaces`` (``shared_dataset_namespaces``): every
    workspace reads them, as these tests' warehouse is read. A namespace no one shares,
    places in the workspace or gives it is read nowhere (``given_test.py``)."""
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    monkeypatch.setattr(settings, "shared_dataset_namespaces", list(namespaces))
    with as_service_account("engine"):
        nexus.iam.set_platform_grants(shared_repo_grants("abi/monorepo", list(namespaces)))


@pytest.fixture(autouse=True)
def shared(request, monkeypatch) -> None:
    if "team" in request.fixturenames:
        share(monkeypatch, request.getfixturevalue("team"))


def _client(tmp_path, user: str = "member") -> TestClient:
    warehouse = DatasetFactory.DatasetServiceDuckLake(
        f"sqlite:{tmp_path / 'datasets.sqlite'}", str(tmp_path / "warehouse")
    )
    warehouse.create(
        DatasetSpec(
            name="hours",
            namespace="clockify",
            columns=(
                ColumnSpec(name="person", type="string"),
                ColumnSpec(name="hours", type="double"),
            ),
        )
    )
    warehouse.write(
        "hours",
        [{"person": "maxime", "hours": 2.5}],
        namespace="clockify",
    )
    service = DatasetsService(warehouse)

    app = FastAPI()
    app.include_router(datasets_api.router, prefix="/datasets")
    app.dependency_overrides[get_current_user_required] = lambda: SimpleNamespace(id=user)
    app.dependency_overrides[get_datasets_service] = lambda: service
    return TestClient(app)


def test_list_describe_preview_query(tmp_path, team) -> None:
    client = _client(tmp_path)

    listed = client.get("/datasets/", params={"workspace_id": "ws-1"})
    assert listed.status_code == 200
    payload = listed.json()
    assert payload["total"] == 1
    assert payload["datasets"][0]["name"] == "hours"
    assert payload["datasets"][0]["namespace"] == "clockify"

    described = client.get(
        "/datasets/clockify/hours",
        params={"workspace_id": "ws-1"},
    )
    assert described.status_code == 200
    assert described.json()["columns"][0]["name"] == "person"

    preview = client.get(
        "/datasets/clockify/hours/preview",
        params={"workspace_id": "ws-1", "limit": 10},
    )
    assert preview.status_code == 200
    assert preview.json()["rows"][0]["person"] == "maxime"

    queried = client.post(
        "/datasets/clockify/query",
        json={
            "workspace_id": "ws-1",
            "sql": "SELECT SUM(hours) AS total FROM hours",
            "limit": 10,
        },
    )
    assert queried.status_code == 200
    assert queried.json()["rows"][0]["total"] == 2.5


def test_query_rejects_write(tmp_path, team) -> None:
    client = _client(tmp_path)
    response = client.post(
        "/datasets/clockify/query",
        json={"workspace_id": "ws-1", "sql": "DELETE FROM hours"},
    )
    assert response.status_code == 400


def test_missing_dataset(tmp_path, team) -> None:
    client = _client(tmp_path)
    response = client.get(
        "/datasets/clockify/missing",
        params={"workspace_id": "ws-1"},
    )
    assert response.status_code == 404


QUERY = {"workspace_id": "ws-1", "sql": "SELECT SUM(hours) AS total FROM hours"}


def test_a_viewer_reads_every_dataset_route(tmp_path, team) -> None:
    client = _client(tmp_path, "viewer")
    params = {"workspace_id": "ws-1"}

    assert client.get("/datasets/", params=params).status_code == 200
    assert client.get("/datasets/clockify/hours", params=params).status_code == 200
    assert client.get("/datasets/clockify/hours/preview", params=params).status_code == 200
    assert client.get("/datasets/clockify/hours/history", params=params).status_code == 200
    assert client.post("/datasets/clockify/query", json=QUERY).json()["rows"][0]["total"] == 2.5


@pytest.mark.parametrize("user", ["stranger"])
def test_a_stranger_reads_nothing(tmp_path, team, user: str) -> None:
    client = _client(tmp_path, user)
    params = {"workspace_id": "ws-1"}

    assert client.get("/datasets/", params=params).status_code == 403
    assert client.get("/datasets/clockify/hours", params=params).status_code == 403
    assert client.get("/datasets/clockify/hours/preview", params=params).status_code == 403
    assert client.get("/datasets/clockify/hours/history", params=params).status_code == 403
    assert client.post("/datasets/clockify/query", json=QUERY).status_code == 403


def test_the_workspace_of_a_query_is_the_one_asked_of_iam(tmp_path, team) -> None:
    client = _client(tmp_path, "member")

    # The workspace sits in the body: a member of ws-1 asking as ws-2 is refused.
    assert (
        client.post("/datasets/clockify/query", json={**QUERY, "workspace_id": "ws-2"}).status_code
        == 403
    )


def test_a_role_without_the_datasets_feature_is_refused(tmp_path, monkeypatch) -> None:
    everything = list(KNOWN_FEATURE_KEYS)
    flags = FeatureFlagsConfig(
        enabled_features=everything,
        role_baseline={
            "owner": everything,
            "admin": everything,
            "member": everything,
            "viewer": ["chat"],
        },
    )
    nexus = NexusIam(flags)
    scope = nexus.workspace("org-1", "ws-1")
    nexus.grant("viewer", "viewer", scope)
    nexus.grant("member", "member", scope)
    with nexus.installed():
        share(monkeypatch, nexus)
        params = {"workspace_id": "ws-1"}
        denied = _client(tmp_path / "a", "viewer")
        assert denied.get("/datasets/", params=params).status_code == 403
        assert denied.post("/datasets/clockify/query", json=QUERY).status_code == 403
        allowed = _client(tmp_path / "b", "member")
        assert allowed.get("/datasets/", params=params).status_code == 200


def _second_namespace(tmp_path, user: str) -> TestClient:
    client = _client(tmp_path, user)
    service = client.app.dependency_overrides[get_datasets_service]()
    warehouse = service._dataset
    warehouse.create(
        DatasetSpec(
            name="secrets",
            namespace="hr",
            columns=(ColumnSpec(name="who", type="string"),),
        )
    )
    return client


def test_a_policy_on_a_namespace_hides_it_from_list_and_query(tmp_path, team) -> None:
    team.deny(
        "member",
        ["nexus:*"],
        [nexus_resource("dataset", id="hr"), nexus_resource("dataset", id=["hr"]) + "/*"],
        team.workspace("org-1", "ws-1"),
    )
    client = _second_namespace(tmp_path, "member")
    params = {"workspace_id": "ws-1"}

    listed = client.get("/datasets/", params=params).json()["datasets"]
    assert {(d["namespace"], d["name"]) for d in listed} == {("clockify", "hours")}

    hr = {"workspace_id": "ws-1", "sql": "SELECT * FROM secrets"}
    assert client.post("/datasets/hr/query", json=hr).status_code == 403
    assert client.post("/datasets/clockify/query", json=QUERY).status_code == 200
    # Another member, with no such policy, still sees both.
    other = _second_namespace(tmp_path / "other", "viewer")
    names = {d["namespace"] for d in other.get("/datasets/", params=params).json()["datasets"]}
    assert names == {"clockify", "hr"}


def test_a_query_names_no_workspace_the_caller_is_not_in(tmp_path, team) -> None:
    team.workspace("org-2", "ws-2")
    client = _client(tmp_path, "member")

    # Namespaces are platform-wide, so the workspace only carries membership:
    # a stranger to it is refused whatever namespace is asked.
    assert (
        client.post("/datasets/clockify/query", json={**QUERY, "workspace_id": "ws-2"}).status_code
        == 403
    )
    assert client.get("/datasets/", params={"workspace_id": "ws-2"}).status_code == 403


def test_a_policy_on_the_namespace_alone_hides_every_route(tmp_path, team) -> None:
    # ``dataset/hr`` with no ``/*``: what an admin writes to hide a namespace.
    team.deny(
        "member",
        ["nexus:*"],
        [nexus_resource("dataset", id="hr")],
        team.workspace("org-1", "ws-1"),
    )
    client = _second_namespace(tmp_path, "member")
    params = {"workspace_id": "ws-1"}

    listed = client.get("/datasets/", params=params).json()["datasets"]
    assert {d["namespace"] for d in listed} == {"clockify"}
    assert client.get("/datasets/hr/secrets", params=params).status_code == 403
    assert client.get("/datasets/hr/secrets/preview", params=params).status_code == 403
    hr = {"workspace_id": "ws-1", "sql": "SELECT * FROM secrets"}
    assert client.post("/datasets/hr/query", json=hr).status_code == 403
    # The other namespace is untouched.
    assert client.get("/datasets/clockify/hours", params=params).status_code == 200
    assert client.get("/datasets/clockify/hours/preview", params=params).status_code == 200


def _rows(client: TestClient, namespace: str, workspace_id: str = "ws-1"):
    return client.get(
        "/datasets/rows", params={"workspace_id": workspace_id, "namespace": namespace}
    )


def _counting(client: TestClient) -> list[tuple[str | None, str]]:
    """The count queries the warehouse runs from now on: ``(namespace, sql)``."""
    warehouse = client.app.dependency_overrides[get_datasets_service]()._dataset
    real_query = warehouse.query
    counts: list[tuple[str | None, str]] = []

    def query(sql, *args, **kwargs):
        if "COUNT(*)" in sql:
            counts.append((kwargs.get("namespace"), sql))
        return real_query(sql, *args, **kwargs)

    warehouse.query = query
    return counts


def test_rows_counts_each_table_of_a_namespace(tmp_path, team) -> None:
    client = _second_namespace(tmp_path, "member")

    assert _rows(client, "clockify").json() == {"namespace": "clockify", "rows": {"hours": 1}}
    assert _rows(client, "hr").json() == {"namespace": "hr", "rows": {"secrets": 0}}


def test_the_list_answers_without_counting(tmp_path, team) -> None:
    client = _second_namespace(tmp_path, "member")
    counts = _counting(client)

    listed = client.get("/datasets/", params={"workspace_id": "ws-1"}).json()["datasets"]

    assert [d["rows"] for d in listed] == [None, None]
    assert counts == []


def test_rows_are_counted_once_until_the_namespace_changes(tmp_path, team) -> None:
    client = _client(tmp_path, "member")
    counts = _counting(client)

    assert _rows(client, "clockify").json()["rows"] == {"hours": 1}
    assert _rows(client, "clockify").json()["rows"] == {"hours": 1}
    assert len(counts) == 1

    warehouse = client.app.dependency_overrides[get_datasets_service]()._dataset
    warehouse.write("hours", [{"person": "ana", "hours": 1.0}], namespace="clockify")

    assert _rows(client, "clockify").json()["rows"] == {"hours": 2}
    assert len(counts) == 2


def test_rows_count_only_what_the_caller_may_list(tmp_path, team) -> None:
    team.deny(
        "member",
        ["nexus:*"],
        [nexus_resource("dataset", id="hr")],
        team.workspace("org-1", "ws-1"),
    )
    client = _second_namespace(tmp_path, "member")
    counts = _counting(client)

    assert _rows(client, "hr").json() == {"namespace": "hr", "rows": {}}
    assert counts == []  # the hidden namespace is never read


def test_the_list_reads_stats_only_for_what_the_caller_may_list(tmp_path, team) -> None:
    team.deny(
        "member",
        ["nexus:*"],
        [nexus_resource("dataset", id="hr")],
        team.workspace("org-1", "ws-1"),
    )
    client = _second_namespace(tmp_path, "member")
    warehouse = client.app.dependency_overrides[get_datasets_service]()._dataset
    real_stats = warehouse.stats
    asked: list[str | None] = []

    def stats(*, namespace=None):
        asked.append(namespace)
        return real_stats(namespace=namespace)

    warehouse.stats = stats

    listed = client.get("/datasets/", params={"workspace_id": "ws-1"}).json()["datasets"]

    assert {d["namespace"] for d in listed} == {"clockify"}
    assert asked == ["clockify"]


def test_rows_refuse_a_stranger(tmp_path, team) -> None:
    client = _client(tmp_path, "stranger")
    counts = _counting(client)

    assert _rows(client, "clockify").status_code == 403
    assert counts == []


def test_a_failing_count_leaves_the_rows_out(tmp_path, team) -> None:
    client = _second_namespace(tmp_path, "member")
    warehouse = client.app.dependency_overrides[get_datasets_service]()._dataset
    real_query = warehouse.query

    def failing_query(sql, *args, **kwargs):
        if "COUNT(*)" in sql and kwargs.get("namespace") == "hr":
            raise RuntimeError("count failed")
        return real_query(sql, *args, **kwargs)

    warehouse.query = failing_query

    assert _rows(client, "hr").json()["rows"] == {}
    assert _rows(client, "clockify").json()["rows"] == {"hours": 1}


def test_a_failing_count_service_still_answers(tmp_path, team) -> None:
    client = _client(tmp_path, "member")
    service = client.app.dependency_overrides[get_datasets_service]()

    def broken(_items):
        raise RuntimeError("no counts")

    service.row_counts = broken

    response = _rows(client, "clockify")
    assert response.status_code == 200
    assert response.json()["rows"] == {}


def test_the_list_carries_updated_at_and_size_bytes(tmp_path, team) -> None:
    client = _client(tmp_path)
    params = {"workspace_id": "ws-1"}

    (listed,) = client.get("/datasets/", params=params).json()["datasets"]
    history = client.get("/datasets/clockify/hours/history", params=params).json()

    assert listed["size_bytes"] == 0  # one row, inlined in the catalog
    assert listed["updated_at"] == history["snapshots"][-1]["created_at"]
    assert client.get("/datasets/clockify/hours", params=params).json()["size_bytes"] == 0


def test_a_backend_without_stats_answers_the_list_with_nulls(tmp_path, team) -> None:
    client = _client(tmp_path)
    service = client.app.dependency_overrides[get_datasets_service]()

    class NoStats:
        def __getattr__(self, name):
            return getattr(service._dataset, name)

        def stats(self, *, namespace=None):
            raise NotImplementedError

        def history(self, name, *, namespace="default"):
            raise NotImplementedError

    client.app.dependency_overrides[get_datasets_service] = lambda: DatasetsService(
        NoStats()  # type: ignore[arg-type]
    )
    params = {"workspace_id": "ws-1"}

    listed = client.get("/datasets/", params=params)
    assert listed.status_code == 200
    (item,) = listed.json()["datasets"]
    assert (item["name"], item["updated_at"], item["size_bytes"]) == ("hours", None, None)
    assert client.get("/datasets/clockify/hours/history", params=params).status_code == 501


def test_history_lists_snapshots_to_time_travel_to(tmp_path, team) -> None:
    client = _client(tmp_path)
    service = client.app.dependency_overrides[get_datasets_service]()
    service._dataset.write("hours", [{"person": "ann", "hours": 4.0}], namespace="clockify")
    params = {"workspace_id": "ws-1"}

    snapshots = client.get("/datasets/clockify/hours/history", params=params).json()["snapshots"]

    assert [set(item) for item in snapshots] == [{"snapshot_id", "created_at"}] * 3
    first_write = snapshots[1]["snapshot_id"]
    preview = client.get(
        "/datasets/clockify/hours/preview",
        params={**params, "snapshot_id": first_write},
    ).json()
    assert [row["person"] for row in preview["rows"]] == ["maxime"]
    queried = client.post(
        "/datasets/clockify/query",
        json={**QUERY, "snapshot_id": first_write},
    ).json()
    assert queried["rows"][0]["total"] == 2.5
    assert client.get("/datasets/clockify/missing/history", params=params).status_code == 404


def test_describe_counts_the_rows_of_the_table(tmp_path, team) -> None:
    client = _client(tmp_path, "member")

    described = client.get("/datasets/clockify/hours", params={"workspace_id": "ws-1"})

    assert described.status_code == 200
    assert described.json()["rows"] == 1


def test_a_failing_count_leaves_describe_without_rows(tmp_path, team) -> None:
    client = _client(tmp_path, "member")
    service = client.app.dependency_overrides[get_datasets_service]()

    def broken(_items):
        raise RuntimeError("no counts")

    service.row_counts = broken

    described = client.get("/datasets/clockify/hours", params={"workspace_id": "ws-1"})

    assert described.status_code == 200
    assert described.json()["rows"] is None
