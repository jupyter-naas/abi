"""The ``/vectors`` routes over a real IAM (``NexusIam``) and a kernel ``VectorStoreService``
wired to it (an in-memory Qdrant).

The world: ``ws-1`` and ``ws-2`` of ``org-1``. ``kb_one`` is placed in ws-1 (made from
the workspace: the collection records its embedding model in the store, and its vectors
record it too, as provenance), ``kb_two`` in ws-2;
``shared`` and ``secret`` are the platform's, read-only, and each workspace's offer gives
them (#1935; IAM's part of the given statement stands here as a platform grant of both).
ws-1's offer closes ``secret`` and, to no effect, its own ``kb_one``. ``member`` is a
member of both workspaces; ``root`` the platform admin, who
alone reaches Platform Settings' routes (``/admin/collections``).

``chat_conv-a`` is the file index of ``member``'s conversation ``conv-a`` in ws-1, and
``chat_gone`` the index of a conversation that no longer exists, also placed in ws-1:
conversations are personal, so only their owner (and the platform admin) sees them.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import get_current_user_required
from naas_abi.apps.nexus.apps.api.app.core import database
from naas_abi.apps.nexus.apps.api.app.models import ConversationModel
from naas_abi.apps.nexus.apps.api.app.services.iam.bootstrap import shared_repo_grants
from naas_abi.apps.nexus.apps.api.app.services.iam.names import nexus_resource
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer
from naas_abi.apps.nexus.apps.api.app.services.vectors import access
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.primary import (
    vectors__primary_adapter__FastAPI as vectors_api,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.primary.vectors__primary_adapter__dependencies import (  # noqa: E501
    get_vectors_service,
    get_workspace_names,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.query_instructions import (
    RETRIEVAL_TASK,
    query_text,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.service import VectorsService
from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import (
    EmbeddingModel,
    QueryInstruction,
    RegistryEmbeddingModel,
)
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.names import resource_name
from naas_abi_core.services.vector_store.adapters.QdrantInMemoryAdapter import (
    QdrantInMemoryAdapter,
)
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService
from qdrant_client.models import PointStruct
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

WS = "ws-1"
# The conversation index of member's conversation, and one whose conversation is gone.
INDEX = "chat_conv-a"
ORPHAN = "chat_gone"
CONVERSATIONS = {"conv-a": "member"}
# How access.py reads the owners of conversations (the world fixture replaces it).
READ_OWNERS = access._conversation_owners
OTHER = "ws-2"
SHARED = ("shared", "secret")
# What a text embeds to, as the collection's model would (``hash-v1`` here).
TEXTS = {"north": [1.0, 0.0, 0.0], "east": [0.0, 1.0, 0.0]}
EMBEDDED: list[tuple[str, EmbeddingModel]] = []
# The model registry's embedding models: two of the collections' dimension (3), one of
# another, one that says none.
REGISTRY = [
    RegistryEmbeddingModel("acme-embed-small", "Acme small", "acme", 3),
    RegistryEmbeddingModel("hash-v1", "Hash", "local", 3, default=True),
    RegistryEmbeddingModel("acme-embed-large", "Acme large", "acme", 1024),
    RegistryEmbeddingModel("acme-embed-any", "Acme any", "acme", None),
]
# How the registry says a model expects a query (``query_template``); none declared here.
INSTRUCTIONS: dict[str, QueryInstruction] = {}


def _embed(text: str, model: EmbeddingModel) -> np.ndarray:
    EMBEDDED.append((text, model))
    return np.asarray(TEXTS[text], dtype=np.float32)


def _index_metadata(index: int) -> dict:
    """As a conversation's file index writes them (``chat_file_ingestion``)."""
    return {"embedding_model": "hash-v1", "embedding_dimension": 3, "chunk_index": index}


def _store_legacy(store: VectorStoreService, collection: str, ids, vectors, metadata, payloads):
    """Writes points as the core did before #1749: the chunk's text in a nested ``payload``
    key of the Qdrant point, beside the metadata."""
    adapter = store.adapter
    points = [
        PointStruct(
            id=adapter._point_id(vector_id),
            vector=vector.tolist(),
            payload={
                **meta,
                "payload": payload,
                "_abi_id": vector_id,
                "_abi_vector": vector.tolist(),
            },
        )
        for vector_id, vector, meta, payload in zip(ids, vectors, metadata, payloads, strict=True)
    ]
    adapter._require_initialized().upsert(collection_name=collection, points=points)


