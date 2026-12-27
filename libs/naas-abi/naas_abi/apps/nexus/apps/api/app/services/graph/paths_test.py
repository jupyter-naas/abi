"""The bounded path search (#2027), on an RDFLib dataset."""

from __future__ import annotations

import itertools
import re
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.graph import paths as paths_module
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import GraphQuerySpecError
from naas_abi.apps.nexus.apps.api.app.services.graph.paths import PathSearch, find_paths
from rdflib import OWL, RDF, RDFS, Dataset, Literal, URIRef

G1, G2, SCHEMA = "urn:g1", "urn:g2", "urn:schema"


def n(name: str) -> str:
    return f"urn:{name}"


class Store:
    """A dataset that keeps the queries it answers."""

    def __init__(self) -> None:
        self.data = Dataset()
        self.queries: list[str] = []

    def link(self, *triples: tuple[str, str, str], graph: str = G1) -> None:
        for source, predicate, target in triples:
            self.data.graph(URIRef(graph)).add(
                (URIRef(n(source)), URIRef(n(predicate)), URIRef(n(target)))
            )

    def query(self, query: str) -> Any:
        self.queries.append(query)
        return self.data.query(query)


@pytest.fixture
def store() -> Store:
    return Store()


def search(
    store: Store, source: str = "a", target: str = "z", graphs: list[str] | None = None, **options
):
    clock = options.pop("clock", None)
    return find_paths(
        store,
        [G1] if graphs is None else graphs,
        PathSearch(source=n(source), target=n(target), **options),
        SCHEMA,
        **({"clock": clock} if clock else {}),
    )


def chains(result: dict[str, Any]) -> list[str]:
    return ["-".join(node.removeprefix("urn:") for node in p["nodes"]) for p in result["paths"]]


def test_paths_come_shortest_first_with_their_triples(store: Store) -> None:
    store.link(("a", "knows", "b"), ("b", "worksAt", "z"), ("a", "owns", "z"))
    store.link(("a", "p", "c"), ("c", "p", "d"), ("d", "p", "z"))
    graph = store.data.graph(URIRef(G1))
    graph.add((URIRef(n("b")), RDFS.label, Literal("Bob")))
    graph.add((URIRef(n("b")), RDF.type, URIRef(n("Person"))))
    store.data.graph(URIRef(SCHEMA)).add((URIRef(n("knows")), RDFS.label, Literal("knows well")))
    result = search(store)
    assert chains(result) == ["a-z", "a-b-z", "a-c-d-z"]
    assert result["paths"][1]["hops"] == [
        [
            {
                "graph_uri": G1,
                "source": n("a"),
                "target": n("b"),
                "predicate": n("knows"),
                "label": "knows well",
            }
        ],
        [
            {
                "graph_uri": G1,
                "source": n("b"),
                "target": n("z"),
                "predicate": n("worksAt"),
                "label": "urn:worksAt",
            }
        ],
    ]
    bob = next(item for item in result["individuals"] if item["uri"] == n("b"))
    assert (bob["label"], bob["class_uri"]) == ("Bob", n("Person"))
    assert (result["limits"], result["hubs"]) == ([], [])


def test_a_hop_holds_every_triple_between_its_individuals(store: Store) -> None:
    store.link(("a", "knows", "z"), ("z", "hired", "a"))
    store.link(("a", "knows", "z"), graph=G2)
    result = search(store, graphs=[G1, G2])
    assert chains(result) == ["a-z"]
    assert [
        (r["source"], r["predicate"], r["graph_uri"]) for r in result["paths"][0]["hops"][0]
    ] == [
        (n("a"), n("knows"), G1),
        (n("a"), n("knows"), G2),
        (n("z"), n("hired"), G1),
    ]


def test_depth_bounds_the_paths(store: Store) -> None:
    store.link(("a", "p", "b"), ("b", "p", "c"), ("c", "p", "d"), ("d", "p", "z"))
    assert chains(search(store)) == []
    assert chains(search(store, max_depth=4)) == ["a-b-c-d-z"]


