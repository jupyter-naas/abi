"""The core services' ontologies reach the live schema graph at start (#1865):
the event types Activity records and the actions Permissions grants, queried in
SPARQL from the store itself."""

from __future__ import annotations

from pathlib import Path

from naas_abi_core.engine.engine_loaders.EngineOntologyLoader import (
    EngineOntologyLoader,
    core_ontologies,
)
from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__OxigraphEmbedded import (
    TripleStoreService__SecondaryAdaptor__OxigraphEmbedded as OxigraphEmbedded,
)
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService

ABI = "http://ontology.naas.ai/abi/"
PREFIXES = (
    f"PREFIX abi: <{ABI}>\nPREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
)


class _Module:
    def __init__(self, ontologies: list[str]) -> None:
        self.ontologies = ontologies


def _ask(store: TripleStoreService, where: str) -> bool:
    return bool(store.query(f"{PREFIXES}ASK {{ GRAPH ?g {{ {where} }} }}").askAnswer)


def _count(store: TripleStoreService, where: str) -> int:
    rows = list(
        store.query(
            f"{PREFIXES}SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH ?g {{ {where} }} }}"
        )
    )
    return int(str(rows[0][0]))  # type: ignore[index]


def test_core_ontologies_are_the_kernel_services_own_files():
    names = {Path(path).name for path in core_ontologies()}

    assert {
        "EventOntology.ttl",
        "ActionOntology.ttl",
        "EngineActionTypes.ttl",
        "ActionEventOntology.ttl",
        "KeyValueEventOntology.ttl",
        "TripleStoreEventOntology.ttl",
    } <= names
    assert all(name.endswith(".ttl") for name in names)


def test_the_store_knows_the_event_and_action_types_once_loaded(tmp_path):
    store = TripleStoreService(OxigraphEmbedded(str(tmp_path / "oxigraph")))
    module_file = tmp_path / "Module.ttl"
    module_file.write_text(
        f"@prefix abi: <{ABI}> .\n"
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
        "abi:ModuleThing a owl:Class .\n"
    )
    modules = [_Module([str(module_file)]), _Module([str(module_file)])]

    EngineOntologyLoader.load_ontologies(store, modules)  # type: ignore[arg-type]

    # The action log's events, and an action they are typed with.
    assert _ask(store, "abi:ActionPerformed rdfs:subClassOf abi:LogProcess")
    assert _ask(store, "abi:ActionDenied rdfs:subClassOf abi:LogProcess")
    assert _ask(store, f"<{ABI}action/keyvalue/Set> rdfs:subClassOf abi:ActionType")
    # An event type, linked to the action it realizes.
    assert _ask(
        store,
        f"<{ABI}keyvalue/KeyValueSet> abi:realizesAction <{ABI}action/keyvalue/Set>",
    )
    # Modules' ontologies still load.
    assert _ask(store, "abi:ModuleThing ?p ?o")

    # Idempotent: a second start writes nothing new.
    before = _count(store, "?s ?p ?o")
    EngineOntologyLoader.load_ontologies(store, modules)  # type: ignore[arg-type]
    assert _count(store, "?s ?p ?o") == before
