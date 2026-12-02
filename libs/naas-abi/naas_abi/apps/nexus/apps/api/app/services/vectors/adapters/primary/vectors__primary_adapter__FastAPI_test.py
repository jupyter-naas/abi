"""The ``/vectors`` routes over a real IAM (``NexusIam``) and a kernel ``VectorStoreService``
wired to it (an in-memory Qdrant).

The world: ``ws-1`` and ``ws-2`` of ``org-1``. ``chat_one`` is placed in ws-1 (a
conversation's index: its vectors record their embedding model), ``chat_two`` in ws-2;
``shared`` and ``secret`` are the platform's, shared by the deployment with every
workspace role, read-only. ws-1's offer closes ``secret`` and, to no effect, its own
``chat_one``. ``member`` is a member of both workspaces; ``root`` the platform admin.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import get_current_user_required
from naas_abi.apps.nexus.apps.api.app.services.iam.bootstrap import shared_repo_grants
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer
from naas_abi.apps.nexus.apps.api.app.services.vectors import access
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.primary import (
    vectors__primary_adapter__FastAPI as vectors_api,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.primary.vectors__primary_adapter__dependencies import (  # noqa: E501
    get_vectors_service,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.service import VectorsService
from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import EmbeddingModel
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.names import resource_name
from naas_abi_core.services.vector_store.adapters.QdrantInMemoryAdapter import (
    QdrantInMemoryAdapter,
)
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService

WS = "ws-1"
OTHER = "ws-2"
SHARED = ("shared", "secret")
# What a text embeds to, as the collection's model would (``hash-v1`` here).
TEXTS = {"north": [1.0, 0.0, 0.0], "east": [0.0, 1.0, 0.0]}
EMBEDDED: list[tuple[str, EmbeddingModel]] = []


def _embed(text: str, model: EmbeddingModel) -> np.ndarray:
    EMBEDDED.append((text, model))
    return np.asarray(TEXTS[text], dtype=np.float32)


def _index_metadata(index: int) -> dict:
    """As a conversation's file index writes them (``chat_file_ingestion``)."""
    return {"embedding_model": "hash-v1", "embedding_dimension": 3, "chunk_index": index}


@pytest.fixture
def world(monkeypatch):
    async def offers_of(workspace_id: str):
        if workspace_id == WS:
            return [Offer.of(features=["vectors"], vectors_closed=["secret", "chat_one"]), None]
        return [Offer.of(features=["vectors"])]

    monkeypatch.setattr(access, "_offers_of", offers_of)
    EMBEDDED.clear()
    nexus = NexusIam()
    with nexus.installed():
        ws1 = nexus.workspace("org-1", WS)
        ws2 = nexus.workspace("org-1", OTHER)
        for role in ("owner", "admin", "member", "viewer"):
            nexus.grant(role, role, ws1)
        nexus.grant("member", "member", ws2)
        nexus.user("stranger")
        nexus.platform_admin("root")
        shared = roles.PlatformGrant(
            "vector_store",
            tuple(
                resource
                for name in SHARED
                for resource in (
                    resource_name("vector_store", "collection", [name], kind="path"),
                    resource_name("vector_store", "vector", [name], kind="path") + "/*",
                )
            ),
            member_writes=False,
        )
        with as_service_account("engine"):
            nexus.iam.set_platform_grants([*shared_repo_grants("abi/monorepo"), shared])
        store = VectorStoreService(QdrantInMemoryAdapter())
        store.set_services(IEngine.Services(iam=nexus.iam))
        with as_service_account("engine"):
            for name in ("chat_one", "chat_two", *SHARED):
                store.ensure_collection(name, 3)
            store.add_documents(
                "chat_one",
                [f"c{i}" for i in range(5)],
                [
                    np.array([1.0, 0.0, 0.0]),
                    np.array([0.9, 0.1, 0.0]),
                    np.array([0.0, 1.0, 0.0]),
                    np.array([0.0, 0.9, 0.1]),
                    np.array([0.0, 0.0, 1.0]),
                ],
                metadata=[_index_metadata(i) for i in range(5)],
                payloads=[{"text": f"chunk {i}"} for i in range(5)],
            )
            store.add_documents("chat_two", ["t0"], [np.array([1.0, 0.0, 0.0])])
            store.add_documents(
                "shared", ["s0", "s1"], [np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])]
            )
            store.add_documents("secret", ["x0"], [np.array([1.0, 0.0, 0.0])])
        with as_service_account("api"):
            for name, container in (("chat_one", ws1), ("chat_two", ws2)):
                nexus.iam.put_placement("vector_store", name, container)
                nexus.iam.put_placement("vector_store", f"{name}/*", container)
        yield SimpleNamespace(nexus=nexus, store=store, ws1=ws1)


def _http(world, user: str) -> TestClient:
    app = FastAPI()

    @app.middleware("http")
    async def identity(request, call_next):  # as RequestIdentityMiddleware does
        with use_call_context(NexusIam.context(user)):
            return await call_next(request)

    app.include_router(vectors_api.router, prefix="/vectors")
    app.dependency_overrides[get_current_user_required] = lambda: SimpleNamespace(id=user)
    app.dependency_overrides[get_vectors_service] = lambda: VectorsService(world.store, _embed)
    return TestClient(app)


