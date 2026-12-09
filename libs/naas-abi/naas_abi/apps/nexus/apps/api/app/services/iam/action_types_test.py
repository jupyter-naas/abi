"""The nexus catalog's actions as ontology process types (#1863): the committed
file is the catalog's, and every action is an ``abi:ActionType`` subclass."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.iam.action_types import (
    NEXUS_ACTION_TYPES_FILE,
    render_nexus_action_types,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import NEXUS_CATALOG
from naas_abi_core.services.iam.action_types import (
    ACTION_TYPE,
    IAM_ACTION,
    action_iri,
)
from rdflib import RDFS, Graph, Literal, URIRef


def test_the_committed_action_types_are_those_of_the_catalog():
    committed = NEXUS_ACTION_TYPES_FILE.read_text(encoding="utf-8")
    assert committed == render_nexus_action_types(), (
        "NexusActionTypes.ttl is stale: regenerate it with "
        "`python -m naas_abi.apps.nexus.apps.api.app.services.iam.action_types`"
    )


def test_every_nexus_action_is_an_action_type():
    graph = Graph().parse(NEXUS_ACTION_TYPES_FILE, format="turtle")
    classes = set(graph.subjects(RDFS.subClassOf, URIRef(ACTION_TYPE)))
    assert classes == {URIRef(action_iri("nexus", a.name)) for a in NEXUS_CATALOG.actions}
    assert (
        URIRef(action_iri("nexus", "CreateWorkspace")),
        URIRef(IAM_ACTION),
        Literal("nexus:CreateWorkspace"),
    ) in graph
