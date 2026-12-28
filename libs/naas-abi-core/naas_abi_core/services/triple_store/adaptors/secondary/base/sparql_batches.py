"""Cut a write into SPARQL Update requests of a bounded size, blank nodes kept.

A store gives fresh blank nodes to each request: ``_:b`` in two ``INSERT DATA``
requests is two different nodes. So the triples that share a blank node,
directly or through a chain of them (an OWL restriction, an RDF list), form one
unit, and a unit is always sent whole, in one request. The triple store
snapshot restore groups its triples the same way (#1738).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import TypeVar

from naas_abi_core.services.triple_store.TripleStorePorts import Triple
from rdflib import BNode

T = TypeVar("T")


def blank_node_units(triples: Iterable[Triple]) -> list[list[Triple]]:
    """Each triple without a blank node alone, then the triples connected
    through blank nodes together (union-find over the blank nodes)."""
    ground: list[list[Triple]] = []
    parent: dict[BNode, BNode] = {}
    linked: list[tuple[BNode, Triple]] = []

    def find(node: BNode) -> BNode:
        root = parent.setdefault(node, node)
        while root != parent[root]:
            root = parent[root]
        while node != root:
            parent[node], node = root, parent[node]
        return root

    for triple in triples:
        nodes = [term for term in triple if isinstance(term, BNode)]
        if not nodes:
            ground.append([triple])
            continue
        first = find(nodes[0])
        for other in nodes[1:]:
            root = find(other)
            if root != first:
                parent[root] = first
        linked.append((nodes[0], triple))

    groups: dict[BNode, list[Triple]] = {}
    for node, triple in linked:
        groups.setdefault(find(node), []).append(triple)
    return ground + list(groups.values())


def byte_batches(
    items: Iterable[T], size_of: Callable[[T], int], limit: int
) -> Iterator[list[T]]:
    """Whole items, in order, up to ``limit`` bytes per batch; an item larger
    than ``limit`` goes alone."""
    batch: list[T] = []
    size = 0
    for item in items:
        item_size = size_of(item)
        if batch and size + item_size > limit:
            yield batch
            batch, size = [], 0
        batch.append(item)
        size += item_size
    if batch:
        yield batch