def test_cycles_are_not_followed_round(store: Store) -> None:
    store.link(("a", "p", "b"), ("b", "p", "c"), ("c", "p", "a"), ("c", "p", "b"), ("c", "p", "z"))
    store.link(("b", "p", "b"))
    result = search(store, max_depth=5)
    assert chains(result) == ["a-c-z", "a-b-c-z"]


def test_the_search_agrees_with_every_simple_path(store: Store) -> None:
    """Against a plain enumeration, on a small dense graph, for each depth and direction."""
    names = ["a", "b", "c", "d", "e", "z"]
    links = [
        (x, "p", y)
        for i, (x, y) in enumerate(itertools.permutations(names, 2))
        if i % 3 != 1 and {x, y} != {"a", "z"}
    ]
    store.link(*links)
    pairs = {(x, y) for x, _, y in links}
    walkable = {
        "out": lambda x, y: (x, y) in pairs,
        "in": lambda x, y: (y, x) in pairs,
        "any": lambda x, y: (x, y) in pairs or (y, x) in pairs,
    }
    for direction, step in walkable.items():
        for depth in range(1, 6):
            expected = {
                "-".join(("a", *middle, "z"))
                for size in range(depth)
                for middle in itertools.permutations(names[1:-1], size)
                if all(itertools.starmap(step, itertools.pairwise(("a", *middle, "z"))))
            }
            found = chains(search(store, max_depth=depth, max_paths=50, direction=direction))
            assert len(found) == min(len(expected), 50)
            assert set(found) <= expected
            assert found == sorted(found, key=len)


def test_direction_follows_the_triples(store: Store) -> None:
    store.link(("a", "p", "b"), ("b", "p", "z"), ("z", "p", "c"), ("c", "p", "a"))
    store.link(("a", "p", "d"), ("z", "p", "d"))
    assert chains(search(store, direction="out")) == ["a-b-z"]
    assert chains(search(store, direction="in")) == ["a-c-z"]
    assert chains(search(store)) == ["a-b-z", "a-c-z", "a-d-z"]


def test_predicates_allowed_and_excluded(store: Store) -> None:
    store.link(("a", "p", "b"), ("b", "p", "z"), ("a", "q", "c"), ("c", "q", "z"), ("a", "q", "z"))
    assert chains(search(store, predicates=(n("p"),))) == ["a-b-z"]
    assert chains(search(store, excluded_predicates=(n("p"),))) == ["a-z", "a-c-z"]


def test_types_and_literals_link_nothing(store: Store) -> None:
    graph = store.data.graph(URIRef(G1))
    for name in ("a", "z"):
        graph.add((URIRef(n(name)), RDF.type, URIRef(n("Person"))))
        graph.add((URIRef(n(name)), URIRef(n("city")), Literal("Paris")))
    assert chains(search(store)) == []


def test_no_path_goes_through_a_class(store: Store) -> None:
    # A graph that defines its terms: a service and a feature name the same action.
    store.link(("a", "hasAction", "Drop"), ("z", "gatesAction", "Drop"))
    assert chains(search(store)) == ["a-Drop-z"]
    store.data.graph(URIRef(G1)).add((URIRef(n("Drop")), RDF.type, OWL.Class))
    assert chains(search(store)) == []


def test_only_the_graphs_given_are_read(store: Store) -> None:
    store.link(("a", "p", "b"))
    store.link(("b", "p", "z"), ("a", "p", "z"), graph=G2)
    assert chains(search(store)) == []
    assert chains(search(store, graphs=[G1, G2])) == ["a-z", "a-b-z"]
    store.queries.clear()
    assert chains(search(store, graphs=[])) == []
    assert store.queries == []


def test_paths_past_the_maximum_are_said(store: Store) -> None:
    for i in range(4):
        store.link(("a", "p", f"m{i}"), (f"m{i}", "p", "z"))
    result = search(store, max_paths=3)
    assert len(result["paths"]) == 3
    assert result["limits"] == ["paths"]
    assert search(store, max_paths=4)["limits"] == []


