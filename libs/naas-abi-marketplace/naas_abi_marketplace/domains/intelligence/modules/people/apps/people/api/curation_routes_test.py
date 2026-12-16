"""The curation routes: who may edit, aliases, repeats and workspace boundaries."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.api import (
    routes,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.config_loader import (
    load_config,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    curation as cur,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    export_people_from_graph as export,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    people_resolver as pr,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.curation_test import (
    _import,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.memory_people_store import (
    MemoryPeopleStore,
)

BASE = load_config()
CONFIG = {
    **BASE,
    "data": {
        **BASE["data"],
        "backend": "workspace_dataset",
        "namespace": "people_x",
        "graph": {
            **BASE["data"]["graph"],
            "include_prefixes": [],
            "include_suffixes": [],
            "supplementary_suffixes": ["/linkedin"],
        },
    },
}
PEOPLE_GRAPH = "http://ontology.naas.ai/graph/ws-a/people"
LINKEDIN_GRAPH = "http://ontology.naas.ai/graph/u1/linkedin"
TABLES = export.build_rows(_import(), CONFIG)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Any:
    repo = cur.MemoryCurationRepository()
    cur.set_repository(repo)
    writable: dict[str, frozenset[str]] = {"ws-a": frozenset({PEOPLE_GRAPH})}
    store = MemoryPeopleStore(TABLES, CONFIG)

    scope_calls: list[str] = []

    async def dataset(_config: Any, *, workspace_id: str, user_id: str) -> Any:
        # As resolve_workspace_dataset: the graphs the workspace may read.
        await pr.workspace_readable_iris(user_id, workspace_id)
        return store, (PEOPLE_GRAPH, LINKEDIN_GRAPH)

    async def scope(_user: str, workspace_id: str) -> Any:
        scope_calls.append(workspace_id)
        return SimpleNamespace(
            readable=frozenset({PEOPLE_GRAPH, LINKEDIN_GRAPH}),
            writable=writable.get(workspace_id, frozenset()),
        )

    monkeypatch.setattr(routes, "load_config", lambda _path=None: CONFIG)
    monkeypatch.setattr(routes, "resolve_workspace_dataset", dataset)
    monkeypatch.setattr(pr, "workspace_access_scope", scope)
    app = FastAPI()
    app.include_router(routes.build_router(), prefix="/api/people")
    app.dependency_overrides[routes.auth_dependency()] = lambda: SimpleNamespace(
        id="u1"
    )
    test_client = TestClient(app)
    test_client.writable = writable  # type: ignore[attr-defined]
    test_client.repo = repo  # type: ignore[attr-defined]
    test_client.scope_calls = scope_calls  # type: ignore[attr-defined]
    yield test_client
    cur.set_repository(None)


def _get(client: TestClient, path: str, ws: str = "ws-a", **params: Any) -> Any:
    return client.get(f"/api/people{path}", params={"workspace_id": ws, **params})


def _names(client: TestClient, query: str, ws: str = "ws-a") -> list[str]:
    body = _get(client, "/search", ws, q=query).json()
    return [row["full_name"] for row in body["results"]]


def test_a_curator_edits_a_label_and_everyone_in_the_workspace_sees_it(client):
    profile = _get(client, "/people/li_john_smith").json()
    assert profile["permissions"] == {"curate": True}

    response = client.put(
        "/api/people/people/li_john_smith/label",
        params={"workspace_id": "ws-a"},
        json={"label": "Johnny Lee"},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "slug": "li_john_smith",
        "label": "Johnny Lee",
        "label_edited": True,
    }
    profile = _get(client, "/people/li_john_smith").json()
    assert profile["full_name"] == "Johnny Lee"
    assert profile["profile_name"] == "John Smith"
    assert _names(client, "johnny") == ["Johnny Lee"]
    assert _names(client, "smith") == ["Johnny Lee"]


def test_without_write_access_the_label_cannot_be_edited(client):
    client.writable["ws-a"] = frozenset()
    assert _get(client, "/people/li_john_smith").json()["permissions"] == {
        "curate": False
    }
    response = client.put(
        "/api/people/people/li_john_smith/label",
        params={"workspace_id": "ws-a"},
        json={"label": "Johnny Lee"},
    )
    assert response.status_code == 403
    assert client.repo.graphs == {}


def test_writing_ones_own_linkedin_graph_is_not_curating_the_directory(client):
    client.writable["ws-a"] = frozenset({LINKEDIN_GRAPH})
    response = client.put(
        "/api/people/people/li_john_smith/label",
        params={"workspace_id": "ws-a"},
        json={"label": "Johnny Lee"},
    )
    assert response.status_code == 403


def test_a_label_that_reads_like_contact_details_is_refused(client):
    response = client.put(
        "/api/people/people/li_john_smith/label",
        params={"workspace_id": "ws-a"},
        json={"label": "John +33 6 12 34 56 78"},
    )
    assert response.status_code == 422


def test_a_merge_leaves_one_result_and_the_old_link_opens_the_person_kept(client):
    preview = _get(
        client, "/people/li_jane_doe/merge-preview", other="li_jane_doe_axa"
    ).json()
    assert preview["choices"]["label"] == ["Jane Doe", "Jane D."]

    response = client.post(
        "/api/people/people/li_jane_doe/merge",
        params={"workspace_id": "ws-a"},
        json={"other": "li_jane_doe_axa", "label": "Jane Doe-Martin"},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "slug": "li_jane_doe",
        "merged": "li_jane_doe_axa",
        "already_merged": False,
    }
    assert _names(client, "jane") == ["Jane Doe-Martin"]
    old_link = _get(client, "/people/li_jane_doe_axa").json()
    assert old_link["slug"] == "li_jane_doe"
    assert old_link["merged_from"] == ["li_jane_doe_axa"]
    connections = _get(client, "/people/li_jane_doe_axa/connections").json()
    assert connections is not None


def test_repeating_a_merge_is_safe(client):
    body = {"other": "li_jane_doe_axa"}
    first = client.post(
        "/api/people/people/li_jane_doe/merge",
        params={"workspace_id": "ws-a"},
        json=body,
    )
    assert first.status_code == 200
    activities = len(client.repo.graphs[next(iter(client.repo.graphs))])
    again = client.post(
        "/api/people/people/li_jane_doe/merge",
        params={"workspace_id": "ws-a"},
        json=body,
    )
    assert again.status_code == 200
    assert again.json()["already_merged"] is True
    # Nothing written the second time.
    assert len(client.repo.graphs[next(iter(client.repo.graphs))]) == activities
    # Nor the other way round: that is a cycle, and the merge is already made.
    reverse = client.post(
        "/api/people/people/li_jane_doe_axa/merge",
        params={"workspace_id": "ws-a"},
        json={"other": "li_jane_doe"},
    )
    assert reverse.status_code == 200 and reverse.json()["already_merged"] is True


def test_a_merge_stays_in_its_workspace(client):
    client.writable["ws-b"] = frozenset({PEOPLE_GRAPH})
    response = client.post(
        "/api/people/people/li_jane_doe/merge",
        params={"workspace_id": "ws-a"},
        json={"other": "li_jane_doe_axa"},
    )
    assert response.status_code == 200
    assert _names(client, "jane", "ws-a") == ["Jane Doe"]
    assert sorted(_names(client, "jane", "ws-b")) == ["Jane D.", "Jane Doe"]


def test_merging_needs_write_access_too(client):
    client.writable["ws-a"] = frozenset()
    response = client.post(
        "/api/people/people/li_jane_doe/merge",
        params={"workspace_id": "ws-a"},
        json={"other": "li_jane_doe_axa"},
    )
    assert response.status_code == 403
    preview = _get(client, "/people/li_jane_doe/merge-preview", other="li_jane_doe_axa")
    assert preview.status_code == 403


def test_merging_someone_who_is_not_listed_is_a_404(client):
    response = client.post(
        "/api/people/people/li_jane_doe/merge",
        params={"workspace_id": "ws-a"},
        json={"other": "nobody_here"},
    )
    assert response.status_code == 404


def test_outside_a_workspace_the_directory_is_read_only(client):
    response = client.put(
        "/api/people/people/li_john_smith/label", json={"label": "Johnny Lee"}
    )
    assert response.status_code == 403


def test_a_profile_asks_nexus_who_may_do_what_once(client):
    client.scope_calls.clear()
    profile = _get(client, "/people/li_jane_doe").json()
    assert profile["permissions"] == {"curate": True}
    assert client.scope_calls == ["ws-a"]


def test_an_iri_the_dataset_lacks_is_one_lookup_not_a_load_of_the_graphs(
    client, monkeypatch
):
    without_iri = {
        name: [{k: v for k, v in row.items() if k != "iri"} for row in rows]
        for name, rows in TABLES.items()
    }
    store = MemoryPeopleStore(without_iri, CONFIG)
    iris = {row["slug"]: row["iri"] for row in TABLES["people"]}
    lookups: list[tuple[tuple[str, ...], str]] = []

    async def dataset(_config: Any, *, workspace_id: str, user_id: str) -> Any:
        return store, (PEOPLE_GRAPH, LINKEDIN_GRAPH)

    async def find(graph_iris: tuple[str, ...], slug: str) -> str | None:
        lookups.append((graph_iris, slug))
        return iris.get(slug)

    async def load_graphs(_iris: Any) -> Any:
        raise AssertionError("the graphs must not be loaded to find one IRI")

    monkeypatch.setattr(routes, "resolve_workspace_dataset", dataset)
    monkeypatch.setattr(routes, "find_person_iri", find)
    monkeypatch.setattr(routes, "resolve_workspace_graph", load_graphs)

    response = client.post(
        "/api/people/people/li_jane_doe/merge",
        params={"workspace_id": "ws-a"},
        json={"other": "li_jane_doe_axa"},
    )
    assert response.status_code == 200, response.text
    # The user's LinkedIn graph is asked too: a connection may be only there.
    assert {graphs for graphs, _ in lookups} == {(PEOPLE_GRAPH, LINKEDIN_GRAPH)}
    assert sorted(slug for _, slug in lookups) == ["li_jane_doe", "li_jane_doe_axa"]
