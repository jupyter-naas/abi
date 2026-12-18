"""The vector store passes the authorization contract."""

from __future__ import annotations

import numpy as np
import pytest

from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.tests.data_service_contract import (
    ANY_OK,
    DENY,
    HIDDEN,
    NOT_FOUND,
    SECRET,
    Case,
    DataServiceContract,
    ok,
)
from naas_abi_core.services.vector_store.adapters.primary.vector_store__primary_adapter__NATS import (
    VectorStorePrimaryAdapterNATS,
)
from naas_abi_core.services.vector_store.adapters.QdrantInMemoryAdapter import (
    QdrantInMemoryAdapter,
)
from naas_abi_core.services.vector_store.adapters.secondary.VectorStoreSecondaryAdapterNATSClient import (
    VectorStoreSecondaryAdapterNATSClient,
)
from naas_abi_core.services.vector_store.iam_catalog import CATALOG
from naas_abi_core.services.vector_store.IVectorStorePort import (
    CollectionNotFoundError,
)
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService

VECTOR = np.array([1.0, 0.0, 0.0])
MODEL = "demo/embed-small"


def _ids(documents) -> list[str]:
    return sorted(document.id for document in documents)


def _streamed(store, collection):
    with store.list_documents_stream(collection) as documents:
        return _ids(documents)


class TestVectorStoreAuthorization(DataServiceContract):
    catalog = CATALOG

    def build_owner(self, tmp_path):
        return VectorStoreService(QdrantInMemoryAdapter())

    def seed(self, owner):
        for collection in ("shared", "private", "frozen"):
            owner.ensure_collection(collection, 3, embedding_model=MODEL)
            owner.add_documents(
                collection, [f"{collection}-1"], [VECTOR], metadata=[{"text": "alpha"}]
            )
        owner.add_documents(
            "shared", ["shared-2"], [VECTOR], metadata=[{"text": "alpha"}]
        )

    def build_primary(self, owner):
        return VectorStorePrimaryAdapterNATS(owner, SECRET)

    def build_remote(self, url, identity):
        return VectorStoreService(
            VectorStoreSecondaryAdapterNATSClient(url, TEST_TOKENS.source(identity))
        )

    def close_remote(self, remote):
        remote.adapter.close()

    def granted_resources(self):
        return [
            "abi:vector_store:collection/shared",
            "abi:vector_store:vector/shared/*",
        ]

    def denied_resources(self):
        return [
            "abi:vector_store:collection/private",
            "abi:vector_store:vector/private/*",
        ]

    def read_only_resources(self):
        return [
            "abi:vector_store:collection/frozen",
            "abi:vector_store:vector/frozen/*",
        ]

    def outcome_of(self, exc):
        return NOT_FOUND if isinstance(exc, CollectionNotFoundError) else None

    def cases(self):
        return [
            Case(
                "list collections",
                lambda v: v.list_collections(),
                nobody=ok([]),
                granted=ok(["shared"]),
                denied=ok(["frozen", "shared"]),
                view=sorted,
            ),
            Case(
                "describe a denied collection",
                lambda v: v.get_collection_info("private"),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "read a granted collection's embedding model with its info",
                lambda v: v.get_collection_info("shared").embedding_model,
                nobody=HIDDEN,
                granted=ok(MODEL),
                denied=ok(MODEL),
            ),
            Case(
                "read a read-only collection's embedding model with its info",
                lambda v: v.get_collection_info("frozen").embedding_model,
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=ok(MODEL),
            ),
            Case(
                "set the embedding model of a granted collection (the same: no-op)",
                lambda v: v.set_collection_embedding_model("shared", MODEL),
                nobody=HIDDEN,
                granted=ok(None),
                denied=ok(None),
            ),
            Case(
                "set the embedding model of a read-only collection",
                lambda v: v.set_collection_embedding_model("frozen", MODEL),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=DENY,
            ),
            Case(
                "set the embedding model of a denied collection",
                lambda v: v.set_collection_embedding_model("private", MODEL),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "search a granted collection",
                lambda v: v.search("shared", VECTOR, k=5),
                nobody=HIDDEN,
                granted=ok(["shared-1", "shared-2"]),
                denied=ok(["shared-1", "shared-2"]),
                view=lambda hits: sorted(hit.id for hit in hits),
            ),
            Case(
                "keyword-search a granted collection",
                lambda v: v.search_text("shared", "alpha", k=5),
                nobody=HIDDEN,
                granted=ok(["shared-1", "shared-2"]),
                denied=ok(["shared-1", "shared-2"]),
                view=lambda hits: sorted(hit.id for hit in hits),
            ),
            Case(
                "keyword-search a denied collection",
                lambda v: v.search_text("private", "alpha", k=5),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "ask whether keyword search exists",
                lambda v: v.supports_text_search(),
                nobody=ok(True),
                granted=ok(True),
                denied=ok(True),
            ),
            Case(
                "list a granted collection's vectors",
                lambda v: v.list_documents("shared"),
                nobody=HIDDEN,
                granted=ok(["shared-1", "shared-2"]),
                denied=ok(["shared-1", "shared-2"]),
                view=lambda page: _ids(page.documents),
            ),
            Case(
                "stream a granted collection's vectors",
                lambda v: _streamed(v, "shared"),
                nobody=HIDDEN,
                granted=ok(["shared-1", "shared-2"]),
                denied=ok(["shared-1", "shared-2"]),
            ),
            Case(
                "stream a denied collection's vectors",
                lambda v: _streamed(v, "private"),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "get a denied vector",
                lambda v: v.get_document("private", "private-1"),
                nobody=ok(None),
                granted=ok(None),
                denied=ok(None),
            ),
            Case(
                "count a read-only collection",
                lambda v: v.get_collection_size("frozen"),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=ok(1),
            ),
            Case(
                "store into a read-only collection",
                lambda v: v.add_documents("frozen", ["frozen-2"], [VECTOR]),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=DENY,
            ),
            Case(
                "delete a denied vector",
                lambda v: v.delete_documents("private", ["private-1"]),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "create a collection",
                lambda v: v.ensure_collection("fresh", 3),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=ANY_OK,
            ),
            Case(
                "drop a read-only collection",
                lambda v: v.delete_collection("frozen"),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=DENY,
            ),
            Case(
                "store into a granted collection",
                lambda v: v.add_documents("shared", ["shared-3"], [VECTOR]),
                nobody=HIDDEN,
                granted=ANY_OK,
                denied=ANY_OK,
            ),
        ]


