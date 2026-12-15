"""The Vectors agent's tools decide as the workspace's ``/vectors`` routes do: a
workspace shows its own collections and the platform's its offer keeps, every role
reads and searches them, owners and admins change the workspace's own, and only the
platform admin drops a collection. A conversation's file index is its owner's alone.
Real IAM, an in-memory Qdrant, the turn's call context (the routes' test world)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

import pytest
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.agent.confirmation import (
    AWAITING_CONFIRMATION,
    confirmations_granted,
    run_confirmation,
)

from naas_abi.agents.feature.context import nexus_feature_context
from naas_abi.apps.nexus.apps.api.app.core import database
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.vectors import access
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.primary.vectors__primary_adapter__FastAPI_test import (  # noqa: F401
    CONVERSATIONS,
    EMBEDDED,
    INDEX,
    ORPHAN,
    OTHER,
    READ_OWNERS,
    REGISTRY,
    WS,
    _embed,
    nexus_db,
    world,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.service import VectorsService
from naas_abi.tools import vectors_tools as tools


@pytest.fixture
def agent_world(world, monkeypatch) -> Iterator[Any]:  # noqa: F811
    def service() -> VectorsService:
        return VectorsService(world.store, _embed, catalog=lambda: list(REGISTRY))

    monkeypatch.setattr(tools, "_service", service)
    monkeypatch.setattr(tools, "run_db", lambda fn: asyncio.run(fn(object())))
    # The user confirmed each deletion (asking first: below).
    with confirmations_granted():
        yield world


@contextmanager
def _as(user: str, workspace: str = WS) -> Iterator[None]:
    context = replace(
        NexusIam.context(user), container=workspace_container("org-1", workspace)
    )
    with use_call_context(context):
        yield


def _run(_user: str, _tool: str, _workspace: str = WS, **args: Any) -> Any:
    found = {t.name: t for t in tools.vectors_tools()}
    with _as(_user, _workspace):
        return found[_tool].invoke(args)


def _core_model(state: Any, name: str) -> str | None:
    """The collection's embedding model, as the vector store records it."""
    with as_service_account("engine"):
        return state.store.get_collection_info(name).embedding_model


def _names(user: str, workspace: str = WS) -> set[str]:
    listed = _run(user, "list_vector_collections", workspace)
    return {row["name"] for row in listed["collections"]}


def test_every_role_lists_what_the_workspace_shows(agent_world) -> None:
    for user in ("owner", "admin", "viewer"):
        assert _names(user) == {"kb_one", "shared"}, user
    # The member also sees the index of their own conversation.
    assert _names("member") == {"kb_one", "shared", INDEX}
    # The member in ws-2: its own collection, and the platform's it does not close.
    assert _names("member", OTHER) == {"kb_two", "shared", "secret"}

    rows = {
        r["name"]: r for r in _run("viewer", "list_vector_collections")["collections"]
    }
    assert rows["kb_one"] == {
        "name": "kb_one",
        "vectors": 5,
        "dimension": 3,
        "distance": rows["kb_one"]["distance"],
        "placed_in": "this workspace",
        "embedding_model": "hash-v1",
        "semantic_search": True,
        "keyword_search": True,
    }
    assert (rows["shared"]["placed_in"], rows["shared"]["semantic_search"]) == (
        "platform",
        False,
    )
    assert _run("viewer", "list_vector_collections", query="SHA")["count"] == 1


def test_a_stranger_and_a_hidden_collection_are_refused(agent_world) -> None:
    refused = _run("stranger", "list_vector_collections")
    assert refused["status"] == 403
    stranger = _run("stranger", "describe_vector_collection", collection="kb_one")
    assert stranger["status"] == 403
    # ws-1 closes secret; kb_two is ws-2's: neither is ws-1's to read or search.
    for name in ("secret", "kb_two"):
        assert (
            _run("member", "describe_vector_collection", collection=name)["status"]
            == 403
        )
        hidden = _run(
            "member", "search_vector_collection", collection=name, query="north"
        )
        assert hidden["status"] == 403
    assert (
        _run("member", "describe_vector_collection", collection="nowhere")["status"]
        == 404
    )


