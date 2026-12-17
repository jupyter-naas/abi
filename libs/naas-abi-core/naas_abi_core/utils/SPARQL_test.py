"""SPARQLUtils builds no query from an unchecked IRI or an unescaped literal."""

from __future__ import annotations

from typing import Annotated, Any

import pytest
from pydantic import BaseModel, Field, ValidationError
from rdflib import Graph, Literal, URIRef

from naas_abi_core.services.triple_store.TripleStorePorts import Exceptions
from naas_abi_core.utils.Graph import URI_REGEX
from naas_abi_core.utils.SPARQL import SPARQLUtils

UUID = "a25ef0cc-56cf-458a-88c0-fabccb69e9b7"
VALID = f"http://ontology.naas.ai/abi/{UUID}"
# Closes the IRI, adds a SERVICE to the metadata endpoint, and comments out
# the rest; the UUID at the end satisfies an unanchored pattern.
PAYLOAD = (
    "http://x> ?p0 ?o0 } WHERE { { SERVICE <http://169.254.169.254/latest> "
    '{ ?x ?p0 ?o0 } FILTER(STR(?x) != """) #http://ontology.naas.ai/a/' + UUID
)


class _Parameters(BaseModel):
    uri: Annotated[str, Field(pattern=URI_REGEX)]


class _Store:
    def __init__(self) -> None:
        self.queries: list[str] = []

    def query(self, query: str) -> Any:
        self.queries.append(query)
        return Graph().query("SELECT * WHERE { ?s ?p ?o } LIMIT 0")


@pytest.mark.parametrize(
    "uri",
    [
        PAYLOAD,
        f"{VALID}> . ?s ?p ?o",
        f" {VALID}",
        f"{VALID}\n",
        f"http://ontology.naas.ai/a b/{UUID}",
        f"http://ontology.naas.ai/a>b/{UUID}",
        f"http://evil.example/http://ontology.naas.ai/abi/{UUID}",
    ],
)
def test_the_uri_pattern_takes_one_whole_iri(uri: str) -> None:
    with pytest.raises(ValidationError):
        _Parameters(uri=uri)


@pytest.mark.parametrize("uri", [VALID, f"http://ontology.naas.ai/test/nested/{UUID}"])
def test_the_uri_pattern_takes_an_ontology_individual(uri: str) -> None:
    assert _Parameters(uri=uri).uri == uri


@pytest.mark.parametrize(
    "call",
    [
        lambda utils, uri: utils.get_subject_graph(uri, 2, [VALID]),
        lambda utils, uri: utils.get_subject_graph(VALID, 1, [uri]),
        lambda utils, uri: utils.get_class_uri_from_individual_uri(uri),
        lambda utils, uri: utils.get_rdfs_label_from_individual_uri(uri),
        lambda utils, uri: utils.get_identifier("x", URIRef(uri)),
        lambda utils, uri: utils.get_identifiers(URIRef(uri)),
        lambda utils, uri: utils.get_identifiers(class_uri=URIRef(uri)),
    ],
)
def test_no_query_runs_for_a_name_that_is_no_iri(call: Any) -> None:
    store = _Store()
    with pytest.raises(Exceptions.InvalidRequest):
        call(SPARQLUtils(store), PAYLOAD)  # type: ignore[arg-type]
    assert store.queries == []


def test_a_subject_graph_query_names_the_iri_as_given() -> None:
    store = _Store()
    SPARQLUtils(store).get_subject_graph(VALID, 2, [VALID])  # type: ignore[arg-type]
    (query,) = store.queries
    assert f"<{VALID}> ?p0 ?o0 ." in query


def test_an_identifier_stays_inside_its_literal() -> None:
    graph = Graph()
    subject = URIRef(VALID)
    predicate = URIRef("http://ontology.naas.ai/abi/unique_id")
    graph.add((subject, predicate, Literal("plain")))
    utils = SPARQLUtils(_Store())  # type: ignore[arg-type]

    assert utils.get_identifier("plain", graph=graph) == subject
    # Unescaped, the quote closes the literal and adds a pattern of its own:
    # the query parses and finds the subject of "plain".
    assert utils.get_identifier('plain" . ?s ?p "plain', graph=graph) is None
    assert utils.get_identifier("x' \\ \n", graph=graph) is None