def test_keyword_search_travels_on_the_search_actions_subjects():
    # A principal granted Search may publish where keyword search is asked and served.
    # A newer catalog: an engine from before them does not replace it.
    assert CATALOG.version >= 2
    search = next(action for action in CATALOG.actions if action.name == "Search")
    assert set(search.subjects) == {
        "abi.svc.vector_store.v1.search",
        "abi.svc.vector_store.v1.search_text",
        "abi.svc.vector_store.v1.supports_text_search",
    }


def test_setting_a_collections_model_travels_on_the_create_actions_subjects():
    # A collection update: the same rights as creating one. A newer catalog: an
    # engine from before it does not replace it.
    assert CATALOG.version >= 3
    create = next(a for a in CATALOG.actions if a.name == "CreateCollection")
    assert (create.level, create.resource_types) == ("write", ("collection",))
    assert set(create.subjects) == {
        "abi.svc.vector_store.v1.create_collection",
        "abi.svc.vector_store.v1.set_collection_embedding_model",
    }
    info = next(a for a in CATALOG.actions if a.name == "GetCollectionInfo")
    assert info.subjects == ("abi.svc.vector_store.v1.get_collection_info",)


def test_setting_a_model_needs_create_collection_not_a_read(tmp_path):
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
    from naas_abi_core.services.iam.tests.data_service_contract import caller
    from naas_abi_core.services.iam.tests.iam_harness import document, statement

    contract = TestVectorStoreAuthorization()
    owner, iam = contract._owner(tmp_path)
    with internal_call():
        owner.ensure_collection("empty-one", 3)
        for name, actions in (
            ("reader", ["vector_store:GetCollectionInfo"]),
            (
                "writer",
                ["vector_store:GetCollectionInfo", "vector_store:CreateCollection"],
            ),
        ):
            iam.create_service_account(name)
            policy = iam.create_policy(
                name, document(statement("Allow", actions, ["*"]))
            )
            iam.attach_policy(policy.id, contract._id(iam, name))

    with use_call_context(caller("reader")):
        assert owner.get_collection_info("empty-one").embedding_model is None
        with pytest.raises(PermissionDeniedError):
            owner.set_collection_embedding_model("empty-one", MODEL)
    with use_call_context(caller("writer")):
        owner.set_collection_embedding_model("empty-one", MODEL)
        assert owner.get_collection_info("empty-one").embedding_model == MODEL


def test_recreating_a_collection_needs_delete_only_when_it_exists(tmp_path):
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
    from naas_abi_core.services.iam.tests.data_service_contract import caller
    from naas_abi_core.services.iam.tests.iam_harness import document, statement

    contract = TestVectorStoreAuthorization()
    owner, iam = contract._owner(tmp_path)
    with internal_call():
        iam.create_service_account("builder")
        policy = iam.create_policy(
            "create-only",
            document(
                statement(
                    "Allow",
                    [
                        "vector_store:CreateCollection",
                        "vector_store:ListCollections",
                    ],
                    ["*"],
                )
            ),
        )
        iam.attach_policy(policy.id, contract._id(iam, "builder"))
    with use_call_context(caller("builder")):
        owner.ensure_collection("brand-new", 3, recreate=True)
        with pytest.raises((PermissionDeniedError, CollectionNotFoundError)):
            owner.ensure_collection("shared", 3, recreate=True)
    with internal_call():
        assert "brand-new" in owner.list_collections()
        # The refused recreate dropped nothing.
        assert _ids(owner.list_documents("shared").documents) == [
            "shared-1",
            "shared-2",
        ]