def test_hubs_are_not_crossed_and_are_named(store: Store) -> None:
    store.link(("a", "in", "hub"), ("z", "in", "hub"), ("a", "p", "b"), ("b", "p", "z"))
    store.link(*((f"x{i}", "in", "hub") for i in range(5)))
    result = search(store, hub_limit=4)
    assert chains(result) == ["a-b-z"]
    assert [hub["uri"] for hub in result["hubs"]] == [n("hub")]
    assert result["hub_count"] == 1
    # Its links count whatever the filters: the hub is the individual, not the search.
    assert chains(search(store, hub_limit=4, predicates=(n("in"),))) == []
    crossed = search(store, hub_limit=0)
    assert chains(crossed) == ["a-b-z", "a-hub-z"]
    assert crossed["hub_count"] == 0


def test_an_end_that_is_a_hub_is_searched(store: Store) -> None:
    store.link(*(("a", "p", f"x{i}") for i in range(30)))
    store.link(("a", "p", "b"), ("b", "p", "z"), ("a", "q", "z"))
    # Met from the target, whose links are few: nothing is cut.
    result = search(store, max_depth=2, hub_limit=5, neighbor_cap=5)
    assert chains(result) == ["a-z", "a-b-z"]
    assert result["limits"] == []


def test_a_link_between_two_hubs_is_never_missed(store: Store) -> None:
    for end in ("a", "z"):
        store.link(*((end, "p", f"{end}{i}") for i in range(30)))
    store.link(("a", "p", "z"))
    result = search(store, neighbor_cap=3)
    assert chains(result) == ["a-z"]
    assert result["limits"] == ["neighbors"]


def test_every_read_of_links_is_limited(store: Store) -> None:
    store.link(*(("a", "p", f"x{i}") for i in range(30)), *(("z", "p", f"y{i}") for i in range(30)))
    search(store, neighbor_cap=3, hub_limit=4)
    reads = [query for query in store.queries if "?other" in query]
    assert reads
    for query in reads:
        nodes = re.search(r"VALUES \(\?g \?node\) \{([^}]*)\}", query)
        limit = re.search(r"LIMIT (\d+)", query)
        assert nodes and limit
        assert int(limit[1]) <= 5 * nodes[1].count("(")


def test_hubs_among_others_do_not_blur_their_counts(store: Store) -> None:
    """A count cut by its limit names the hubs, then counts the others again."""
    for i in range(6):
        store.link(("a", "p", f"m{i}"), (f"m{i}", "p", "z"))
    for hub in ("m1", "m4"):
        store.link(*((hub, "q", f"{hub}x{i}") for i in range(200)))
    result = search(store, hub_limit=6, neighbor_cap=6)
    assert chains(result) == ["a-m0-z", "a-m2-z", "a-m3-z", "a-m5-z"]
    assert [hub["uri"] for hub in result["hubs"]] == [n("m1"), n("m4")]


def test_the_time_limit_stops_the_reads(store: Store) -> None:
    store.link(("a", "p", "b"), ("b", "p", "c"), ("c", "p", "z"), ("a", "q", "z"))
    ticks = itertools.count()
    result = search(store, timeout_seconds=2, clock=lambda: float(next(ticks)))
    assert result["limits"] == ["timeout"]
    # What was read before is given.
    assert chains(result) == ["a-z"]


def test_the_link_budget_stops_the_reads(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(paths_module, "LINK_BUDGET", 2)
    store.link(*(("a", "p", f"x{i}") for i in range(3)), *(("z", "p", f"y{i}") for i in range(3)))
    assert search(store)["limits"] == ["links"]


@pytest.mark.parametrize(
    "options",
    [
        {"target": "a"},
        {"direction": "sideways"},
        {"max_depth": 6},
        {"max_paths": 0},
        {"neighbor_cap": 0},
        {"hub_limit": -1},
        {"timeout_seconds": 0},
        {"predicates": ("urn:p> ?x",)},
    ],
)
def test_what_is_out_of_bounds_is_refused(store: Store, options: dict[str, Any]) -> None:
    with pytest.raises(GraphQuerySpecError):
        search(store, **options)
    assert store.queries == []
