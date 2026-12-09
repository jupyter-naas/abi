"""The nexus catalog's actions as ontology process types (#1863): the committed
file is the catalog's, and every action is an ``abi:ActionType`` subclass. The
event types Nexus defines and the catalog's ``events`` agree, both ways (#1866)."""

from __future__ import annotations

from typing import cast

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam.action_types import (
    NEXUS_ACTION_TYPES_FILE,
    nexus_event_ontology_files,
    render_nexus_action_types,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import NEXUS_CATALOG
from naas_abi_core.services.iam.action_types import (
    ACTION_ONTOLOGY_FILE,
    ACTION_TYPE,
    IAM_ACTION,
    action_iri,
    event_ontology_files,
)
from rdflib import RDFS, Graph, Literal, URIRef
from rdflib.query import ResultRow

ABI = "http://ontology.naas.ai/abi/"
PREFIXES = f"PREFIX abi: <{ABI}>\nPREFIX rdfs: <{RDFS}>\n"


@pytest.fixture(scope="module")
def graph() -> Graph:
    """The action types and every event ontology, the engine's (abi:AdminChange) and
    Nexus's, as the triple store holds them."""
    found = Graph()
    for path in (
        ACTION_ONTOLOGY_FILE,
        NEXUS_ACTION_TYPES_FILE,
        *event_ontology_files(),
        *nexus_event_ontology_files(),
    ):
        found.parse(path, format="turtle")
    return found


def _select(graph: Graph, query: str) -> set[str]:
    return {str(cast(ResultRow, row)[0]) for row in graph.query(PREFIXES + query)}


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


def test_nexus_defines_the_account_and_system_administration_records():
    names = {path.name for path in nexus_event_ontology_files()}
    assert {"AccountEventOntology.ttl", "SysadminEventOntology.ttl"} <= names


def test_every_nexus_action_answers_its_spec_events_and_nothing_else(graph: Graph):
    for spec in NEXUS_CATALOG.actions:
        found = _select(
            graph,
            "SELECT ?event WHERE { ?event abi:realizesAction "
            f"<{action_iri('nexus', spec.name)}> }}",
        )
        assert found == set(spec.events), f"nexus:{spec.name}"


def test_every_nexus_event_type_answers_the_nexus_actions_that_name_it(graph: Graph):
    naming: dict[str, set[str]] = {}
    for spec in NEXUS_CATALOG.actions:
        for event in spec.events:
            naming.setdefault(event, set()).add(f"nexus:{spec.name}")
    nexus_events = set()
    for path in nexus_event_ontology_files():
        nexus_events |= {
            str(s) for s in Graph().parse(path, format="turtle").subjects(RDFS.subClassOf, None)
        }
    assert set(naming) <= nexus_events
    for event in nexus_events:
        found = _select(
            graph,
            "SELECT ?name WHERE { "
            f"<{event}> abi:realizesAction ?action . "
            '?action abi:iamAction ?name . FILTER(STRSTARTS(?name, "nexus:")) }',
        )
        assert found == naming.get(event, set()), event


def test_the_system_and_account_records_are_admin_changes(graph: Graph):
    assert _select(graph, "SELECT ?event WHERE { ?event rdfs:subClassOf abi:AdminChange }") >= {
        f"{ABI}iam/AccountChange",
        f"{ABI}sysadmin/ResourceChange",
        f"{ABI}sysadmin/ResourceReveal",
        f"{ABI}sysadmin/JobChange",
        f"{ABI}sysadmin/AgentRunChange",
    }
    assert _select(
        graph,
        'SELECT ?event WHERE { ?action abi:iamAction "nexus:ManageSystem" . '
        "?event abi:realizesAction ?action }",
    ) == {
        f"{ABI}sysadmin/ResourceChange",
        f"{ABI}sysadmin/ResourceReveal",
        f"{ABI}sysadmin/JobChange",
        f"{ABI}sysadmin/AgentRunChange",
    }


def test_the_module_loads_every_nexus_event_ontology_into_the_schema():
    from naas_abi import NEXUS_EVENT_ONTOLOGY_FILES

    assert set(NEXUS_EVENT_ONTOLOGY_FILES) == set(nexus_event_ontology_files())