def _listed(http, workspace: str) -> dict[str, dict]:
    answer = http.get("/vectors/", params={"workspace_id": workspace})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["total"] == len(body["collections"])
    return {c["name"]: c for c in body["collections"]}


def _search(http, collection: str, body: dict, workspace: str = WS):
    return http.post(f"/vectors/{collection}/search", params={"workspace_id": workspace}, json=body)


# -- listing: placement and offer ------------------------------------------------------


def test_a_workspace_lists_its_own_collections_and_those_its_offer_keeps(world) -> None:
    http = _http(world, "member")
    listed = _listed(http, WS)
    # chat_one is ws-1's (its closure does nothing); secret is closed; chat_two is ws-2's.
    assert set(listed) == {"chat_one", "shared"}
    assert listed["chat_one"] == {
        "name": "chat_one",
        "dimension": 3,
        "distance": listed["chat_one"]["distance"],
        "vectors": 5,
        "workspace_id": WS,
        "embedding_model": None,
        "text_search": False,
    }
    assert listed["chat_one"]["distance"]
    assert (listed["shared"]["workspace_id"], listed["shared"]["vectors"]) == (None, 2)

    # The same person in ws-2: its own collection, and every shared one it does not close.
    assert set(_listed(http, OTHER)) == {"chat_two", "shared", "secret"}


def test_a_viewer_lists_and_a_stranger_reads_nothing(world) -> None:
    assert set(_listed(_http(world, "viewer"), WS)) == {"chat_one", "shared"}
    stranger = _http(world, "stranger")
    params = {"workspace_id": WS}
    assert stranger.get("/vectors/", params=params).status_code == 403
    assert stranger.get("/vectors/chat_one", params=params).status_code == 403
    assert _search(stranger, "chat_one", {"vector": [1, 0, 0]}).status_code == 403


@pytest.mark.parametrize("collection", ["secret", "chat_two"])
def test_a_closed_or_another_workspace_s_collection_is_refused_on_every_read(
    world, collection
) -> None:
    http = _http(world, "member")
    params = {"workspace_id": WS}
    for answer in (
        http.get(f"/vectors/{collection}", params=params),
        http.get(f"/vectors/{collection}/vectors", params=params),
        _search(http, collection, {"vector": [1, 0, 0]}),
    ):
        assert answer.status_code == 403, answer.text
        assert answer.json()["detail"] == access.NOT_OFFERED
    # Where it is offered, the same person reads it.
    assert http.get(f"/vectors/{collection}", params={"workspace_id": OTHER}).status_code == 200


# -- describe and paging --------------------------------------------------------------


def test_describe_says_the_embedding_model_its_vectors_record(world) -> None:
    http = _http(world, "viewer")
    one = http.get("/vectors/chat_one", params={"workspace_id": WS}).json()
    assert (one["dimension"], one["vectors"], one["workspace_id"]) == (3, 5, WS)
    assert (one["embedding_model"], one["text_search"]) == ("hash-v1", True)
    shared = http.get("/vectors/shared", params={"workspace_id": WS}).json()
    assert (shared["embedding_model"], shared["text_search"]) == (None, False)
    missing = http.get("/vectors/nowhere", params={"workspace_id": WS})
    assert missing.status_code == 404
    assert http.get("/vectors/bad name!", params={"workspace_id": WS}).status_code == 400


def test_vectors_are_paged_with_payload_and_metadata_vectors_on_request(world) -> None:
    http = _http(world, "viewer")
    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"workspace_id": WS, "limit": 2, **({"cursor": cursor} if cursor else {})}
        page = http.get("/vectors/chat_one/vectors", params=params).json()
        assert page["limit"] == 2 and len(page["vectors"]) <= 2
        for item in page["vectors"]:
            assert item["vector"] is None
            assert item["payload"]["text"].startswith("chunk ")
            assert item["metadata"]["embedding_model"] == "hash-v1"
            seen.append(item["id"])
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == [f"c{i}" for i in range(5)] and pages >= 3

    full = http.get(
        "/vectors/chat_one/vectors",
        params={"workspace_id": WS, "limit": 5, "include_vectors": True},
    ).json()
    assert all(len(item["vector"]) == 3 for item in full["vectors"])
    too_many = http.get("/vectors/chat_one/vectors", params={"workspace_id": WS, "limit": 501})
    assert too_many.status_code == 422


# -- search -----------------------------------------------------------------------------


def test_search_by_vector(world) -> None:
    http = _http(world, "viewer")
    answer = _search(http, "chat_one", {"vector": [1, 0, 0], "k": 2})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["mode"] == "vector"
    assert [hit["id"] for hit in body["hits"]] == ["c0", "c1"]
    assert body["hits"][0]["payload"] == {"text": "chunk 0"}
    assert body["hits"][0]["vector"] is None
    wrong = _search(http, "chat_one", {"vector": [1, 0]})
    assert wrong.status_code == 400 and "3" in wrong.json()["detail"]