def test_vectors_come_with_their_metadata_page_by_page(agent_world) -> None:
    first = _run("viewer", "list_collection_vectors", collection="kb_one", limit=2)
    assert first["count"] == 2 and first["next_cursor"]
    assert set(first["vectors"][0]) == {"id", "metadata"}
    assert first["vectors"][0]["metadata"]["embedding_model"] == "hash-v1"
    rest = _run(
        "viewer",
        "list_collection_vectors",
        collection="kb_one",
        limit=10,
        cursor=first["next_cursor"],
    )
    seen = [v["id"] for v in first["vectors"] + rest["vectors"]]
    assert sorted(seen) == [f"c{i}" for i in range(5)]


def test_semantic_search_embeds_with_the_collection_s_model(agent_world) -> None:
    found = _run(
        "viewer", "search_vector_collection", collection="kb_one", query="north", k=2
    )
    assert found["mode"] == "semantic"
    assert [hit["id"] for hit in found["hits"]] == ["c0", "c1"]
    assert set(found["hits"][0]) == {"id", "score", "metadata"}
    assert [(text, model.name) for text, model in EMBEDDED] == [("north", "hash-v1")]

    refused = _run(
        "viewer", "search_vector_collection", collection="shared", query="north"
    )
    assert refused["status"] == 400
    assert "records no embedding model" in refused["error"]


def test_keyword_and_similar_searches(agent_world) -> None:
    keyword = _run(
        "viewer",
        "search_vector_collection",
        collection="kb_one",
        query="chunk",
        mode="keyword",
        filters={"chunk_index": 3},
    )
    assert [hit["id"] for hit in keyword["hits"]] == ["c3"]
    named = _run(
        "viewer",
        "search_vector_collection",
        collection="kb_one",
        query="hash",
        mode="keyword",
        fields=["embedding_model"],
    )
    assert named["count"] == 5

    similar = _run(
        "viewer",
        "search_vector_collection",
        collection="kb_one",
        query="c0",
        mode="similar",
        k=1,
    )
    assert [hit["id"] for hit in similar["hits"]] == ["c1"]
    assert (
        "Unknown mode"
        in _run(
            "viewer",
            "search_vector_collection",
            collection="kb_one",
            query="x",
            mode="x",
        )["error"]
    )


def test_the_open_collection_is_the_default(agent_world) -> None:
    token = nexus_feature_context.set(
        {
            "key": "vectors",
            "resource": {"kind": "vector_collection", "id": "kb_one"},
        }
    )
    try:
        assert _run("viewer", "describe_vector_collection")["name"] == "kb_one"
    finally:
        nexus_feature_context.reset(token)
    assert (
        "No collection is open" in _run("viewer", "describe_vector_collection")["error"]
    )


@pytest.mark.parametrize("user", ["member", "viewer"])
def test_members_and_viewers_change_nothing(agent_world, user) -> None:
    created = _run(user, "create_vector_collection", name="notes", dimension=3)
    assert (created["status"], created["error"]) == (403, access.WRITE_REFUSED)
    deleted = _run(user, "delete_collection_vectors", collection="kb_one", ids=["c0"])
    assert (deleted["status"], deleted["error"]) == (403, access.WRITE_REFUSED)
    model = _run(
        user,
        "set_vector_collection_model",
        collection="kb_one",
        embedding_model="acme-embed-small",
    )
    assert model["status"] == 403
    assert "notes" not in agent_world.store.list_collections()
    assert _core_model(agent_world, "kb_one") == "hash-v1"


