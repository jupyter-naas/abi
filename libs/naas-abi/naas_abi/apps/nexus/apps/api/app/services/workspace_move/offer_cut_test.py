"""What a move does to "<W> access" (``offer_cut``): pure."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.iam import given_graphs
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import nothing_document
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    org_container,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    OrgFiles,
    offer_document,
    offer_of,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.offer_cut import (
    bounded_by,
    cut_from,
    next_document,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.port import OfferItem

O1, O2 = org_container("org-1"), org_container("org-2")
W = workspace_container("org-1", "ws-1")
W2 = workspace_container("org-1", "ws-2")
OTHER_ORG_W = workspace_container("org-3", "ws-9")
OWN_GRAPH = given_graphs.name_in(W, "http://x/own")
W2_GRAPH = given_graphs.name_in(W2, "http://x/w2")
ORG_GRAPH = given_graphs.name_in(O1, "http://x/org")
ELSEWHERE = given_graphs.name_in(OTHER_ORG_W, "http://x/far")
PLATFORM_LAYOUT = "abi:nexus:layout/roads"
W2_LAYOUT = f"{W2}/nexus:layout/l-1"


def _offer(**fields) -> Offer:
    base = {
        "agents": [("acme", "Pricer"), ("acme", "Writer")],
        "modules": ["shared"],
        "features": ["chat", "files"],
    }
    return Offer.of(**{**base, **fields})


def test_what_names_the_old_organization_outside_the_workspace_is_dropped():
    offer = _offer(
        org_files=OrgFiles("org-1", "write"),
        platform_files="read",
        graphs_read=[OWN_GRAPH, W2_GRAPH, ELSEWHERE],
        graphs_all=given_graphs.read_all_names(W),
        maps=[PLATFORM_LAYOUT, W2_LAYOUT],
    )
    document = offer_document(offer)

    cut, dropped = cut_from(document, O1, W)

    after = offer_of(cut)
    assert after.org_files is None
    assert after.platform_files == "read"
    assert after.graphs_read == {OWN_GRAPH, ELSEWHERE}
    assert after.graphs_all == set(given_graphs.anywhere_names(given_graphs.SCHEMA_GRAPH))
    assert after.maps == {PLATFORM_LAYOUT}
    assert after.agents == offer.agents and after.features == offer.features
    assert OfferItem("org_files", "write") in dropped
    assert OfferItem("graphs_read", W2_GRAPH) in dropped
    assert OfferItem("maps", W2_LAYOUT) in dropped
    assert {d.section for d in dropped} == {"org_files", "graphs_read", "graphs_all", "maps"}


def test_a_statement_in_no_section_loses_what_names_the_old_organization():
    document = {
        "version": "2026-10-13",
        "statements": [
            {
                "sid": "Mine",
                "effect": "Allow",
                "actions": ["triple_store:Query"],
                "resources": [ORG_GRAPH, ELSEWHERE],
            },
            {
                "sid": "Gone",
                "effect": "Allow",
                "actions": ["triple_store:Query"],
                "resources": [W2_GRAPH],
            },
        ],
    }
    cut, dropped = cut_from(document, O1, W)
    assert cut["statements"] == [
        {
            "sid": "Mine",
            "effect": "Allow",
            "actions": ["triple_store:Query"],
            "resources": [ELSEWHERE],
        }
    ]
    assert dropped == (OfferItem("Mine", ORG_GRAPH), OfferItem("Gone", W2_GRAPH))


def test_nothing_is_cut_from_a_workspace_in_no_organization_or_naming_none():
    document = offer_document(_offer(graphs_read=[OWN_GRAPH]))
    assert cut_from(document, None, W)[1] == ()
    cut, dropped = cut_from(document, O1, W)
    assert dropped == () and offer_of(cut) == offer_of(document)


def test_what_the_new_organization_does_not_offer_is_trimmed():
    document = offer_document(_offer(models=["gpt-x", "claude"], default_model="claude"))
    o2 = offer_document(Offer.of(agents=[("acme", "Pricer")], features=["chat"], models=["gpt-x"]))
    platform = offer_document(Offer.of(modules=["acme", "shared"], features=["chat", "files"]))

    bounded, trimmed = bounded_by(document, [o2, platform])

    after = offer_of(bounded)
    assert after.agents == {("acme", "Pricer")}
    assert after.apps == frozenset() and after.workflows == frozenset()
    assert after.features == {"chat"}
    assert after.models == {"gpt-x"} and after.default_model is None
    assert OfferItem("agents", "acme/Writer") in trimmed
    assert OfferItem("agents", "shared/*") in trimmed
    assert OfferItem("features", "files") in trimmed
    assert OfferItem("default_model", "claude") in trimmed


def test_a_chain_offering_every_model_or_everything_trims_nothing():
    document = offer_document(_offer(models=["gpt-x"]))
    wide = offer_document(
        Offer.of(modules=["acme", "shared"], features=["chat", "files"], models=["*"])
    )
    bounded, trimmed = bounded_by(document, [wide])
    assert trimmed == () and offer_of(bounded) == offer_of(document)


def test_every_ontology_file_below_an_organization_naming_some_keeps_those():
    """A workspace offering every ontology file (#2016) moved below an organization naming
    some: it offers those."""
    document = offer_document(_offer(ontologies=["*"]))
    o2 = offer_document(
        Offer.of(
            modules=["acme", "shared"], features=["chat", "files"], ontologies=["core:bfo.ttl"]
        )
    )
    bounded, trimmed = bounded_by(document, [o2])
    assert offer_of(bounded).ontologies == {"core:bfo.ttl"}
    assert OfferItem("ontologies", "*") in trimmed


def test_a_chain_not_written_as_an_allow_list_bounds_nothing():
    document = offer_document(_offer())
    older = {
        "version": "2026-10-13",
        "statements": [
            {"effect": "Allow", "actions": ["module:*"], "resources": ["${scope}/module:*"]}
        ],
    }
    assert bounded_by(document, [older])[1] == ()
    assert bounded_by(document, [])[1] == ()


def test_a_new_organization_offering_nothing_leaves_nothing_offered():
    document = offer_document(_offer(graphs_read=[OWN_GRAPH]))
    bounded, trimmed = bounded_by(document, [nothing_document()])
    after = offer_of(bounded)
    assert after.agents == frozenset() and after.features == frozenset()
    # What it is given is no offer of its parent's: it stays.
    assert after.graphs_read == {OWN_GRAPH}
    # Two agents, the shared module in each of its five sections, two features.
    assert len(trimmed) == 9


def test_settings_is_never_trimmed_nor_listed():
    """Settings is never an offer switch (``feature_access.runtime``): a workspace keeps it
    whatever its new organization offers, and the plan does not name it."""
    document = offer_document(_offer(features=["chat", "settings"]))
    o2 = offer_document(Offer.of(modules=["acme", "shared"], features=["files"]))

    bounded, trimmed = bounded_by(document, [o2])

    assert OfferItem("features", "chat") in trimmed
    assert OfferItem("features", "settings") not in trimmed
    assert offer_of(bounded).features == {"settings"}
    assert OfferItem("features", "settings") not in bounded_by(document, [nothing_document()])[1]


def test_the_next_document_cuts_then_bounds():
    document = offer_document(_offer(org_files=OrgFiles("org-1", "read")))
    o2 = offer_document(Offer.of(modules=["acme", "shared"], features=["chat"]))
    after, dropped, trimmed = next_document(document, organization=O1, workspace=W, chain=[o2])
    assert dropped == (OfferItem("org_files", "read"),)
    assert trimmed == (OfferItem("features", "files"),)
    assert offer_of(after).org_files is None and offer_of(after).features == {"chat"}
