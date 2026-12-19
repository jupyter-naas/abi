"""N-Quads, gzip-compressed: the snapshot codec.

One line per triple, with the graph as the fourth term, so a file is a valid
N-Quads document any tool reads (``zcat graph.nq.gz | riot``). Terms are written
here rather than with ``Node.n3()``, which writes Turtle (long strings in
triple quotes, prefixed names) where N-Quads needs one line per statement.

Reading parses line by line with rdflib's N-Triples parser (the graph term is
read and dropped: a file holds one graph). A blank node label maps to one fresh
``BNode`` for the whole file, so blank nodes keep their identity within a graph.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import re
from collections.abc import Iterable, Iterator
from typing import Any, BinaryIO

from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotPorts import (
    ISnapshotCodec,
    Triple,
)
from rdflib import BNode, Literal, URIRef
from rdflib.plugins.parsers.ntriples import (
    ParseError,
    W3CNTriplesParser,
    r_tail,
    r_wspace,
    r_wspaces,
)
from rdflib.term import Node

_IRI_ESCAPES = {c: f"\\u{ord(c):04X}" for c in '<>"{}|^`\\'}
_IRI_UNSAFE = re.compile(r'[\x00-\x20<>"{}|^`\\]')
_LITERAL_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r"}
_LITERAL_UNSAFE = re.compile(r'[\\"\n\r]')
_BNODE_LABEL = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_.-]*[A-Za-z0-9_-])?")


def _iri(value: str) -> str:
    escaped = _IRI_UNSAFE.sub(
        lambda m: _IRI_ESCAPES.get(m.group(), f"\\u{ord(m.group()):04X}"), value
    )
    return f"<{escaped}>"


def _bnode(node: BNode) -> str:
    label = str(node)
    if not _BNODE_LABEL.fullmatch(label):
        label = "b" + hashlib.sha1(label.encode("utf-8")).hexdigest()[:24]
    return f"_:{label}"


def _literal(node: Literal) -> str:
    text = _LITERAL_UNSAFE.sub(lambda m: _LITERAL_ESCAPES[m.group()], str(node))
    if node.language:
        return f'"{text}"@{node.language}'
    if node.datatype is not None:
        return f'"{text}"^^{_iri(str(node.datatype))}'
    return f'"{text}"'


def term(node: Node) -> str:
    """A term as N-Triples/N-Quads write it."""
    if isinstance(node, URIRef):
        return _iri(str(node))
    if isinstance(node, BNode):
        return _bnode(node)
    if isinstance(node, Literal):
        return _literal(node)
    raise ValueError(f"Not an RDF term: {node!r}")


class _Collect:
    """The parser's sink: the triple of the line just parsed."""

    def __init__(self) -> None:
        self.parsed: list[Triple] = []

    def triple(self, s: Any, p: Any, o: Any) -> None:
        self.parsed.append((s, p, o))


class _QuadLineParser(W3CNTriplesParser):
    """rdflib's N-Triples line parser with the optional fourth (graph) term of
    N-Quads, read and dropped."""

    def parseline(self, bnode_context: Any = None) -> None:
        self.eat(r_wspace)
        if (not self.line) or self.line.startswith("#"):
            return
        subject = self.subject(bnode_context)
        self.eat(r_wspaces)
        predicate = self.predicate()
        self.eat(r_wspaces)
        obj = self.object(bnode_context)
        self.eat(r_wspace)
        if not self.peek("."):
            # The graph term: an IRI or a blank node.
            if not (self.uriref() or self.nodeid(bnode_context)):
                raise ParseError(f"Invalid graph term: {self.line}")
        self.eat(r_tail)
        if self.line:
            raise ParseError(f"Trailing garbage: {self.line}")
        self.sink.triple(subject, predicate, obj)


class SnapshotCodecNQuadsGzip(ISnapshotCodec):
    name = "n-quads+gzip"
    extension = ".nq.gz"

    def __init__(self, *, compresslevel: int = 6) -> None:
        self.compresslevel = compresslevel

    def write(self, graph: URIRef, triples: Iterable[Triple], sink: BinaryIO) -> int:
        count = 0
        graph_term = " " + _iri(str(graph)) + " .\n"
        # mtime=0: the same triples in the same order give the same bytes.
        with gzip.GzipFile(
            fileobj=sink, mode="wb", compresslevel=self.compresslevel, mtime=0
        ) as compressed:
            text = io.TextIOWrapper(compressed, encoding="utf-8", newline="\n")
            for s, p, o in triples:
                text.write(f"{term(s)} {term(p)} {term(o)}{graph_term}")
                count += 1
            text.flush()
            # Leave ``compressed`` (and the caller's sink) open: the ``with`` closes
            # the gzip stream, which writes its trailer; the sink stays the caller's.
            text.detach()
        return count

    def read(self, source: BinaryIO) -> Iterator[Triple]:
        sink = _Collect()
        parser = _QuadLineParser(sink=sink)  # type: ignore[arg-type]
        with gzip.GzipFile(fileobj=source, mode="rb") as compressed:
            text = io.TextIOWrapper(compressed, encoding="utf-8", newline="")
            parser.file = text  # type: ignore[assignment]
            parser.buffer = ""
            while True:
                line = parser.readline()
                if line is None:
                    break
                parser.line = line
                try:
                    parser.parseline()
                except ParseError as exc:
                    raise ParseError(f"Invalid line: {line[:200]}") from exc
                if sink.parsed:
                    yield from sink.parsed
                    sink.parsed.clear()