@pytest.fixture
def world(monkeypatch):
    async def offers_of(workspace_id: str):
        if workspace_id == WS:
            return [
                Offer.of(features=["vectors"], vectors=SHARED, vectors_closed=["secret", "kb_one"]),
                None,
            ]
        return [Offer.of(features=["vectors"], vectors=SHARED)]

    async def conversation_owners(conversation_ids: list[str]) -> dict[str, str]:
        return {c: CONVERSATIONS[c] for c in conversation_ids if c in CONVERSATIONS}

    monkeypatch.setattr(access, "_offers_of", offers_of)
    monkeypatch.setattr(access, "_conversation_owners", conversation_owners)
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
        given = roles.PlatformGrant(
            "nexus",
            tuple(nexus_resource("vector_collection", id=name) for name in SHARED),
            member_writes=False,
        )
        with as_service_account("engine"):
            nexus.iam.set_platform_grants([*shared_repo_grants("abi/monorepo"), shared, given])
        store = VectorStoreService(QdrantInMemoryAdapter())
        store.set_services(IEngine.Services(iam=nexus.iam))
        with as_service_account("engine"):
            # The collection's model is the store's (#1768); the others record none.
            store.ensure_collection("kb_one", 3, embedding_model="hash-v1")
            for name in ("kb_two", *SHARED):
                store.ensure_collection(name, 3)
            vectors = [
                np.array([1.0, 0.0, 0.0]),
                np.array([0.9, 0.1, 0.0]),
                np.array([0.0, 1.0, 0.0]),
                np.array([0.0, 0.9, 0.1]),
                np.array([0.0, 0.0, 1.0]),
            ]
            # c0-c2 as the file index writes them now; c3-c4 as it wrote them before.
            store.add_documents(
                "kb_one",
                [f"c{i}" for i in range(3)],
                vectors[:3],
                metadata=[{**_index_metadata(i), "text": f"chunk {i}"} for i in range(3)],
            )
            _store_legacy(
                store,
                "kb_one",
                ["c3", "c4"],
                vectors[3:],
                [_index_metadata(i) for i in (3, 4)],
                [{"text": f"chunk {i}"} for i in (3, 4)],
            )
            store.add_documents("kb_two", ["t0"], [np.array([1.0, 0.0, 0.0])])
            store.add_documents(
                "shared", ["s0", "s1"], [np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])]
            )
            store.add_documents("secret", ["x0"], [np.array([1.0, 0.0, 0.0])])
            for name in (INDEX, ORPHAN):
                store.ensure_collection(name, 3, embedding_model="hash-v1")
                store.add_documents(
                    name,
                    ["p0"],
                    [np.array([1.0, 0.0, 0.0])],
                    metadata=[{**_index_metadata(0), "user_id": "member", "text": "private"}],
                )
        with as_service_account("api"):
            for name, container in (
                ("kb_one", ws1),
                ("kb_two", ws2),
                (INDEX, ws1),
                (ORPHAN, ws1),
            ):
                nexus.iam.put_placement("vector_store", name, container)
                nexus.iam.put_placement("vector_store", f"{name}/*", container)
        yield SimpleNamespace(nexus=nexus, store=store, ws1=ws1)


def nexus_db(tmp_path) -> Callable[[], AbstractAsyncContextManager[AsyncSession]]:
    """A Nexus database (a SQLite file) with the conversations of ``CONVERSATIONS``: a
    factory of sessions, each on an engine of the loop it is opened on."""
    url = f"sqlite+aiosqlite:///{tmp_path / 'nexus.db'}"

    @asynccontextmanager
    async def session() -> AsyncIterator[AsyncSession]:
        engine = create_async_engine(url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                yield db
        finally:
            await engine.dispose()

    async def seed() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.run_sync(ConversationModel.__table__.create)
        await engine.dispose()
        async with session() as db:
            db.add_all(
                ConversationModel(id=conversation, workspace_id=WS, user_id=owner, title="T")
                for conversation, owner in CONVERSATIONS.items()
            )
            await db.commit()

    asyncio.run(seed())
    return session


def _http(world, user: str) -> TestClient:
    app = FastAPI()

    @app.middleware("http")
    async def identity(request, call_next):  # as RequestIdentityMiddleware does
        with use_call_context(NexusIam.context(user)):
            return await call_next(request)

    app.include_router(vectors_api.router, prefix="/vectors")
    app.dependency_overrides[get_current_user_required] = lambda: SimpleNamespace(id=user)
    app.dependency_overrides[get_vectors_service] = lambda: VectorsService(
        world.store,
        _embed,
        catalog=lambda: list(REGISTRY),
        instructions=INSTRUCTIONS.get,
    )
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
    # kb_one is ws-1's (its closure does nothing); secret is closed; kb_two is ws-2's.
    # INDEX is the index of member's own conversation; ORPHAN's conversation is gone.
    assert set(listed) == {"kb_one", "shared", INDEX}
    assert listed["kb_one"] == {
        "name": "kb_one",
        "dimension": 3,
        "distance": listed["kb_one"]["distance"],
        "vectors": 5,
        "workspace_id": WS,
        "embedding_model": "hash-v1",
        "text_search": True,
        "keyword_search": True,
    }
    assert listed["kb_one"]["distance"]
    assert (listed["shared"]["workspace_id"], listed["shared"]["vectors"]) == (None, 2)

    # The same person in ws-2: its own collection, and every shared one it does not close.
    assert set(_listed(http, OTHER)) == {"kb_two", "shared", "secret"}


def test_a_viewer_lists_and_a_stranger_reads_nothing(world) -> None:
    assert set(_listed(_http(world, "viewer"), WS)) == {"kb_one", "shared"}
    stranger = _http(world, "stranger")
    params = {"workspace_id": WS}
    assert stranger.get("/vectors/", params=params).status_code == 403
    assert stranger.get("/vectors/kb_one", params=params).status_code == 403
    assert _search(stranger, "kb_one", {"vector": [1, 0, 0]}).status_code == 403


@pytest.mark.parametrize("collection", ["secret", "kb_two"])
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


def test_describe_says_the_embedding_model_the_collection_records(world) -> None:
    http = _http(world, "viewer")
    one = http.get("/vectors/kb_one", params={"workspace_id": WS}).json()
    assert (one["dimension"], one["vectors"], one["workspace_id"]) == (3, 5, WS)
    assert (one["embedding_model"], one["text_search"]) == ("hash-v1", True)
    shared = http.get("/vectors/shared", params={"workspace_id": WS}).json()
    assert (shared["embedding_model"], shared["text_search"]) == (None, False)
    # A collection the workspace is not given is not offered there, existing or not.
    missing = http.get("/vectors/nowhere", params={"workspace_id": WS})
    assert missing.status_code == 403
    assert http.get("/vectors/bad name!", params={"workspace_id": WS}).status_code == 400


def test_vectors_are_paged_with_their_metadata_vectors_on_request(world) -> None:
    http = _http(world, "viewer")
    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"workspace_id": WS, "limit": 2, **({"cursor": cursor} if cursor else {})}
        page = http.get("/vectors/kb_one/vectors", params=params).json()
        assert page["limit"] == 2 and len(page["vectors"]) <= 2
        for item in page["vectors"]:
            assert item["vector"] is None
            # A legacy point's nested payload is read back in its metadata.
            assert item["metadata"]["text"] == f"chunk {item['id'][1:]}"
            assert item["metadata"]["embedding_model"] == "hash-v1"
            assert "payload" not in item and "payload" not in item["metadata"]
            seen.append(item["id"])
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == [f"c{i}" for i in range(5)] and pages >= 3

    full = http.get(
        "/vectors/kb_one/vectors",
        params={"workspace_id": WS, "limit": 5, "include_vectors": True},
    ).json()
    assert all(len(item["vector"]) == 3 for item in full["vectors"])
    too_many = http.get("/vectors/kb_one/vectors", params={"workspace_id": WS, "limit": 501})
    assert too_many.status_code == 422


