"""The document service passes the authorization contract.

The built-in IdP's namespace is sealed to it: neither ``api`` nor ``engine``,
both allowed everything else, can read it, in process or over NATS.
"""

from __future__ import annotations

import pytest
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    service_account,
    use_call_context,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.document.adapters.primary.document__primary_adapter__NATS import (
    DocumentPrimaryAdapterNATS,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterNATSClient import (
    DocumentSecondaryAdapterNATSClient,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentPort import (
    CollectionNotFound,
    CollectionSpec,
    DocumentNotFound,
    DocumentWrite,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.document.iam_catalog import CATALOG
from naas_abi_core.services.iam.enforcement import internal_call
from naas_abi_core.services.iam.names import anywhere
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
from naas_abi_core.utils.aggregation import Grouping

NAMESPACES = ("shared", "private", "frozen")


def _seed(root: DocumentService) -> None:
    for namespace in NAMESPACES:
        documents = root.for_namespace(namespace)
        documents.ensure_collection(CollectionSpec(name="c"))
        documents.put("c", "1", {"owner": namespace})
    with internal_call("idp"):  # sealed to the built-in IdP
        idp = root.for_namespace("idp")
        idp.ensure_collection(CollectionSpec(name="users"))
        idp.put("users", "bob", {"email": "bob@example.com"})


def _ns(documents: DocumentService, namespace: str) -> DocumentService:
    return documents.for_namespace(namespace)


class TestDocumentAuthorization(DataServiceContract):
    catalog = CATALOG

    def build_owner(self, tmp_path):
        tmp_path.mkdir(parents=True, exist_ok=True)
        return DocumentService._for_engine(
            DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
        )

    def seed(self, owner):
        _seed(owner)

    def build_primary(self, owner):
        return DocumentPrimaryAdapterNATS(owner, SECRET)

    def build_remote(self, url, identity):
        return DocumentService._for_engine(
            DocumentSecondaryAdapterNATSClient(url, TEST_TOKENS.source(identity))
        )

    def close_remote(self, remote):
        remote.adapter.close()

    @staticmethod
    def _namespace(namespace: str) -> list[str]:
        return [
            f"abi:document:namespace/{namespace}",
            f"abi:document:collection/{namespace}/*",
            f"abi:document:document/{namespace}/*",
        ]

    def granted_resources(self):
        return self._namespace("shared")

    def denied_resources(self):
        return self._namespace("private")

    def read_only_resources(self):
        return self._namespace("frozen")

    def outcome_of(self, exc):
        if isinstance(exc, (DocumentNotFound, CollectionNotFound)):
            return NOT_FOUND
        return None

    def cases(self):
        return [
            Case(
                "list namespaces",
                lambda d: d.namespaces(),
                nobody=ok([]),
                granted=ok(["shared"]),
                denied=ok(["frozen", "shared"]),
                view=sorted,
            ),
            Case(
                "list a granted namespace's collections",
                lambda d: _ns(d, "shared").collections(),
                nobody=ok([]),
                granted=ok(["c"]),
                denied=ok(["c"]),
            ),
            Case(
                "list a denied namespace's collections",
                lambda d: _ns(d, "private").collections(),
                nobody=ok([]),
                granted=ok([]),
                denied=ok([]),
            ),
            Case(
                "get a granted document",
                lambda d: _ns(d, "shared").get("c", "1"),
                nobody=HIDDEN,
                granted=ok({"owner": "shared"}),
                denied=ok({"owner": "shared"}),
                view=lambda document: document.data,
            ),
            Case(
                "get a sealed document",
                lambda d: _ns(d, "idp").get("users", "bob"),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "find in a denied collection",
                lambda d: _ns(d, "private").find("c"),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "aggregate a denied collection",
                lambda d: _ns(d, "private").aggregate("c", (Grouping(),)),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "aggregate a read-only collection",
                lambda d: _ns(d, "frozen").aggregate("c", (Grouping(),)),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=ok(1),
                view=lambda figures: figures.groupings[0][0].count,
            ),
            Case(
                "count a read-only collection",
                lambda d: _ns(d, "frozen").count("c"),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=ok(1),
            ),
            Case(
                "put into a read-only collection",
                lambda d: _ns(d, "frozen").put("c", "2", {"n": 2}),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=DENY,
            ),
            Case(
                "administer a read-only namespace",
                lambda d: _ns(d, "frozen").ensure_collection(CollectionSpec(name="x")),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=DENY,
            ),
            Case(
                "delete a denied document",
                lambda d: _ns(d, "private").delete("c", "1"),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "put a granted document",
                lambda d: _ns(d, "shared").put("c", "2", {"n": 2}),
                nobody=HIDDEN,
                granted=ANY_OK,
                denied=ANY_OK,
            ),
            # A batch is authorized as its puts: Put on each document.
            Case(
                "put a batch of granted documents",
                lambda d: _ns(d, "shared").put_batch(
                    [DocumentWrite("c", "3", {"n": 3}), DocumentWrite("c", "4", {})]
                ),
                nobody=HIDDEN,
                granted=ok([1, 1]),
                denied=ok([1, 1]),
            ),
            Case(
                "put a batch into a read-only collection",
                lambda d: _ns(d, "frozen").put_batch([DocumentWrite("c", "2", {})]),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=DENY,
            ),
            Case(
                "put a batch into a sealed namespace",
                lambda d: _ns(d, "idp").put_batch(
                    [DocumentWrite("users", "eve", {"email": "eve@example.com"})]
                ),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
        ]


@pytest.mark.parametrize("identity", ["api", "engine"])
def test_api_and_engine_cannot_read_a_namespace_private_to_another_principal(
    tmp_path, identity
):
    contract = TestDocumentAuthorization()
    root, _ = contract._owner(tmp_path)
    with use_call_context(CallContext(principal=service_account(identity))):
        assert "idp" not in root.namespaces()
        idp = root.for_namespace("idp")
        assert idp.collections() == []
        with pytest.raises(DocumentNotFound):
            idp.get("users", "bob")
        with pytest.raises(CollectionNotFound):
            idp.find("users")
        with pytest.raises(DocumentNotFound):
            idp.put("users", "eve", {"email": "eve@example.com"})
    # Its owner reads it.
    with use_call_context(CallContext(principal=service_account("idp"))):
        assert root.for_namespace("idp").get("users", "bob").data == {
            "email": "bob@example.com"
        }


def test_a_module_reaches_its_own_namespace_not_another_modules(tmp_path):
    """A remote module's account, once its manifest is approved, holds its own
    namespace only (``${module.id}``). It cannot list, read or drop another
    module's."""
    from naas_abi_core.services.iam.tests.iam_harness import document, statement

    contract = TestDocumentAuthorization()
    root, iam = contract._owner(tmp_path)
    name = "module/acme/people"
    with internal_call():
        account = iam.create_service_account(name)
        for namespace in ("people", "billing"):
            root.for_namespace(namespace).ensure_collection(
                CollectionSpec(name="records")
            )
            root.for_namespace(namespace).put("records", "1", {"n": 1})
    module = CallContext(
        principal=Principal(id=account.id, kind="service_account", name=name)
    )
    with use_call_context(module):
        iam.submit_manifest(
            "people",
            "acme",
            document(
                statement(
                    "Allow",
                    ["document:*"],
                    [
                        "abi:document:namespace/${module.id}",
                        "abi:document:collection/${module.id}/*",
                        "abi:document:document/${module.id}/*",
                    ],
                )
            ),
        )
    with internal_call():
        iam.approve_manifest(account.id)
    with use_call_context(module):
        assert root.namespaces() == ["people"]
        assert root.for_namespace("people").get("records", "1").data == {"n": 1}
        billing = root.for_namespace("billing")
        assert billing.collections() == []
        with pytest.raises(DocumentNotFound):
            billing.get("records", "1")
        with pytest.raises(CollectionNotFound):
            billing.drop_collection("records")


def test_the_idp_module_account_owns_the_idp_namespace_and_no_manifest_opens_it(
    tmp_path,
):
    """The built-in IdP runs as ``module/<project>/idp``. Its namespace is its
    own through the seal and its approved manifest; another module (or
    ``api``, or ``engine``) cannot reach it, even with a manifest that grants
    every document action everywhere."""
    from naas_abi_core.services.iam.tests.iam_harness import document, statement

    contract = TestDocumentAuthorization()
    root, iam = contract._owner(tmp_path)
    everything = document(statement("Allow", ["document:*"], anywhere("document:*")))
    contexts = {}
    with internal_call():
        for name in ("module/default/idp", "module/default/greedy"):
            account = iam.create_service_account(name)
            contexts[name] = CallContext(
                principal=Principal(id=account.id, kind="service_account", name=name)
            )
    for name, context in contexts.items():
        with use_call_context(context):
            # The IdP's own manifest is the default one; the other asks for the world.
            iam.submit_manifest(
                name.rsplit("/", 1)[1],
                "default",
                everything
                if name.endswith("greedy")
                else document(
                    statement(
                        "Allow",
                        ["document:*"],
                        [
                            "abi:document:namespace/${module.id}",
                            "abi:document:collection/${module.id}/*",
                            "abi:document:document/${module.id}/*",
                        ],
                    )
                ),
            )
    with internal_call():
        for context in contexts.values():
            iam.approve_manifest(context.principal.id)
    with use_call_context(contexts["module/default/idp"]):
        assert root.for_namespace("idp").get("users", "bob").data == {
            "email": "bob@example.com"
        }
    with use_call_context(contexts["module/default/greedy"]):
        idp = root.for_namespace("idp")
        assert idp.collections() == []
        with pytest.raises(DocumentNotFound):
            idp.get("users", "bob")
        with pytest.raises(DocumentNotFound):
            idp.put("users", "eve", {"email": "eve@example.com"})


def test_a_new_document_namespace_keeps_the_workspace_that_placed_it_first(tmp_path):
    from dataclasses import replace

    from naas_abi_core.engine.call_context import current_call_context
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
    from naas_abi_core.services.iam.tests.iam_harness import (
        NEXUS,
        IAMHarness,
        statement,
    )

    contract = TestDocumentAuthorization()
    owner, iam = contract._owner(tmp_path)
    with internal_call():
        iam.register_catalog(NEXUS)
    h = IAMHarness(iam)
    ws1, ws2 = h.register("ws-1"), h.register("ws-2")
    alice = h.user("alice")
    h.grant(alice.id, statement("Allow", ["document:*"], ["*"]))
    adapter = owner.adapter
    ensure = adapter.ensure_collection

    def ensured_while_another_workspace_commits(namespace, spec):
        ensure(namespace, spec)
        with internal_call():
            iam.claim_placement("document", namespace, ws1)
            iam.claim_placement("document", f"{namespace}/*", ws1)

    adapter.ensure_collection = ensured_while_another_workspace_commits
    try:
        with (
            h.as_(alice),
            use_call_context(replace(current_call_context(), container=ws2)),
            pytest.raises(PermissionDeniedError),
        ):
            owner.for_namespace("reports").ensure_collection(CollectionSpec(name="c"))
    finally:
        adapter.ensure_collection = ensure

    assert iam.resolve_placement("document", "reports") == ws1
    assert iam.resolve_placement("document", "reports/c") == ws1


def test_a_batch_allows_only_what_its_single_puts_and_deletes_allow(tmp_path):
    """Each operation of a batch is checked as its own Put or Delete, before
    any write: a caller who may put but not delete cannot delete in a batch."""
    from naas_abi_core.services.document.DocumentPort import Delete, Event, Put
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
    from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement

    contract = TestDocumentAuthorization()
    owner, iam = contract._owner(tmp_path)
    tasks = CollectionSpec(name="tasks", partition_key="project")
    with internal_call():
        owner.for_namespace("shared").ensure_collection(tasks)
        owner.for_namespace("shared").put("tasks", "old", {"project": "a"})
        owner.for_namespace("private").ensure_collection(tasks)
    h = IAMHarness(iam)
    bob = h.user("bob")
    h.grant(
        bob.id,
        statement(
            "Allow",
            ["document:Put", "document:Get", "document:Count"],
            contract._namespace("shared"),
        ),
    )
    shared = owner.for_namespace("shared")
    with h.as_(bob):
        with pytest.raises(PermissionDeniedError):
            shared.batch(
                "a",
                [Put("tasks", "new", {"project": "a"}), Delete("tasks", "old")],
                events=[Event("task.deleted", {"id": "old"})],
            )
        assert shared.count("tasks") == 1
        with pytest.raises(DocumentNotFound):
            owner.for_namespace("private").batch(
                "a", [Put("tasks", "new", {"project": "a"})]
            )
        written = shared.batch("a", [Put("tasks", "new", {"project": "a"})])
        assert written[0] is not None and written[0].version == 1
        assert shared.count("tasks") == 2
    assert owner.adapter.outbox_events("shared", "a", 10) == []


def test_a_batch_with_one_refused_document_writes_none(tmp_path):
    """Put on each document, as that many ``put``: the first document refused
    fails the batch with its outcome, and none of the others is written."""
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
    from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement

    contract = TestDocumentAuthorization()
    root, iam = contract._owner(tmp_path)
    h = IAMHarness(iam)
    alice = h.user("alice")
    h.grant(
        alice.id,
        statement(
            "Allow",
            ["document:*"],
            [
                "abi:document:namespace/shared",
                "abi:document:collection/shared/*",
                "abi:document:document/shared/c/open-*",
            ],
        ),
    )
    h.grant(
        alice.id,
        statement("Allow", ["document:Get"], ["abi:document:document/shared/c/*"]),
    )
    shared = root.for_namespace("shared")
    with h.as_(alice):
        assert shared.put_batch([DocumentWrite("c", "open-1", {})]) == [1]
        with pytest.raises(PermissionDeniedError):
            shared.put_batch(
                [
                    DocumentWrite("c", "open-2", {}),
                    DocumentWrite("c", "closed", {}),
                    DocumentWrite("c", "open-3", {}),
                ]
            )
    with internal_call():
        assert sorted(d.id for d in shared.iterate("c")) == ["1", "open-1"]