@pytest.mark.parametrize("user", ["owner", "admin"])
def test_owners_and_admins_change_the_workspace_s_own(agent_world, user) -> None:
    created = _run(
        user, "create_vector_collection", name="people", embedding_model="hash-v1"
    )["created"]
    assert (created["dimension"], created["embedding_model"], created["placed_in"]) == (
        3,
        "hash-v1",
        "this workspace",
    )
    assert "people" in _names(user)
    # Recorded by the vector store, with the collection.
    assert _core_model(agent_world, "people") == "hash-v1"
    taken = _run(user, "create_vector_collection", name="people", dimension=3)
    assert taken["status"] == 409

    # An empty collection's model is set, changed and cleared through the store.
    model = _run(
        user,
        "set_vector_collection_model",
        collection="people",
        embedding_model="acme-embed-small",
    )["collection"]
    assert (model["embedding_model"], model["semantic_search"]) == (
        "acme-embed-small",
        True,
    )
    assert "model_source" not in model
    assert _core_model(agent_world, "people") == "acme-embed-small"
    cleared = _run(user, "set_vector_collection_model", collection="people")
    assert cleared["collection"]["embedding_model"] is None
    assert _core_model(agent_world, "people") is None
    # A filled collection's model does not change: the store's reason comes back.
    locked = _run(
        user,
        "set_vector_collection_model",
        collection="kb_one",
        embedding_model="acme-embed-small",
    )
    assert locked["status"] == 409
    assert "Re-embed into a new collection" in locked["error"]
    assert _core_model(agent_world, "kb_one") == "hash-v1"
    wrong = _run(
        user,
        "set_vector_collection_model",
        collection="people",
        embedding_model="acme-embed-large",
    )
    assert wrong["status"] == 409
    # The platform's collection is read-only in the workspace.
    platform = _run(
        user,
        "set_vector_collection_model",
        collection="shared",
        embedding_model="acme-embed-small",
    )
    assert platform["status"] == 403

    deleted = _run(
        user, "delete_collection_vectors", collection="kb_one", ids=["c0", "c1"]
    )
    assert (deleted["deleted"], deleted["collection"]["vectors"]) == (2, 3)
    shared = _run(user, "delete_collection_vectors", collection="shared", ids=["s0"])
    assert shared["status"] == 403


@pytest.mark.parametrize("user", ["owner", "admin"])
def test_only_the_platform_admin_drops_a_collection(agent_world, user) -> None:
    refused = _run(user, "delete_vector_collection", collection="kb_one")
    assert (refused["status"], refused["error"]) == (403, access.DELETE_REFUSED)
    assert "kb_one" in agent_world.store.list_collections()


def test_the_platform_admin_drops_a_collection(agent_world) -> None:
    done = _run("root", "delete_vector_collection", collection="kb_one")
    assert done == {"deleted": "kb_one"}
    assert "kb_one" not in agent_world.store.list_collections()


def test_the_registry_s_embedding_models(agent_world) -> None:
    models = _run("viewer", "list_embedding_models")["models"]
    assert models[0]["id"] == "hash-v1" and models[0]["default"] is True
    assert {m["id"] for m in models} == {m.id for m in REGISTRY}


def test_no_vector_data_field_but_metadata_reaches_the_model(agent_world) -> None:
    """Hits and pages carry the vector's metadata alone (#1749: one notion)."""
    page = _run("viewer", "list_collection_vectors", collection="kb_one")
    hits = _run(
        "viewer", "search_vector_collection", collection="kb_one", query="north"
    )
    for row in page["vectors"] + hits["hits"]:
        assert "payload" not in row


def _turn(user: str) -> tuple[Any, Any]:
    """A chat turn of ``user``: no grant (the fixture's is not the turn's), a channel
    the chat would show its confirmations on. Its context and the store."""
    import contextvars

    from naas_abi_core.services.agent import confirmation

    store = confirmation.PendingConfirmations()
    ctx = contextvars.copy_context()

    def bind() -> None:
        confirmation._granted.set(False)
        confirmation.agent_confirmation_channel.set(
            confirmation.ConfirmationChannel(user_id=user, thread_id="t1", store=store)
        )

    ctx.run(bind)
    return ctx, store


def test_a_deletion_from_a_turn_waits_for_the_user(agent_world) -> None:
    """C3 (#908): a turn that read a page or a document cannot delete vectors or drop a
    collection by itself. A declined call deletes nothing; an approved one runs as the
    turn that asked, IAM deciding again."""
    found = {t.name: t for t in tools.vectors_tools()}

    def call(ctx: Any, user: str, name: str, **args: Any) -> Any:
        def run() -> Any:
            with _as(user):
                return found[name].invoke(args)

        return ctx.run(run)

    ctx, store = _turn("admin")
    before = _run("admin", "describe_vector_collection", collection="kb_one")
    vectors = call(
        ctx, "admin", "delete_collection_vectors", collection="kb_one", ids=["c0"]
    )
    assert vectors["status"] == AWAITING_CONFIRMATION, vectors
    assert "kb_one" in vectors["action"]
    declined = run_confirmation(
        vectors["confirmation_id"], user_id="admin", approve=False, store=store
    )
    assert declined["status"] == "declined"
    assert _run("admin", "describe_vector_collection", collection="kb_one") == before

    root, root_store = _turn("root")
    drop = call(root, "root", "delete_vector_collection", collection="kb_one")
    assert drop["status"] == AWAITING_CONFIRMATION, drop
    assert "kb_one" in _names("admin")
    done = run_confirmation(
        drop["confirmation_id"], user_id="root", approve=True, store=root_store
    )
    assert done["status"] == "done", done
    assert "kb_one" not in _names("admin")