# -- search -----------------------------------------------------------------------------


def test_search_by_vector(world) -> None:
    http = _http(world, "viewer")
    answer = _search(http, "kb_one", {"vector": [1, 0, 0], "k": 2})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["mode"] == "vector"
    assert [hit["id"] for hit in body["hits"]] == ["c0", "c1"]
    assert body["hits"][0]["metadata"] == {**_index_metadata(0), "text": "chunk 0"}
    assert "payload" not in body["hits"][0]
    assert body["hits"][0]["vector"] is None
    wrong = _search(http, "kb_one", {"vector": [1, 0]})
    assert wrong.status_code == 400 and "3" in wrong.json()["detail"]


def test_search_by_id_is_more_like_this_without_itself(world) -> None:
    http = _http(world, "viewer")
    body = _search(http, "kb_one", {"id": "c2", "k": 1, "include_vectors": True}).json()
    assert body["mode"] == "id"
    assert [hit["id"] for hit in body["hits"]] == ["c3"]
    assert len(body["hits"][0]["vector"]) == 3
    assert _search(http, "kb_one", {"id": "nope"}).status_code == 404


def test_search_by_text_embeds_with_the_collection_s_model(world) -> None:
    http = _http(world, "viewer")
    body = _search(http, "kb_one", {"text": "east", "k": 2}).json()
    assert body["mode"] == "text"
    assert [hit["id"] for hit in body["hits"]] == ["c2", "c3"]
    assert EMBEDDED == [("east", EmbeddingModel("hash-v1", 3))]


def _placed_with_model(world, name: str, model: str | None, *, vectors: bool = True) -> None:
    """A collection of ws-1 that records ``model`` in the store; ``q0`` north, ``q1`` east;
    its vectors record nothing."""
    with as_service_account("engine"):
        world.store.ensure_collection(name, 3, embedding_model=model)
        if vectors:
            world.store.add_documents(
                name, ["q0", "q1"], [np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])]
            )
    with as_service_account("api"):
        world.nexus.iam.put_placement("vector_store", name, world.ws1)
        world.nexus.iam.put_placement("vector_store", f"{name}/*", world.ws1)


def _core_model(world, name: str) -> str | None:
    with as_service_account("engine"):
        return world.store.get_collection_info(name).embedding_model


def test_search_by_text_gives_a_qwen3_model_its_query_instruction(world, monkeypatch) -> None:
    monkeypatch.setattr(
        sys.modules[__name__],
        "REGISTRY",
        [*REGISTRY, RegistryEmbeddingModel("qwen3-embedding-0.6b", "Qwen3", "local", 3)],
    )
    monkeypatch.setitem(TEXTS, query_text("east", "qwen3-embedding-0.6b"), TEXTS["east"])
    _placed_with_model(world, "qwen_notes", "qwen3-embedding-0.6b")
    body = _search(_http(world, "viewer"), "qwen_notes", {"text": " east ", "k": 1}).json()
    assert [hit["id"] for hit in body["hits"]] == ["q1"]
    assert EMBEDDED == [
        (f"Instruct: {RETRIEVAL_TASK}\nQuery:east", EmbeddingModel("qwen3-embedding-0.6b", 3))
    ]


