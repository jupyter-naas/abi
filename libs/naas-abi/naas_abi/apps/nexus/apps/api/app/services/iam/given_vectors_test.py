from naas_abi.apps.nexus.apps.api.app.services.iam import given_vectors
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    in_offer_form,
    instances_only,
    offer_document,
    offer_of,
    with_offer,
)
from naas_abi_core.services.iam.policy import MAX_PATTERNS


def test_a_closed_collection_is_named_within_the_scope_and_read_back():
    assert given_vectors.closed_name("docs") == "${scope}/nexus:vector_collection/docs"
    assert given_vectors.name_of("${scope}/nexus:vector_collection/docs") == "docs"
    assert given_vectors.name_of(given_vectors.closed_name("mod~notes.v2")) == "mod~notes.v2"
    # Anything else is no closure: a wildcard, a path, an absolute name, another type.
    assert given_vectors.name_of("${scope}/nexus:vector_collection/*") is None
    assert given_vectors.name_of("${scope}/nexus:vector_collection/a/b") is None
    assert given_vectors.name_of("abi:nexus:vector_collection/docs") is None
    assert given_vectors.name_of("${scope}/nexus:dataset/docs") is None
    assert given_vectors.valid_name("chat_abc") and not given_vectors.valid_name("a/b")


def test_the_collections_a_workspace_closes_are_a_deny_of_its_offer_and_back():
    offer = Offer.of(features=["vectors"], vectors_closed=["docs", "archive"])
    document = offer_document(offer)
    deny = [s for s in document["statements"] if s["sid"] == given_vectors.DENY_SID]
    assert deny == [
        {
            "sid": "OfferVectorsDeny",
            "effect": "Deny",
            "actions": list(given_vectors.ACTIONS),
            "resources": [
                "${scope}/nexus:vector_collection/archive",
                "${scope}/nexus:vector_collection/docs",
            ],
        }
    ]
    assert in_offer_form(document)
    assert offer_of(document).vectors_closed == frozenset({"docs", "archive"})
    # The datasets part is its own.
    assert offer_of(document).datasets_closed == frozenset()


def test_closing_past_the_pattern_limit_writes_parts():
    closed = [f"c{i:03}" for i in range(MAX_PATTERNS + 3)]
    statements = given_vectors.statements(closed=closed)
    assert [s["sid"] for s in statements] == ["OfferVectorsDeny", "OfferVectorsDeny2"]
    assert offer_of({"statements": statements}).vectors_closed == frozenset(closed)


def test_reopening_keeps_the_rest_of_the_offer():
    document = offer_document(Offer.of(features=["vectors", "chat"], vectors_closed=["docs"]))
    reopened = with_offer(document, Offer.of(features=["vectors", "chat"]))
    assert offer_of(reopened).vectors_closed == frozenset()
    assert offer_of(reopened).features == frozenset({"vectors", "chat"})


def test_merging_never_opens_what_either_closes_and_a_reseed_leaves_it():
    a = Offer.of(vectors_closed=["docs"])
    b = Offer.of(vectors_closed=["archive"])
    assert a.merged(b).vectors_closed == frozenset({"docs", "archive"})
    assert a.merged(b).without(b).vectors_closed == frozenset({"docs"})
    assert not a.is_empty()
    assert instances_only(a).vectors_closed == frozenset()
