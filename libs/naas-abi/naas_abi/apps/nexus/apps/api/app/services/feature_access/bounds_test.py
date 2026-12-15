"""What the policies above an offer leave open of its models, search sources and ontology
files (#1913), read as IAM reads a chain: what one does not name is closed below it."""

from __future__ import annotations

from types import SimpleNamespace

from naas_abi.apps.nexus.apps.api.app.services.feature_access import bounds
from naas_abi.apps.nexus.apps.api.app.services.iam import ontologies_offer
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_document,
)


def _policy(name: str, offer: Offer, *, every_file: bool = False) -> SimpleNamespace:
    document = offer_document(offer)
    if every_file:
        document = ontologies_offer.with_every_file(document, True)
    return SimpleNamespace(name=name, document=document)


def test_the_nearest_policy_closing_an_item_names_it():
    offer = _policy("Alpha access", Offer.of(search_sources=["chat"], models=["a"]))
    limit = _policy(
        "Acme access",
        Offer.of(search_sources=["chat", "files"], models=["a", "b"], default_model="b"),
    )
    found = bounds.bounds_of([offer, limit])
    assert bounds.source_closed_by(found, "files") == "Alpha access"
    assert bounds.source_closed_by(found, "web.wikipedia") == "Alpha access"
    assert bounds.source_closed_by(found, "chat") is None
    assert bounds.model_closed_by(found, "b") == "Alpha access"
    assert bounds.models_ceiling(found) == ["a"]
    assert bounds.every_model_closed_by(found) == "Alpha access"


def test_every_model_and_every_file_bound_nothing():
    limit = _policy("Acme access", Offer.of(models=["*"]), every_file=True)
    found = bounds.bounds_of([limit])
    assert bounds.models_ceiling(found) is None
    assert bounds.every_model_closed_by(found) is None
    assert bounds.ontology_closed_by(found, lambda refs: False) is None


def test_ontology_files_named_bound_the_others():
    limit = _policy("Acme access", Offer.of(ontologies=["core:bfo.ttl"]))
    found = bounds.bounds_of([limit])
    assert bounds.ontology_closed_by(found, lambda refs: "core:bfo.ttl" in refs) is None
    assert bounds.ontology_closed_by(found, lambda refs: "core:agent.ttl" in refs) == (
        "Acme access"
    )


def test_a_document_of_an_older_version_bounds_nothing():
    wildcard = SimpleNamespace(
        name="Old",
        document={
            "version": "2024-01-01",
            "statements": [{"effect": "Allow", "actions": ["*"], "resources": ["*"]}],
        },
    )
    assert bounds.bounds_of([wildcard]) == []


def test_a_workspace_offering_every_ontology_file_bounds_no_file_below_it():
    """``*`` in a workspace's offer (#2016) bounds no file; a policy above naming some
    closes every file below it."""
    found = bounds.bounds_of(
        [
            _policy("Alpha access", Offer.of(ontologies=["*"])),
            _policy("Acme access", Offer.of(), every_file=True),
        ]
    )
    assert bounds.ontology_closed_by(found, lambda refs: False) is None
    assert bounds.every_ontology_closed_by(found) is None
    named = bounds.bounds_of([_policy("Acme access", Offer.of(ontologies=["core:bfo.ttl"]))])
    assert bounds.every_ontology_closed_by(named) == "Acme access"