def test_search_by_text_takes_the_query_template_the_registry_declares(world, monkeypatch) -> None:
    """The registry's template wins over the name rule, for a Qwen3 model too."""
    monkeypatch.setattr(
        sys.modules[__name__],
        "REGISTRY",
        [*REGISTRY, RegistryEmbeddingModel("qwen3-embedding-0.6b", "Qwen3", "local", 3)],
    )
    monkeypatch.setitem(
        INSTRUCTIONS,
        "qwen3-embedding-0.6b",
        QueryInstruction("Instruct: {task}\nQuery:{text}", task="Find the chunk"),
    )
    monkeypatch.setitem(TEXTS, "Instruct: Find the chunk\nQuery:east", TEXTS["east"])
    _placed_with_model(world, "qwen_notes", "qwen3-embedding-0.6b")
    body = _search(_http(world, "viewer"), "qwen_notes", {"text": "east", "k": 1}).json()
    assert [hit["id"] for hit in body["hits"]] == ["q1"]
    assert EMBEDDED == [
        ("Instruct: Find the chunk\nQuery:east", EmbeddingModel("qwen3-embedding-0.6b", 3))
    ]


def test_search_by_text_needs_a_recorded_embedding_model(world) -> None:
    http = _http(world, "viewer")
    refused = _search(http, "shared", {"text": "north"})
    assert refused.status_code == 400
    assert "records no embedding model" in refused.json()["detail"]
    assert EMBEDDED == []


def test_a_search_names_exactly_one_mode(world) -> None:
    http = _http(world, "viewer")
    assert _search(http, "kb_one", {"vector": [1, 0, 0], "id": "c0"}).status_code == 422
    assert _search(http, "kb_one", {"k": 3}).status_code == 422


# -- writes -----------------------------------------------------------------------------


@pytest.mark.parametrize("user", ["member", "viewer"])
def test_members_and_viewers_change_nothing(world, user) -> None:
    http = _http(world, user)
    params = {"workspace_id": WS}
    created = http.post("/vectors/", params=params, json={"name": "notes", "dimension": 3})
    assert created.status_code == 403
    assert created.json()["detail"] == access.WRITE_REFUSED
    deleted = http.request("DELETE", "/vectors/kb_one/vectors", params=params, json={"ids": ["c0"]})
    assert deleted.status_code == 403
    assert deleted.json()["detail"] == access.WRITE_REFUSED
    assert http.delete("/vectors/kb_one", params=params).status_code == 403
    with as_service_account("engine"):
        assert world.store.get_collection_size("kb_one") == 5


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
    for taken in ("notes", "kb_two"):
        again = http.post("/vectors/", params=params, json={"name": taken, "dimension": 4})
        assert again.status_code == 409, (taken, again.text)
    bad = http.post("/vectors/", params=params, json={"name": "a/b", "dimension": 4})
    assert bad.status_code == 400


