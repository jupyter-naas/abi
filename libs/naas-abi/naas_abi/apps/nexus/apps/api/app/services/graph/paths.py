"""The paths between two individuals of the readable graphs, by a bounded search (#2027).

A path is a chain of asserted triples: it says that they are written in the graphs, never
that one individual acts on another.

The search grows from both ends, one hop at a time, always on the side that costs less to
read, so the shortest paths come first and a source with tens of thousands of links is
met from its target. After ``d`` hops every path of ``d`` hops lies in what was read.
Nothing is unbounded: the links of an individual are counted first, no further than the
search needs, then read whole when they are few and under a ``LIMIT`` when they are not.
The reads stop at the time limit or at the link budget.
What was left out is named in the answer (``limits``, ``hubs``): an empty answer with
limits does not say that no path exists.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import (
    NEIGHBOR_DIRECTIONS,
    QueryStore,
    _classes_of,
    _with_class_labels,
    describe_resources,
    local_name,
    rows,
    term_labels,
    values,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import GraphQuerySpecError
from naas_abi.apps.nexus.apps.api.app.services.graph.query.sparql_safe import sparql_iri

MAX_DEPTH = 5
MAX_PATHS = 50
MAX_NEIGHBOR_CAP = 1000
MAX_HUB_LIMIT = 10_000
MAX_TIMEOUT_SECONDS = 30
# Links read by one search, whatever its depth and caps.
LINK_BUDGET = 50_000
# Individuals walked while listing the paths of what was read (no query runs then).
WALK_BUDGET = 200_000
# (graph, individual) pairs read by one query. Listed as pairs in one ``VALUES``, each is an
# index lookup: Oxigraph scans the whole graph when graphs and individuals are two lists.
BATCH_PAIRS = 1000
BATCH_NODES = 100
# Hubs named in the answer (all are counted).
HUBS_NAMED = 10


@dataclass(frozen=True)
class PathSearch:
    source: str
    target: str
    max_depth: int = 3
    max_paths: int = 10
    # ``out``: every triple read from the source towards the target; ``in``: from the
    # target towards the source; ``any``: either way at each hop.
    direction: str = "any"
    predicates: tuple[str, ...] = ()
    excluded_predicates: tuple[str, ...] = ()
    # An individual with more links than this is not crossed; 0 crosses them all.
    hub_limit: int = 200
    # Links followed from one individual at one step.
    neighbor_cap: int = 200
    timeout_seconds: float = 10


class Triple(NamedTuple):
    source: str
    predicate: str
    target: str
    graph: str


@dataclass
class _Side:
    """What one end reached: ``frontier`` is what its next hop reads, ``ways`` how."""

    ways: tuple[str, ...]
    frontier: set[str]
    seen: set[str] = field(default_factory=set)


class _Finder:
    def __init__(
        self,
        store: QueryStore,
        graphs: list[str],
        search: PathSearch,
        clock: Callable[[], float],
    ) -> None:
        self.store = store
        self.graphs = graphs
        self.search = search
        self.clock = clock
        self.deadline = clock() + search.timeout_seconds
        self.ends = {search.source, search.target}
        self.batch = max(1, min(BATCH_NODES, BATCH_PAIRS // len(graphs)))
        self.degrees: dict[str, int] = {}
        # (from, to), in the order of the path -> the triples that link them.
        self.steps: dict[tuple[str, str], set[Triple]] = {}
        self.after: dict[str, set[str]] = {}
        self.before: dict[str, set[str]] = {}
        self.graph_of: dict[str, str] = {}
        self.links = 0
        self.limits: set[str] = set()

    # ── Reads ────────────────────────────────────────────────────────────────

    def _stopped(self) -> bool:
        """Whether the time or the links ran out, and says which."""
        if self.clock() >= self.deadline:
            self.limits.add("timeout")
        elif self.links >= LINK_BUDGET:
            self.limits.add("links")
        else:
            return False
        return True

    def _batches(self, nodes: Iterable[str]) -> Iterator[list[str]]:
        """``nodes`` a query at a time, until the time or the links run out."""
        ordered = sorted(nodes)
        for start in range(0, len(ordered), self.batch):
            if self._stopped():
                return
            yield ordered[start : start + self.batch]

    def _links_of(
        self, nodes: Iterable[str], sides: Iterable[str], limit: int, narrow: str = ""
    ) -> str:
        """At most ``limit`` links of ``nodes``, all together, as a ``SELECT``."""
        patterns = {
            "out": '{ ?node ?p ?other . BIND("out" AS ?dir) }',
            "in": '{ ?other ?p ?node . BIND("in" AS ?dir) }',
        }
        pairs = " ".join(
            f"({sparql_iri(graph)} {sparql_iri(node)})" for node in nodes for graph in self.graphs
        )
        return f"""SELECT ?node ?dir ?p ?other ?g WHERE {{
            VALUES (?g ?node) {{ {pairs} }}
            GRAPH ?g {{
                {" UNION ".join(patterns[side] for side in sides)}
                FILTER(isIRI(?other) && ?p != rdf:type) {narrow}
                FILTER NOT EXISTS {{ ?other a owl:Class }}
            }}
        }} LIMIT {int(limit)}"""

    def _narrow(self) -> str:
        """The predicates asked for, as filters on ``?p``."""
        found = ""
        for operator, predicates in (
            ("IN", self.search.predicates),
            ("NOT IN", self.search.excluded_predicates),
        ):
            if predicates:
                found += f"FILTER(?p {operator} ({', '.join(map(sparql_iri, predicates))})) "
        return found

    def _probe(self, nodes: Iterable[str]) -> None:
        """How many links each individual has, counted no further than ``enough``."""
        enough = max(self.search.hub_limit, self.search.neighbor_cap) + 1
        for batch in self._batches(set(nodes) - self.degrees.keys()):
            while batch and not self._stopped():
                limit = enough * len(batch)
                counted = {
                    str(row["node"]): int(row["n"])
                    for row in rows(
                        self.store,
                        f"""SELECT ?node (COUNT(*) AS ?n) WHERE {{
                            {{ {self._links_of(batch, ("out", "in"), limit)} }}
                        }} GROUP BY ?node""",
                    )
                }
                if sum(counted.values()) < limit:
                    self.degrees.update({node: counted.get(node, 0) for node in batch})
                    break
                # The limit cut the count: one individual at least has ``enough`` links.
                # Those are known; the others are counted again without them.
                large = {node: n for node, n in counted.items() if n >= enough}
                self.degrees.update(large)
                batch = [node for node in batch if node not in large]

    def _add(self, triple: Triple) -> None:
        source, target = triple.source, triple.target
        if source == target:
            return
        for node in (source, target):
            self.graph_of[node] = min(self.graph_of.get(node, triple.graph), triple.graph)
        ways = []
        if self.search.direction != "in":
            ways.append((source, target))
        if self.search.direction != "out":
            ways.append((target, source))
        for start, end in ways:
            self.steps.setdefault((start, end), set()).add(triple)
            self.after.setdefault(start, set()).add(end)
            self.before.setdefault(end, set()).add(start)

    def _direct(self) -> None:
        """The triples between the two ends, read exactly: both may have more links than
        one step follows."""
        source, target = sparql_iri(self.search.source), sparql_iri(self.search.target)
        found = rows(
            self.store,
            f"""
            SELECT ?g ?p ?out WHERE {{ {values(self.graphs)} GRAPH ?g {{
                {{ {source} ?p {target} . BIND(true AS ?out) }}
                UNION {{ {target} ?p {source} . BIND(false AS ?out) }}
                FILTER(?p != rdf:type) {self._narrow()}
            }} }} LIMIT {int(self.search.neighbor_cap)}
        """,
        )
        for row in found:
            ends = (self.search.source, self.search.target)
            start, end = ends if str(row["out"]).lower() == "true" else ends[::-1]
            self._add(Triple(start, str(row["p"]), end, str(row["g"])))

    def _expand(self, side: _Side) -> None:
        """One hop further on this side: the links of its frontier, hubs left out."""
        cap = self.search.neighbor_cap
        side.seen |= side.frontier
        reached: set[str] = set()
        for batch in self._batches(side.frontier):
            self._probe(batch)
            read = [node for node in batch if node in self.degrees and self._crossable(node)]
            few = [node for node in read if self.degrees[node] <= cap]
            # Individuals with few links are read together, the others one by one, each
            # under its own limit.
            for nodes in ([few] if few else []) + [[n] for n in read if self.degrees[n] > cap]:
                if self._stopped():
                    break
                limit = cap * len(nodes)
                found = rows(
                    self.store, self._links_of(nodes, side.ways, limit + 1, self._narrow())
                )
                if len(found) > limit:
                    self.limits.add("neighbors")
                for row in found[:limit]:
                    node, other = str(row["node"]), str(row["other"])
                    ends = (node, other) if str(row["dir"]) == "out" else (other, node)
                    self._add(Triple(ends[0], str(row["p"]), ends[1], str(row["g"])))
                    reached.add(other)
                self.links += len(found)
        # A path stops at its ends: neither is crossed, so neither is read again.
        side.frontier = reached - side.seen - self.ends

    # ── The search ───────────────────────────────────────────────────────────

    def _is_hub(self, node: str) -> bool:
        limit = self.search.hub_limit
        return bool(limit) and node not in self.ends and self.degrees.get(node, 0) > limit

    def _crossable(self, node: str) -> bool:
        """An end, or an individual known not to be a hub."""
        if not self.search.hub_limit or node in self.ends:
            return True
        return node in self.degrees and not self._is_hub(node)

    def _cost(self, side: _Side) -> int:
        self._probe(side.frontier)
        cap = self.search.neighbor_cap
        return sum(
            min(self.degrees.get(node, cap), cap)
            for node in side.frontier
            if not self._is_hub(node)
        )

    def _cheaper(self, one: _Side, two: _Side) -> _Side:
        small, large = sorted((one, two), key=lambda side: len(side.frontier))
        cost = self._cost(small)
        # An individual reached has one link at least: no need to count a large frontier.
        if len(large.frontier) >= cost or cost <= self._cost(large):
            return small
        return large

    def _distances(self, start: str, links: dict[str, set[str]], depth: int) -> dict[str, int]:
        found = {start: 0}
        layer = [start]
        for hop in range(1, depth + 1):
            following = []
            for node in layer:
                if self._is_hub(node):
                    continue
                for other in links.get(node, ()):
                    if other not in found:
                        found[other] = hop
                        following.append(other)
            layer = following
        return found

    def _walk(self, length: int, wanted: int) -> list[tuple[str, ...]]:
        """The paths of exactly ``length`` hops in what was read, ``wanted`` at most. No
        individual comes twice in a path, so a cycle is never followed round."""
        source, target = self.search.source, self.search.target
        from_source = self._distances(source, self.after, length)
        if from_source.get(target, length + 1) > length:
            return []
        to_target = self._distances(target, self.before, length)
        if self.search.hub_limit:
            # Individuals where the two sides met were reached, not read: hubs or not?
            self._probe(
                node
                for node, hops in from_source.items()
                if node not in self.ends and hops + to_target.get(node, length) <= length
            )
        # Each individual's next ones that still lead to the target, sorted once.
        leads: dict[str, list[str]] = {}
        found: list[tuple[str, ...]] = []
        budget = WALK_BUDGET
        pending = [(source,)]
        while pending and len(found) < wanted:
            budget -= 1
            if budget < 0:
                self.limits.add("links")
                break
            path = pending.pop()
            left = length - len(path) + 1
            last = path[-1]
            if last not in leads:
                leads[last] = sorted(
                    (
                        node
                        for node in self.after.get(last, ())
                        if node == target or (node in to_target and self._crossable(node))
                    ),
                    reverse=True,
                )
            for node in leads[last]:
                if node == target:
                    if left == 1:
                        found.append((*path, node))
                elif to_target[node] < left and node not in path:
                    pending.append((*path, node))
        return found

    def run(self) -> list[tuple[str, ...]]:
        """The paths, shortest first, one more than asked for when there are more."""
        self._direct()
        ways = {
            "any": (("out", "in"), ("out", "in")),
            "out": (("out",), ("in",)),
            "in": (("in",), ("out",)),
        }[self.search.direction]
        one = _Side(ways[0], {self.search.source})
        two = _Side(ways[1], {self.search.target})
        found: list[tuple[str, ...]] = []
        for depth in range(1, self.search.max_depth + 1):
            # An end with nothing further to read: every path from it was read.
            if one.frontier and two.frontier:
                self._expand(self._cheaper(one, two))
            found += self._walk(depth, self.search.max_paths + 1 - len(found))
            if len(found) > self.search.max_paths or self.limits & {"timeout", "links"}:
                break
        return found

    def hubs(self) -> list[str]:
        """The individuals met and not crossed for their links, the most linked first."""
        return sorted(
            (node for node in self.degrees if self._is_hub(node)),
            key=lambda node: (-self.degrees[node], node),
        )


def _check(search: PathSearch) -> None:
    if search.direction not in NEIGHBOR_DIRECTIONS:
        raise GraphQuerySpecError(f"Unknown direction: {search.direction}")
    if search.source == search.target:
        raise GraphQuerySpecError("The source and the target must be two individuals")
    for iri in (
        search.source,
        search.target,
        *search.predicates,
        *search.excluded_predicates,
    ):
        sparql_iri(iri)
    for name, value, low, high in (
        ("max_depth", search.max_depth, 1, MAX_DEPTH),
        ("max_paths", search.max_paths, 1, MAX_PATHS),
        ("hub_limit", search.hub_limit, 0, MAX_HUB_LIMIT),
        ("neighbor_cap", search.neighbor_cap, 1, MAX_NEIGHBOR_CAP),
        ("timeout_seconds", search.timeout_seconds, 1, MAX_TIMEOUT_SECONDS),
    ):
        if not low <= value <= high:
            raise GraphQuerySpecError(f"{name} must be between {low} and {high}")


def find_paths(
    store: QueryStore,
    graphs: list[str],
    search: PathSearch,
    schema_uri: str,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """The paths from ``search.source`` to ``search.target`` in ``graphs`` (the caller's
    readable ones), shortest first.

    A path is a sequence of individuals; each hop carries every triple read between its
    two individuals, with the graph that holds it. ``limits`` says what cut the search:
    ``paths`` (there are more), ``neighbors`` (an individual had more links than one step
    follows), ``links`` or ``timeout`` (the search stopped before its end). ``hubs`` are
    the individuals met and not crossed, ``hub_count`` how many. ``rdf:type``, literal
    objects and the classes an individual names are not relations."""
    _check(search)
    result: dict[str, Any] = {
        "source": search.source,
        "target": search.target,
        "paths": [],
        "individuals": [],
        "hubs": [],
        "hub_count": 0,
        "limits": [],
    }
    if not graphs:
        return result
    finder = _Finder(store, graphs, search, clock)
    paths = finder.run()
    if len(paths) > search.max_paths:
        paths = paths[: search.max_paths]
        finder.limits.add("paths")
    hubs = finder.hubs()
    hops = [[sorted(finder.steps[pair]) for pair in itertools.pairwise(path)] for path in paths]
    # A hub was reached by a link, a path's individual lies on one: each has its graph.
    on_paths = sorted({node for path in paths for node in path})
    resources = describe_resources(
        store, [(finder.graph_of[node], node) for node in (*on_paths, *hubs[:HUBS_NAMED])]
    )
    names = term_labels(
        store,
        {triple.predicate for path in hops for hop in path for triple in hop}
        | _classes_of(resources),
        graphs,
        schema_uri,
    )
    described = _with_class_labels(resources, names)
    result["paths"] = [
        {
            "nodes": list(path),
            "hops": [
                [
                    {
                        "graph_uri": triple.graph,
                        "source": triple.source,
                        "target": triple.target,
                        "predicate": triple.predicate,
                        "label": names.get(triple.predicate, local_name(triple.predicate)),
                    }
                    for triple in hop
                ]
                for hop in path_hops
            ],
        }
        for path, path_hops in zip(paths, hops, strict=True)
    ]
    result["individuals"] = described[: len(on_paths)]
    result["hubs"] = described[len(on_paths) :]
    result["hub_count"] = len(hubs)
    result["limits"] = sorted(finder.limits)
    return result
