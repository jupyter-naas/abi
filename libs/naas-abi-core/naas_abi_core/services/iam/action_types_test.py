"""IAM actions as ontology process types, and the event types they record
(docs/adr/20261209_activity_permissions_bridge.md, #1863).

The taxonomy is generated from the registered catalogs and committed; these
tests fail when it is stale, and prove both directions of ``abi:realizesAction``
with SPARQL: which event types an action records, and which action an event
type realizes."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from rdflib import OWL, RDF, RDFS, Graph, Literal, URIRef
from rdflib.query import ResultRow

from naas_abi_core.services.iam import action_types
from naas_abi_core.services.iam.action_types import (
    ACTION_NAMESPACE,
    ACTION_ONTOLOGY_FILE,
    ACTION_TYPE,
    ENGINE_ACTION_TYPES_FILE,
    REALIZES_ACTION,
    action_iri,
    engine_catalogs,
    event_ontology_files,
    render_engine_action_types,
)
from naas_abi_core.services.iam.adapters.iam_nats_codec import (
    catalog_from_pb,
    catalog_to_pb,
)
from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    CatalogError,
    ResourceType,
    service_action,
)

ABI = "http://ontology.naas.ai/abi/"
LOG_PROCESS = URIRef(f"{ABI}LogProcess")
BFO_PROCESS = URIRef("http://purl.obolibrary.org/obo/BFO_0000015")
PREFIXES = f"PREFIX abi: <{ABI}>\nPREFIX rdfs: <{RDFS}>\n"

# Event types no catalog action authorizes, so they realize none (yet): the
# bus has no catalog (an internal transport, not enforced), and no action
# guards ``TripleStoreService.remove_schema``. The coverage gate (#1867) and
# its gaps (#1868) decide what becomes of them.
UNLINKED = {
    f"{ABI}bus/BusMessagePublished",
    f"{ABI}bus/BusMessageEnqueued",
    f"{ABI}bus/BusError",
    f"{ABI}triple_store/SchemaRemoved",
}
# IAM's own records of enforcement (#1865), which name the action instead: an
# ActionPerformed is typed with its action class, an ActionDenied names the
# action it refused (``abi:actionClass``). Neither realizes one action type.
ACTION_RECORDS = {f"{ABI}ActionPerformed", f"{ABI}ActionDenied"}
# What every administration change record carries (#1866): its subclasses realize
# the actions; it is recorded itself only for an earlier release's operation no
# subclass names (the audit_logs copy), which realizes no action.
GENERIC = {f"{ABI}AdminChange"}


@pytest.fixture(scope="module")
def graph() -> Graph:
    """What the triple store holds once the ontologies are loaded."""
    found = Graph()
    for path in (
        ACTION_ONTOLOGY_FILE,
        ENGINE_ACTION_TYPES_FILE,
        *event_ontology_files(),
    ):
        found.parse(path, format="turtle")
    return found


def _registered() -> list[tuple[ActionCatalog, ActionSpec]]:
    return [(c, a) for c in engine_catalogs() for a in c.actions]


def _select(graph: Graph, query: str) -> set[str]:
    return {str(cast(ResultRow, row)[0]) for row in graph.query(PREFIXES + query)}


def _log_processes(graph: Graph) -> set[str]:
    """Every LogProcess class, its subclasses' subclasses included."""
    return _select(
        graph, "SELECT ?event WHERE { ?event rdfs:subClassOf+ abi:LogProcess }"
    )


# --- the IRI scheme and the ontology ----------------------------------------


def test_an_action_is_named_abi_action_service_action():
    assert action_iri("keyvalue", "Set") == f"{ABI}action/keyvalue/Set"
    assert ACTION_NAMESPACE == f"{ABI}action/"


def test_action_type_is_a_bfo_process_and_realizes_action_an_annotation():
    ontology = Graph().parse(ACTION_ONTOLOGY_FILE, format="turtle")
    assert (URIRef(ACTION_TYPE), RDF.type, OWL.Class) in ontology
    assert (URIRef(ACTION_TYPE), RDFS.subClassOf, BFO_PROCESS) in ontology
    assert (URIRef(REALIZES_ACTION), RDF.type, OWL.AnnotationProperty) in ontology
    # Class to class: no instance-level object property (OWL 2 punning).
    assert (URIRef(REALIZES_ACTION), RDF.type, OWL.ObjectProperty) not in ontology


