from naas_abi_core.services.triple_store.adaptors.secondary.base.sparql_batches import (
    blank_node_units,
    byte_batches,
)
from rdflib import BNode, Literal, URIRef

EX = "http://example.org/"


def _iri(name: str) -> URIRef:
    return URIRef(EX + name)


def test_a_triple_without_blank_nodes_is_a_unit_of_its_own():
    a = (_iri("a"), _iri("p"), Literal(1))
    b = (_iri("b"), _iri("p"), Literal(2))

    assert sorted(blank_node_units([a, b])) == sorted([[a], [b]])


def test_triples_sharing_a_blank_node_directly_or_through_a_chain_are_one_unit():
    # An RDF list: x owl:unionOf (A B), linked through three blank nodes.
    head, rest, restriction = BNode(), BNode(), BNode()
    rdf = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
    nil = URIRef(rdf + "nil")
    linked = [
        (_iri("x"), _iri("unionOf"), head),
        (head, URIRef(rdf + "first"), _iri("A")),
        (head, URIRef(rdf + "rest"), rest),
        (rest, URIRef(rdf + "first"), _iri("B")),
        (rest, URIRef(rdf + "rest"), nil),
    ]
    other = [
        (_iri("y"), _iri("subClassOf"), restriction),
        (restriction, _iri("onProperty"), _iri("q")),
    ]
    ground = (_iri("z"), _iri("p"), _iri("w"))

    units = blank_node_units([*linked, ground, *other])

    assert sorted(map(sorted, units)) == sorted(
        [sorted(linked), sorted(other), [ground]]
    )


def test_batches_hold_whole_items_up_to_the_limit_and_a_larger_item_goes_alone():
    items = ["aaa", "bbb", "cc", "dddddddd", "e"]

    batches = list(byte_batches(items, len, limit=6))

    assert batches == [["aaa", "bbb"], ["cc"], ["dddddddd"], ["e"]]
    assert [item for batch in batches for item in batch] == items


def test_no_items_no_batch():
    assert list(byte_batches([], len, limit=10)) == []
