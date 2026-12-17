import gzip
import io

import pytest
from naas_abi_core.services.triple_store_snapshot.adapters.secondary.SnapshotCodecNQuadsGzip import (
    SnapshotCodecNQuadsGzip,
)
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import RDF, XSD
from rdflib.plugins.parsers.ntriples import ParseError

EX = "http://example.org/"
G = URIRef("http://example.org/graph/acme")


def sample() -> Graph:
    graph = Graph()
    s = URIRef(EX + "s")
    p = URIRef(EX + "p")
    restriction, inner = BNode(), BNode()
    graph.add((s, p, Literal("plain")))
    graph.add((s, p, Literal("bonjour", lang="fr")))
    graph.add((s, p, Literal("en-GB", lang="en-gb")))
    graph.add((s, p, Literal("42", datatype=XSD.integer)))
    graph.add((s, p, Literal("2026-12-02", datatype=XSD.date)))
    graph.add((s, p, Literal("x", datatype=URIRef(EX + "custom"))))
    graph.add((s, p, Literal('quote " backslash \\ tab \t newline \n return \r end')))
    graph.add((s, p, Literal("unicode é 漢字 🚀")))
    graph.add((s, p, Literal("explicit string", datatype=XSD.string)))
    graph.add((URIRef(EX + "é/space%20"), p, URIRef(EX + "o")))
    graph.add((s, RDF.type, restriction))
    graph.add((restriction, p, inner))
    graph.add((inner, p, Literal("deep")))
    graph.add((BNode("not a valid label!"), p, s))
    return graph


def roundtrip(graph: Graph) -> tuple[bytes, Graph]:
    codec = SnapshotCodecNQuadsGzip()
    sink = io.BytesIO()
    count = codec.write(G, iter(graph), sink)
    assert count == len(graph)
    data = sink.getvalue()
    read = Graph()
    for triple in codec.read(io.BytesIO(data)):
        read.add(triple)
    return data, read


def test_a_graph_reads_back_the_same_literals_languages_datatypes_and_blank_nodes():
    graph = sample()
    _, read = roundtrip(graph)
    assert len(read) == len(graph)
    assert isomorphic(graph, read)


def test_the_file_is_gzip_n_quads_naming_the_graph_on_each_line():
    data, _ = roundtrip(sample())
    lines = gzip.decompress(data).decode("utf-8").splitlines()
    assert len(lines) == len(sample())
    assert all(line.endswith(f" <{G}> .") for line in lines)
    # One statement per line: a newline inside a literal is escaped.
    assert any("\\n" in line for line in lines)
    # Any N-Quads reader takes it.
    from rdflib import Dataset

    dataset = Dataset()
    dataset.parse(data=gzip.decompress(data).decode("utf-8"), format="nquads")
    assert len(dataset.graph(G)) == len(sample())


def test_the_same_triples_give_the_same_bytes():
    graph = sample()
    codec = SnapshotCodecNQuadsGzip()
    first, second = io.BytesIO(), io.BytesIO()
    triples = sorted(graph)
    codec.write(G, triples, first)
    codec.write(G, triples, second)
    assert first.getvalue() == second.getvalue()


def test_a_blank_node_keeps_its_identity_across_the_whole_file():
    graph = Graph()
    shared = BNode()
    for i in range(5000):
        graph.add((shared, URIRef(EX + "p"), Literal(i)))
    _, read = roundtrip(graph)
    assert len({s for s, _, _ in read}) == 1


def test_a_damaged_line_is_refused():
    codec = SnapshotCodecNQuadsGzip()
    data = gzip.compress(b"<http://example.org/s> <http://example.org/p> oops .\n")
    with pytest.raises(ParseError):
        list(codec.read(io.BytesIO(data)))