@pytest.mark.parametrize("user", ["owner", "admin"])
def test_an_owner_or_admin_deletes_vectors_of_the_workspace_s_own(world, user) -> None:
    http = _http(world, user)
    params = {"workspace_id": WS}
    answer = http.request(
        "DELETE", "/vectors/kb_one/vectors", params=params, json={"ids": ["c0", "c1"]}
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
    answer = _http(world, user).delete("/vectors/kb_one", params={"workspace_id": WS})
    assert answer.status_code == 403
    assert answer.json()["detail"] == access.DELETE_REFUSED
    with as_service_account("engine"):
        assert "kb_one" in world.store.list_collections()


def test_the_platform_admin_deletes_a_collection(world) -> None:
    root = _http(world, "root")
    answer = root.delete("/vectors/kb_one", params={"workspace_id": WS})
    assert answer.status_code == 204, answer.text
    with as_service_account("engine"):
        assert "kb_one" not in world.store.list_collections()
    assert "kb_one" not in _listed(_http(world, "member"), WS)


# -- Platform Settings › Data › Vector store (``/admin/collections``) --------------------

NAMES = {WS: "Acme", OTHER: "Demo"}


def _platform(world, user: str) -> TestClient:
    http = _http(world, user)

    async def names(workspace_ids):
        return {w: NAMES[w] for w in workspace_ids if w in NAMES}

    http.app.dependency_overrides[get_workspace_names] = lambda: names
    return http


PLATFORM_CALLS = [
    ("GET", "/vectors/admin/collections", None, 200),
    ("POST", "/vectors/admin/collections", {"name": "notes", "dimension": 3}, 201),
    ("GET", "/vectors/admin/collections/kb_two", None, 200),
    ("GET", "/vectors/admin/collections/kb_two/vectors", None, 200),
    ("POST", "/vectors/admin/collections/kb_two/search", {"vector": [1, 0, 0]}, 200),
    ("DELETE", "/vectors/admin/collections/kb_two/vectors", {"ids": ["t0"]}, 200),
    ("DELETE", "/vectors/admin/collections/kb_two", None, 204),
]


@pytest.mark.parametrize("user", ["owner", "admin", "member", "viewer", "stranger"])
def test_the_platform_routes_are_the_platform_admin_s_alone(world, user) -> None:
    http = _platform(world, user)
    for method, path, body, _ in PLATFORM_CALLS:
        answer = http.request(method, path, json=body)
        assert answer.status_code == 403, (user, method, path, answer.text)
    with as_service_account("engine"):
        assert "notes" not in world.store.list_collections()
        assert world.store.get_collection_size("kb_two") == 1


def test_the_platform_admin_reaches_every_platform_route(world) -> None:
    root = _platform(world, "root")
    for method, path, body, expected in PLATFORM_CALLS:
        answer = root.request(method, path, json=body)
        assert answer.status_code == expected, (method, path, answer.text)


def test_the_platform_lists_every_collection_with_its_workspace_s_name(world) -> None:
    answer = _platform(world, "root").get("/vectors/admin/collections")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["total"] == len(body["collections"]) == 6
    listed = {c["name"]: c for c in body["collections"]}
    # Every workspace's (conversation indexes too), and the platform's whatever an offer
    # closes.
    assert {n: (c["workspace_id"], c["workspace_name"]) for n, c in listed.items()} == {
        INDEX: (WS, "Acme"),
        ORPHAN: (WS, "Acme"),
        "kb_one": (WS, "Acme"),
        "kb_two": (OTHER, "Demo"),
        "secret": (None, None),
        "shared": (None, None),
    }
    assert (listed["kb_one"]["vectors"], listed["kb_one"]["dimension"]) == (5, 3)


def test_the_platform_reads_and_searches_a_collection_in_all_three_modes(world) -> None:
    root = _platform(world, "root")
    one = root.get("/vectors/admin/collections/kb_one").json()
    assert (one["workspace_id"], one["workspace_name"]) == (WS, "Acme")
    assert (one["embedding_model"], one["text_search"]) == ("hash-v1", True)
    assert root.get("/vectors/admin/collections/nowhere").status_code == 404
    assert root.get("/vectors/admin/collections/bad name!").status_code == 400

    page = root.get("/vectors/admin/collections/kb_one/vectors", params={"limit": 2}).json()
    assert len(page["vectors"]) == 2 and page["next_cursor"]

    def search(body: dict) -> list[str]:
        answer = root.post("/vectors/admin/collections/kb_one/search", json={**body, "k": 2})
        assert answer.status_code == 200, answer.text
        return [hit["id"] for hit in answer.json()["hits"]]

    assert search({"vector": [1, 0, 0]}) == ["c0", "c1"]
    assert search({"id": "c2"})[0] == "c3"
    assert search({"text": "east"}) == ["c2", "c3"]
    refused = root.post("/vectors/admin/collections/shared/search", json={"text": "north"})
    assert refused.status_code == 400


def test_the_platform_admin_creates_a_collection_placed_nowhere(world) -> None:
    root = _platform(world, "root")
    created = root.post(
        "/vectors/admin/collections", json={"name": "notes", "dimension": 4, "distance": "dot"}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["name"], body["dimension"], body["vectors"]) == ("notes", 4, 0)
    assert (body["workspace_id"], body["workspace_name"]) == (None, None)
    listed = {c["name"]: c for c in root.get("/vectors/admin/collections").json()["collections"]}
    assert listed["notes"]["workspace_id"] is None
    taken = root.post("/vectors/admin/collections", json={"name": "kb_two", "dimension": 4})
    assert taken.status_code == 409


def test_the_platform_admin_deletes_vectors_and_collections_anywhere(world) -> None:
    root = _platform(world, "root")
    for name, ids, left in (("kb_one", ["c0", "c1"], 3), ("shared", ["s0"], 1)):
        answer = root.request(
            "DELETE", f"/vectors/admin/collections/{name}/vectors", json={"ids": ids}
        )
        assert answer.status_code == 200, answer.text
        assert answer.json()["vectors"] == left
    assert root.delete("/vectors/admin/collections/kb_two").status_code == 204
    with as_service_account("engine"):
        assert "kb_two" not in world.store.list_collections()


# -- the embedding model of a collection (#1748) ----------------------------------------


def _set_model(http, collection: str, model: str | None, workspace: str = WS):
    return http.put(
        f"/vectors/{collection}/model",
        params={"workspace_id": workspace},
        json={"embedding_model": model},
    )


def test_the_model_is_the_one_the_collection_records_in_the_store(world) -> None:
    viewer = _http(world, "viewer")

    def model_of(name: str) -> tuple:
        body = viewer.get(f"/vectors/{name}", params={"workspace_id": WS}).json()
        assert "model_source" not in body
        return body["embedding_model"], body["text_search"]

    assert model_of("kb_one") == ("hash-v1", True)
    assert model_of("shared") == (None, False)
    # Vectors that record a model do not make it the collection's: the store's is.
    with as_service_account("engine"):
        world.store.ensure_collection("legacy", 3)
        world.store.add_documents(
            "legacy", ["l0"], [np.array([1.0, 0.0, 0.0])], metadata=[_index_metadata(0)]
        )
    with as_service_account("api"):
        world.nexus.iam.put_placement("vector_store", "legacy", world.ws1)
    assert model_of("legacy") == (None, False)
    assert _search(viewer, "legacy", {"text": "north"}).status_code == 400
    listed = _listed(viewer, WS)
    assert listed["kb_one"]["embedding_model"] == "hash-v1"
    assert all("model_source" not in c for c in listed.values())


def test_the_model_of_an_empty_collection_is_set_and_changed_through_the_store(world) -> None:
    admin = _http(world, "admin")
    params = {"workspace_id": WS}
    created = admin.post("/vectors/", params=params, json={"name": "notes", "dimension": 3})
    assert (created.json()["embedding_model"], created.json()["text_search"]) == (None, False)

    answer = _set_model(admin, "notes", "acme-embed-small")
    assert answer.status_code == 200, answer.text
    assert (answer.json()["embedding_model"], answer.json()["text_search"]) == (
        "acme-embed-small",
        True,
    )
    assert _core_model(world, "notes") == "acme-embed-small"
    # Empty, it changes and clears.
    assert _set_model(admin, "notes", "hash-v1").json()["embedding_model"] == "hash-v1"
    assert _core_model(world, "notes") == "hash-v1"
    cleared = _set_model(admin, "notes", None)
    assert (cleared.status_code, cleared.json()["embedding_model"]) == (200, None)
    assert _core_model(world, "notes") is None
    # A model that says no dimension takes the collection's.
    assert _set_model(admin, "notes", "acme-embed-any").json()["embedding_model"] == (
        "acme-embed-any"
    )


def test_the_model_of_a_filled_collection_does_not_change(world) -> None:
    admin = _http(world, "admin")
    for wanted in ("acme-embed-small", None):
        refused = _set_model(admin, "kb_one", wanted)
        assert refused.status_code == 409, refused.text
        # The store's reason: re-embed into a new collection.
        assert "Re-embed into a new collection" in refused.json()["detail"]
    assert _core_model(world, "kb_one") == "hash-v1"
    # The model it records already: nothing to change.
    same = _set_model(admin, "kb_one", "hash-v1")
    assert (same.status_code, same.json()["embedding_model"]) == (200, "hash-v1")
    # Platform Settings says the same.
    root = _platform(world, "root").put(
        "/vectors/admin/collections/kb_one/model", json={"embedding_model": None}
    )
    assert root.status_code == 409
    assert "Re-embed into a new collection" in root.json()["detail"]


def test_a_superadmin_corrects_the_wrong_model_of_a_filled_collection(world) -> None:
    root = _platform(world, "root")
    corrected = root.put(
        "/vectors/admin/collections/kb_one/model",
        json={"embedding_model": "acme-embed-any", "correct": True},
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["embedding_model"] == "acme-embed-any"
    assert _core_model(world, "kb_one") == "acme-embed-any"
    # Cleared too, when the collection should record none.
    cleared = root.put(
        "/vectors/admin/collections/kb_one/model",
        json={"embedding_model": None, "correct": True},
    )
    assert (cleared.status_code, cleared.json()["embedding_model"]) == (200, None)
    # The dimension still applies.
    wrong = root.put(
        "/vectors/admin/collections/kb_one/model",
        json={"embedding_model": "acme-embed-large", "correct": True},
    )
    assert wrong.status_code == 409
    assert _core_model(world, "kb_one") is None


def test_a_workspace_admin_does_not_correct_a_locked_model(world) -> None:
    admin = _http(world, "admin")
    refused = admin.put(
        f"/vectors/kb_one/model?workspace_id={WS}",
        json={"embedding_model": "acme-embed-any", "correct": True},
    )
    # The workspace's route has no correction: the store's lock answers.
    assert refused.status_code == 409, refused.text
    assert _core_model(world, "kb_one") == "hash-v1"


def test_a_model_of_another_dimension_is_refused_and_an_unknown_one_too(world) -> None:
    admin = _http(world, "admin")
    wrong = _set_model(admin, "kb_one", "acme-embed-large")
    assert wrong.status_code == 409
    assert "1024" in wrong.json()["detail"]
    assert _set_model(admin, "kb_one", "nowhere").status_code == 400
    assert _core_model(world, "kb_one") == "hash-v1"


@pytest.mark.parametrize("user", ["member", "viewer"])
def test_a_member_or_viewer_does_not_set_the_model(world, user) -> None:
    _placed_with_model(world, "notes", None, vectors=False)
    refused = _set_model(_http(world, user), "notes", "acme-embed-small")
    assert refused.status_code == 403
    assert refused.json()["detail"] == vectors_api.MODEL_REFUSED
    assert _core_model(world, "notes") is None


@pytest.mark.parametrize("user", ["owner", "admin"])
def test_an_owner_or_admin_sets_the_model_of_the_workspace_s_own_only(world, user) -> None:
    _placed_with_model(world, "notes", None, vectors=False)
    http = _http(world, user)
    assert _set_model(http, "notes", "acme-embed-small").status_code == 200
    assert _core_model(world, "notes") == "acme-embed-small"
    # The platform's collection is not the workspace's to set.
    refused = _set_model(http, "shared", "acme-embed-small")
    assert refused.status_code == 403
    assert refused.json()["detail"] == vectors_api.MODEL_NOT_HERE


def test_a_superadmin_sets_any_model_on_platform_settings(world) -> None:
    root = _platform(world, "root")
    created = root.post("/vectors/admin/collections", json={"name": "notes", "dimension": 3})
    assert created.status_code == 201, created.text
    answer = root.put(
        "/vectors/admin/collections/notes/model", json={"embedding_model": "acme-embed-small"}
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["embedding_model"] == "acme-embed-small"
    assert "model_source" not in answer.json()
    assert _core_model(world, "notes") == "acme-embed-small"
    for user in ("owner", "admin"):
        denied = _platform(world, user).put(
            "/vectors/admin/collections/notes/model", json={"embedding_model": None}
        )
        assert denied.status_code == 403
    assert _core_model(world, "notes") == "acme-embed-small"


def test_semantic_search_embeds_with_the_collection_s_model_and_keeps_the_min_score(
    world,
) -> None:
    viewer = _http(world, "viewer")
    body = _search(viewer, "kb_one", {"text": "east", "k": 5, "min_score": 0.9}).json()
    assert EMBEDDED == [("east", EmbeddingModel("hash-v1", 3))]
    assert [hit["id"] for hit in body["hits"]] == ["c2", "c3"]
    assert all(hit["score"] >= 0.9 for hit in body["hits"])


def test_keyword_search_over_the_text_field_with_exact_filters(world) -> None:
    viewer = _http(world, "viewer")
    body = _search(viewer, "kb_one", {"keyword": "CHUNK", "k": 10}).json()
    assert body["mode"] == "keyword"
    assert sorted(hit["id"] for hit in body["hits"]) == [f"c{i}" for i in range(5)]
    narrowed = _search(viewer, "kb_one", {"keyword": "chunk", "filters": {"chunk_index": 3}}).json()
    assert [hit["id"] for hit in narrowed["hits"]] == ["c3"]
    named = _search(viewer, "kb_one", {"keyword": "hash", "fields": ["embedding_model"]})
    assert len(named.json()["hits"]) == 5
    assert _search(viewer, "kb_one", {"keyword": "chunk", "text": "east"}).status_code == 422


def test_keyword_search_says_when_the_store_cannot(world, monkeypatch) -> None:
    monkeypatch.setattr(world.store.adapter, "supports_text_search", lambda: False)

    def refuse(*args, **kwargs):
        raise NotImplementedError

    monkeypatch.setattr(world.store.adapter, "search_text", refuse)
    viewer = _http(world, "viewer")
    assert (
        viewer.get("/vectors/kb_one", params={"workspace_id": WS}).json()["keyword_search"] is False
    )
    assert _search(viewer, "kb_one", {"keyword": "chunk"}).status_code == 501


def test_a_new_collection_takes_the_model_s_dimension_and_records_it(world) -> None:
    admin = _http(world, "admin")
    params = {"workspace_id": WS}
    created = admin.post(
        "/vectors/", params=params, json={"name": "people", "embedding_model": "hash-v1"}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["dimension"], body["embedding_model"], body["text_search"]) == (
        3,
        "hash-v1",
        True,
    )
    assert body["workspace_id"] == WS
    # Recorded by the store, with the collection.
    assert _core_model(world, "people") == "hash-v1"
    mismatch = admin.post(
        "/vectors/",
        params=params,
        json={"name": "people2", "dimension": 8, "embedding_model": "hash-v1"},
    )
    assert mismatch.status_code == 409
    # No model and no dimension: nothing to build the collection with.
    assert admin.post("/vectors/", params=params, json={"name": "x"}).status_code == 400
    # No model: a free dimension, vector and id search only.
    free = admin.post("/vectors/", params=params, json={"name": "free", "dimension": 5}).json()
    assert (free["dimension"], free["embedding_model"]) == (5, None)
    assert _core_model(world, "free") is None
    # On Platform Settings too.
    platform = _platform(world, "root").post(
        "/vectors/admin/collections", json={"name": "atlas", "embedding_model": "hash-v1"}
    )
    assert platform.status_code == 201, platform.text
    assert _core_model(world, "atlas") == "hash-v1"


def test_the_registry_s_embedding_models_default_first(world) -> None:
    answer = _http(world, "viewer").get(
        "/vectors/registry/embedding-models", params={"workspace_id": WS}
    )
    assert answer.status_code == 200, answer.text
    models = answer.json()["models"]
    assert [m["id"] for m in models] == [
        "hash-v1",
        "acme-embed-any",
        "acme-embed-large",
        "acme-embed-small",
    ]
    assert models[0] == {
        "id": "hash-v1",
        "name": "Hash",
        "provider": "local",
        "dimension": 3,
        "default": True,
    }
    stranger = _http(world, "stranger").get(
        "/vectors/registry/embedding-models", params={"workspace_id": WS}
    )
    assert stranger.status_code == 403
    assert _platform(world, "root").get("/vectors/admin/embedding-models").status_code == 200
    assert _platform(world, "admin").get("/vectors/admin/embedding-models").status_code == 403


def test_keyword_search_reaches_the_text_of_legacy_points_too(world) -> None:
    viewer = _http(world, "viewer")
    body = _search(viewer, "kb_one", {"keyword": "chunk", "fields": ["text"]}).json()
    assert sorted(hit["id"] for hit in body["hits"]) == [f"c{i}" for i in range(5)]
    by_id = {hit["id"]: hit for hit in body["hits"]}
    assert by_id["c4"]["metadata"] == {**_index_metadata(4), "text": "chunk 4"}


# -- Conversation file indexes ------------------------------------------------------------


@pytest.mark.parametrize("user", ["owner", "admin", "viewer"])
def test_a_conversation_index_is_hidden_from_who_does_not_own_the_conversation(world, user) -> None:
    http = _http(world, user)
    params = {"workspace_id": WS}
    assert INDEX not in _listed(http, WS) and ORPHAN not in _listed(http, WS)
    for name in (INDEX, ORPHAN):
        assert http.get(f"/vectors/{name}", params=params).status_code == 403
        assert http.get(f"/vectors/{name}/vectors", params=params).status_code == 403
        assert _search(http, name, {"vector": [1, 0, 0]}).status_code == 403
        assert _search(http, name, {"text": "north"}).status_code == 403
        refused = http.request(
            "DELETE", f"/vectors/{name}/vectors", params=params, json={"ids": ["p0"]}
        )
        assert refused.status_code == 403
        model = http.put(f"/vectors/{name}/model", params=params, json={"embedding_model": None})
        assert model.status_code == 403
    with as_service_account("engine"):
        assert world.store.get_collection_size(INDEX) == 1
        assert world.store.get_collection_size(ORPHAN) == 1


def test_the_owner_of_the_conversation_reads_and_searches_its_index(world) -> None:
    http = _http(world, "member")
    params = {"workspace_id": WS}
    assert http.get(f"/vectors/{INDEX}", params=params).status_code == 200
    page = http.get(f"/vectors/{INDEX}/vectors", params=params).json()
    assert [v["metadata"]["text"] for v in page["vectors"]] == ["private"]
    assert _search(http, INDEX, {"vector": [1, 0, 0]}).status_code == 200
    # Another conversation's index, without a conversation: not the member's either.
    assert ORPHAN not in _listed(http, WS)
    assert http.get(f"/vectors/{ORPHAN}", params=params).status_code == 403
    # In ws-2, the index is another workspace's.
    assert INDEX not in _listed(http, OTHER)


def test_the_platform_admin_reads_every_conversation_index(world) -> None:
    root = _http(world, "root")
    for name in (INDEX, ORPHAN):
        assert root.get(f"/vectors/{name}", params={"workspace_id": WS}).status_code == 200


def test_a_workspace_does_not_create_a_collection_with_a_conversation_index_name(
    world,
) -> None:
    answer = _http(world, "owner").post(
        "/vectors/",
        params={"workspace_id": WS},
        json={"name": "chat_mine", "embedding_model": "hash-v1"},
    )
    assert answer.status_code == 400, answer.text
    assert answer.json()["detail"] == access.CONVERSATION_INDEX
    with as_service_account("engine"):
        assert "chat_mine" not in world.store.list_collections()


def test_the_routes_read_conversation_owners_on_the_api_s_pool(
    world, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(access, "_conversation_owners", READ_OWNERS)
    monkeypatch.setattr(database, "AsyncSessionLocal", nexus_db(tmp_path))
    member = _http(world, "member")
    assert set(_listed(member, WS)) == {"kb_one", "shared", INDEX}
    assert member.get(f"/vectors/{INDEX}", params={"workspace_id": WS}).status_code == 200
    assert INDEX not in _listed(_http(world, "owner"), WS)


def test_a_collection_named_chat_alone_is_the_platform_admin_s(world) -> None:
    """``chat_`` names no conversation: an index without one, as ``chat_gone`` is."""
    with as_service_account("engine"):
        world.store.ensure_collection("chat_", 3)
    with as_service_account("api"):
        for path in ("chat_", "chat_/*"):
            world.nexus.iam.put_placement("vector_store", path, world.ws1)
    for user in ("owner", "admin", "member", "viewer"):
        http = _http(world, user)
        assert "chat_" not in _listed(http, WS), user
        assert http.get("/vectors/chat_", params={"workspace_id": WS}).status_code == 403
    root = _http(world, "root")
    assert "chat_" in _listed(root, WS)
    assert root.get("/vectors/chat_", params={"workspace_id": WS}).status_code == 200


def test_platform_settings_does_not_create_a_collection_with_a_conversation_index_name(
    world,
) -> None:
    answer = _platform(world, "root").post(
        "/vectors/admin/collections", json={"name": "chat_mine", "dimension": 3}
    )
    assert answer.status_code == 400, answer.text
    assert answer.json()["detail"] == access.CONVERSATION_INDEX
    with as_service_account("engine"):
        assert "chat_mine" not in world.store.list_collections()