@pytest.mark.parametrize("user", ["owner", "admin", "viewer"])
def test_a_conversation_index_is_refused_to_who_does_not_own_it(
    agent_world, user
) -> None:
    for name in (INDEX, ORPHAN):
        assert (
            _run(user, "describe_vector_collection", collection=name)["status"] == 403
        )
        assert _run(user, "list_collection_vectors", collection=name)["status"] == 403
        found = _run(user, "search_vector_collection", collection=name, query="north")
        assert found["status"] == 403
        deleted = _run(user, "delete_collection_vectors", collection=name, ids=["p0"])
        assert deleted["status"] == 403
    with as_service_account("engine"):
        assert agent_world.store.get_collection_size(INDEX) == 1


def test_the_owner_of_the_conversation_reads_its_index(agent_world) -> None:
    page = _run("member", "list_collection_vectors", collection=INDEX)
    assert [v["metadata"]["text"] for v in page["vectors"]] == ["private"]
    assert (
        _run("member", "describe_vector_collection", collection=ORPHAN)["status"] == 403
    )


# An empty file index of member's conversation conv-b, placed in ws-1.
EMPTY_INDEX = "chat_conv-b"


@pytest.fixture
def empty_index(agent_world, monkeypatch) -> str:
    monkeypatch.setitem(CONVERSATIONS, "conv-b", "member")
    with as_service_account("engine"):
        agent_world.store.ensure_collection(EMPTY_INDEX, 3)
    with as_service_account("api"):
        for path in (EMPTY_INDEX, f"{EMPTY_INDEX}/*"):
            agent_world.nexus.iam.put_placement("vector_store", path, agent_world.ws1)
    return EMPTY_INDEX


@pytest.mark.parametrize("user", ["owner", "admin"])
def test_a_workspace_owner_or_admin_does_not_set_another_s_index_model(
    agent_world, empty_index, user
) -> None:
    refused = _run(
        user,
        "set_vector_collection_model",
        collection=empty_index,
        embedding_model="acme-embed-small",
    )
    assert refused["status"] == 403
    assert _core_model(agent_world, empty_index) is None


def test_the_platform_admin_sets_the_model_of_an_empty_conversation_index(
    agent_world, empty_index
) -> None:
    done = _run(
        "root",
        "set_vector_collection_model",
        collection=empty_index,
        embedding_model="acme-embed-small",
    )["collection"]
    assert (done["name"], done["embedding_model"]) == (empty_index, "acme-embed-small")
    assert _core_model(agent_world, empty_index) == "acme-embed-small"
    cleared = _run("root", "set_vector_collection_model", collection=empty_index)
    assert cleared["collection"]["embedding_model"] is None
    assert _core_model(agent_world, empty_index) is None


def test_a_tool_reads_conversation_owners_on_the_session_of_its_call(
    agent_world, monkeypatch, tmp_path
) -> None:
    """A tool runs on a loop of its own: it reads who owns a conversation on the
    session ``run_db`` gives it, never on the API process's pool."""
    sessions = nexus_db(tmp_path)
    monkeypatch.setattr(access, "_conversation_owners", READ_OWNERS)

    def api_pool() -> Any:
        raise AssertionError("a tool opened the API process's pool")

    monkeypatch.setattr(database, "AsyncSessionLocal", api_pool)

    async def on_a_session(fn: Any) -> Any:
        async with sessions() as db:
            return await fn(db)

    monkeypatch.setattr(tools, "run_db", lambda fn: asyncio.run(on_a_session(fn)))
    assert _names("member") == {"kb_one", "shared", INDEX}
    assert _names("viewer") == {"kb_one", "shared"}
    found = _run("member", "describe_vector_collection", collection=INDEX)
    assert found["name"] == INDEX