def test_search_by_id_is_more_like_this_without_itself(world) -> None:
    http = _http(world, "viewer")
    body = _search(http, "chat_one", {"id": "c2", "k": 1, "include_vectors": True}).json()
    assert body["mode"] == "id"
    assert [hit["id"] for hit in body["hits"]] == ["c3"]
    assert len(body["hits"][0]["vector"]) == 3
    assert _search(http, "chat_one", {"id": "nope"}).status_code == 404


def test_search_by_text_embeds_with_the_collection_s_model(world) -> None:
    http = _http(world, "viewer")
    body = _search(http, "chat_one", {"text": "east", "k": 2}).json()
    assert body["mode"] == "text"
    assert [hit["id"] for hit in body["hits"]] == ["c2", "c3"]
    assert EMBEDDED == [("east", EmbeddingModel("hash-v1", 3))]


def test_search_by_text_needs_a_recorded_embedding_model(world) -> None:
    http = _http(world, "viewer")
    refused = _search(http, "shared", {"text": "north"})
    assert refused.status_code == 400
    assert "records no embedding model" in refused.json()["detail"]
    assert EMBEDDED == []


def test_a_search_names_exactly_one_mode(world) -> None:
    http = _http(world, "viewer")
    assert _search(http, "chat_one", {"vector": [1, 0, 0], "id": "c0"}).status_code == 422
    assert _search(http, "chat_one", {"k": 3}).status_code == 422


# -- writes -----------------------------------------------------------------------------


@pytest.mark.parametrize("user", ["member", "viewer"])
def test_members_and_viewers_change_nothing(world, user) -> None:
    http = _http(world, user)
    params = {"workspace_id": WS}
    created = http.post("/vectors/", params=params, json={"name": "notes", "dimension": 3})
    assert created.status_code == 403
    assert created.json()["detail"] == access.WRITE_REFUSED
    deleted = http.request(
        "DELETE", "/vectors/chat_one/vectors", params=params, json={"ids": ["c0"]}
    )
    assert deleted.status_code == 403
    assert deleted.json()["detail"] == access.WRITE_REFUSED
    assert http.delete("/vectors/chat_one", params=params).status_code == 403
    with as_service_account("engine"):
        assert world.store.get_collection_size("chat_one") == 5


@pytest.mark.parametrize("user", ["owner", "admin"])
def test_an_owner_or_admin_creates_a_collection_placed_in_the_workspace(world, user) -> None:
    http = _http(world, user)
    params = {"workspace_id": WS}
    created = http.post(
        "/vectors/", params=params, json={"name": "notes", "dimension": 4, "distance": "dot"}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["name"], body["dimension"], body["vectors"], body["workspace_id"]) == (
        "notes",
        4,
        0,
        WS,
    )
    # The kernel placed it in ws-1: listed there with its workspace, not in ws-2.
    assert _listed(http, WS)["notes"]["workspace_id"] == WS
    assert "notes" not in _listed(_http(world, "member"), OTHER)
    # A name taken, whether the caller sees that collection or not.
    for taken in ("notes", "chat_two"):
        again = http.post("/vectors/", params=params, json={"name": taken, "dimension": 4})
        assert again.status_code == 409, (taken, again.text)
    bad = http.post("/vectors/", params=params, json={"name": "a/b", "dimension": 4})
    assert bad.status_code == 400


@pytest.mark.parametrize("user", ["owner", "admin"])
def test_an_owner_or_admin_deletes_vectors_of_the_workspace_s_own(world, user) -> None:
    http = _http(world, user)
    params = {"workspace_id": WS}
    answer = http.request(
        "DELETE", "/vectors/chat_one/vectors", params=params, json={"ids": ["c0", "c1"]}
    )
    assert answer.status_code == 200, answer.text
    assert (answer.json()["vectors"], answer.json()["workspace_id"]) == (3, WS)
    # A shared collection stays read-only: the kernel refuses.
    shared = http.request("DELETE", "/vectors/shared/vectors", params=params, json={"ids": ["s0"]})
    assert shared.status_code == 403
    assert shared.json()["detail"] == access.READ_ONLY
    with as_service_account("engine"):
        assert world.store.get_collection_size("shared") == 2


@pytest.mark.parametrize("user", ["owner", "admin"])
def test_deleting_a_collection_is_refused_to_a_workspace_admin(world, user) -> None:
    answer = _http(world, user).delete("/vectors/chat_one", params={"workspace_id": WS})
    assert answer.status_code == 403
    assert answer.json()["detail"] == access.DELETE_REFUSED
    with as_service_account("engine"):
        assert "chat_one" in world.store.list_collections()


def test_the_platform_admin_deletes_a_collection(world) -> None:
    root = _http(world, "root")
    answer = root.delete("/vectors/chat_one", params={"workspace_id": WS})
    assert answer.status_code == 204, answer.text
    with as_service_account("engine"):
        assert "chat_one" not in world.store.list_collections()
    assert "chat_one" not in _listed(_http(world, "member"), WS)