# --- generation from the catalogs -------------------------------------------


def test_the_engine_catalogs_are_iam_and_every_kernel_catalog():
    services = [c.service for c in engine_catalogs()]
    assert services == sorted(services)
    assert {"iam", "module", "keyvalue", "triple_store", "event"} <= set(services)
    assert len(services) == len(set(services))


def test_the_committed_action_types_are_those_of_the_catalogs():
    committed = ENGINE_ACTION_TYPES_FILE.read_text(encoding="utf-8")
    assert committed == render_engine_action_types(), (
        "EngineActionTypes.ttl is stale: regenerate it with "
        "`python -m naas_abi_core.services.iam.action_types`"
    )


def test_every_registered_action_is_an_action_type(graph: Graph):
    classes = {
        str(c)
        for c in graph.subjects(RDFS.subClassOf, URIRef(ACTION_TYPE))
        if str(c).startswith(ACTION_NAMESPACE)
    }
    expected = {action_iri(c.service, a.name) for c, a in _registered()}
    assert classes == expected
    for catalog, spec in _registered():
        iri = URIRef(action_iri(catalog.service, spec.name))
        assert (iri, RDF.type, OWL.Class) in graph
        assert (
            iri,
            URIRef(f"{ABI}iamAction"),
            Literal(catalog.qualified(spec.name)),
        ) in graph
        assert (iri, URIRef(f"{ABI}actionLevel"), Literal(spec.level)) in graph


def test_rendering_is_stable_whatever_the_order_of_the_catalogs():
    catalogs = engine_catalogs()
    assert action_types.render_action_types(
        catalogs, action_types.ENGINE_FILE
    ) == action_types.render_action_types(
        tuple(reversed(catalogs)), action_types.ENGINE_FILE
    )


def test_a_description_with_quotes_stays_valid_turtle():
    catalog = ActionCatalog(
        service="demo",
        version=1,
        resource_types=(ResourceType("thing"),),
        actions=(
            service_action(
                "Do", "write", ("thing",), description='Say "hi"\nthen go \\ away'
            ),
        ),
    )
    text = action_types.render_action_types((catalog,), action_types.ENGINE_FILE)
    parsed = Graph().parse(data=text, format="turtle")
    assert (
        URIRef(action_iri("demo", "Do")),
        RDFS.subClassOf,
        URIRef(ACTION_TYPE),
    ) in parsed
    assert Literal('Say "hi"\nthen go \\ away', lang="en") in set(
        parsed.objects(URIRef(action_iri("demo", "Do")), RDFS.comment)
    )


# --- both directions, in SPARQL ---------------------------------------------


def test_an_action_answers_which_event_types_it_records(graph: Graph):
    assert _select(
        graph,
        "SELECT ?event WHERE { ?event abi:realizesAction "
        f"<{action_iri('keyvalue', 'Set')}> }}",
    ) == {f"{ABI}keyvalue/KeyValueSet", f"{ABI}keyvalue/KeyValueError"}
    # By its qualified name, as Permissions names it.
    assert _select(
        graph,
        'SELECT ?event WHERE { ?action abi:iamAction "source_control:Merge" . '
        "?event abi:realizesAction ?action }",
    ) == {
        f"{ABI}source_control/ProposalMerged",
        f"{ABI}source_control/ProposalMergeBlocked",
    }


def test_an_event_type_answers_which_action_it_realizes(graph: Graph):
    # An *Error class realizes the actions whose failure it records.
    assert _select(
        graph,
        "SELECT ?name WHERE { "
        f"<{ABI}keyvalue/KeyValueError> abi:realizesAction ?action . "
        "?action rdfs:subClassOf abi:ActionType ; abi:iamAction ?name }",
    ) == {
        "keyvalue:Set",
        "keyvalue:SetIfNotExists",
        "keyvalue:Delete",
        "keyvalue:DeleteIfValueMatches",
    }