def _with_workspaces(iam):
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness

    with internal_call():
        iam.register_catalog(NEXUS)
    return IAMHarness(iam)


def _in_container(container):
    from dataclasses import replace

    from naas_abi_core.engine.call_context import current_call_context, use_call_context

    return use_call_context(replace(current_call_context(), container=container))


@pytest.mark.parametrize(
    "name",
    [
        "own_/../shared",
        "own_/x",
        "own_%2F..%2Fshared",
        "../shared",
        "..",
        ".hidden",
        "",
        "own_ x",
        "own_:x",
        "own_\\..\\shared",
        "e" * 256,
    ],
)
def test_vector_collection_names_keep_to_one_identifier(tmp_path, name):
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.tests.data_service_contract import caller
    from naas_abi_core.services.iam.tests.iam_harness import document, statement
    from naas_abi_core.services.vector_store.IVectorStorePort import (
        InvalidCollectionNameError,
    )

    contract = TestVectorStoreAuthorization()
    owner, iam = contract._owner(tmp_path)
    with internal_call():
        iam.create_service_account("prefixed")
        policy = iam.create_policy(
            "own-prefix",
            document(
                statement(
                    "Allow",
                    ["vector_store:*"],
                    [
                        "abi:vector_store:collection/own_*",
                        "abi:vector_store:vector/own_*",
                    ],
                )
            ),
        )
        iam.attach_policy(policy.id, contract._id(iam, "prefixed"))

    with use_call_context(caller("prefixed")):
        for call in (
            lambda: owner.search(name, VECTOR, k=5),
            lambda: owner.get_document(name, "shared-1"),
            lambda: owner.list_vectors(name),
            lambda: owner.add_documents(name, ["x"], [VECTOR]),
            lambda: owner.delete_documents(name, ["shared-1"]),
            lambda: owner.get_collection_info(name),
            lambda: owner.delete_collection(name),
            lambda: owner.ensure_collection(name, 3),
            lambda: owner.set_collection_embedding_model(name, MODEL),
        ):
            with pytest.raises(InvalidCollectionNameError):
                call()
    with internal_call():
        assert _ids(owner.list_documents("shared").documents) == [
            "shared-1",
            "shared-2",
        ]


def test_a_module_keeps_its_default_vector_grant_to_its_own_collections(tmp_path):
    from naas_abi_sdk.module import ModuleDependencies
    from naas_abi_sdk.permissions import default_manifest

    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
    from naas_abi_core.services.iam.modules import bind
    from naas_abi_core.services.iam.policy import parse_policy_document
    from naas_abi_core.services.iam.tests.data_service_contract import caller

    contract = TestVectorStoreAuthorization()
    owner, iam = contract._owner(tmp_path)
    with internal_call():
        iam.create_service_account("module/acme/reports")
        manifest = parse_policy_document(
            default_manifest(ModuleDependencies(services=("vector_store",)))
        )
        policy = iam.create_policy("acme-reports", bind(manifest, "acme", "reports"))
        iam.attach_policy(policy.id, contract._id(iam, "module/acme/reports"))

    with use_call_context(caller("module/acme/reports")):
        owner.ensure_collection("reports~docs", 3)
        owner.add_documents("reports~docs", ["a"], [VECTOR])
        assert [r.id for r in owner.search("reports~docs", VECTOR, k=1)] == ["a"]
        with pytest.raises((PermissionDeniedError, CollectionNotFoundError)):
            owner.ensure_collection("reportsx~docs", 3)
        with pytest.raises((PermissionDeniedError, CollectionNotFoundError)):
            owner.search("shared", VECTOR, k=1)


def test_a_new_collection_keeps_the_workspace_that_placed_it_first(tmp_path):
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
    from naas_abi_core.services.iam.tests.iam_harness import statement

    contract = TestVectorStoreAuthorization()
    owner, iam = contract._owner(tmp_path)
    h = _with_workspaces(iam)
    ws1, ws2 = h.register("ws-1"), h.register("ws-2")
    alice = h.user("alice")
    h.grant(alice.id, statement("Allow", ["vector_store:*"], ["*"]))
    create = owner.adapter.create_collection

    def created_while_another_workspace_commits(name, *args, **kwargs):
        create(name, *args, **kwargs)
        with internal_call():
            iam.claim_placement("vector_store", name, ws1)

    owner.adapter.create_collection = created_while_another_workspace_commits
    with h.as_(alice), _in_container(ws2), pytest.raises(PermissionDeniedError):
        owner.ensure_collection("documents", 3)

    assert iam.resolve_placement("vector_store", "documents") == ws1
    owner.adapter.create_collection = create
    # Ensured again from the second workspace (it exists): it stays the first's.
    with h.as_(alice), _in_container(ws2):
        owner.ensure_collection("documents", 3)
    assert iam.resolve_placement("vector_store", "documents") == ws1