def test_every_action_answers_its_spec_events_and_nothing_else(graph: Graph):
    """ActionSpec.events (code) and abi:realizesAction (ontology) agree, for
    every registered action, from the action's side."""
    for catalog, spec in _registered():
        found = _select(
            graph,
            "SELECT ?event WHERE { ?event abi:realizesAction "
            f"<{action_iri(catalog.service, spec.name)}> }}",
        )
        assert found == set(spec.events), catalog.qualified(spec.name)


def test_every_event_type_answers_the_actions_that_name_it(graph: Graph):
    """The same agreement from the event's side, for every LogProcess class."""
    naming: dict[str, set[str]] = {}
    for catalog, spec in _registered():
        for event in spec.events:
            naming.setdefault(event, set()).add(catalog.qualified(spec.name))
    for event in _log_processes(graph):
        found = _select(
            graph,
            "SELECT ?name WHERE { "
            f"<{event}> abi:realizesAction ?action . "
            "?action rdfs:subClassOf abi:ActionType ; abi:iamAction ?name }",
        )
        assert found == naming.get(event, set()), event


def test_every_spec_event_is_a_log_process(graph: Graph):
    log_processes = _log_processes(graph)
    for catalog, spec in _registered():
        assert set(spec.events) <= log_processes, catalog.qualified(spec.name)


def test_every_log_process_realizes_an_action_but_the_known_gaps(graph: Graph):
    linked = {str(s) for s in graph.subjects(URIRef(REALIZES_ACTION), None)}
    log_processes = _log_processes(graph)
    assert log_processes - linked == UNLINKED | ACTION_RECORDS | GENERIC
    assert len(log_processes) == 59
    assert len(linked) == 52


def test_the_iam_changes_realize_the_iam_actions_they_record(graph: Graph):
    """The records of an administrator's changes to IAM (#1866), one type per kind of
    change, each a kind of abi:AdminChange."""
    iam = f"{ABI}iam/"
    assert _select(
        graph, "SELECT ?event WHERE { ?event rdfs:subClassOf abi:AdminChange }"
    ) >= {
        f"{iam}{name}"
        for name in (
            "PolicyChange",
            "PolicyAttachmentChange",
            "GroupChange",
            "GroupMembershipChange",
            "ServiceAccountChange",
            "PrincipalChange",
            "ManifestApproval",
            "ViewAsSession",
        )
    }
    assert _select(
        graph,
        "SELECT ?name WHERE { "
        f"<{iam}PolicyAttachmentChange> abi:realizesAction ?action . "
        "?action abi:iamAction ?name }",
    ) == {"iam:AttachPolicy", "iam:DetachPolicy"}
    assert _select(
        graph,
        'SELECT ?event WHERE { ?action abi:iamAction "iam:ApproveManifest" . '
        "?event abi:realizesAction ?action }",
    ) == {f"{iam}ManifestApproval"}


def test_every_event_ontology_imports_the_action_ontology():
    for path in event_ontology_files():
        ontology = Graph().parse(path, format="turtle")
        if (None, URIRef(REALIZES_ACTION), None) in ontology:
            assert (
                None,
                OWL.imports,
                URIRef(f"{ABI}ActionOntology"),
            ) in ontology, Path(path).name


# --- ActionSpec.events ------------------------------------------------------


def _catalog(events: tuple[str, ...]) -> ActionCatalog:
    return ActionCatalog(
        service="demo",
        version=1,
        resource_types=(ResourceType("thing"),),
        actions=(ActionSpec("Do", "write", ("thing",), events=events),),
    )


def test_events_travel_in_the_catalog_format_and_on_the_wire():
    catalog = _catalog((f"{ABI}demo/Done", f"{ABI}demo/DoError"))
    assert catalog.to_dict()["actions"][0]["events"] == [
        f"{ABI}demo/Done",
        f"{ABI}demo/DoError",
    ]
    assert ActionCatalog.from_dict(catalog.to_dict()) == catalog
    assert ActionCatalog.from_dict(catalog.to_dict(stored=True), stored=True) == catalog
    assert catalog_from_pb(catalog_to_pb(catalog)) == catalog


def test_an_action_without_events_says_nothing_of_them():
    # What a module manifest hashes (its declared catalog) does not change.
    assert "events" not in _catalog(()).to_dict()["actions"][0]


def test_an_event_is_an_iri():
    with pytest.raises(CatalogError, match="event"):
        _catalog(("KeyValueSet",))
