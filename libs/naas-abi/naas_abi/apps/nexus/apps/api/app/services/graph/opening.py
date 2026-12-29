"""What "My graphs" opens on: a person and what stands around them, two steps away (#2347).

A bounded number of individuals, over every graph of the person: the same IRI in two graphs is
one card. Each card is linked to the person by the cards drawn, so none stands alone. The rest
is read as any individual's neighbours (``explorer.neighbors``), when a card is opened.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from itertools import product, zip_longest
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import (
    QueryStore,
    describe_resources,
    local_name,
    rows,
    term_labels,
    values,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.query.sparql_safe import sparql_iri
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.iris import ABI, NEXUS

# The person's card included.
OPENING_CARDS = 50
# What is drawn two steps away. The rest (permissions, services, policies, dates) is read when
# the card that leads to it is opened: a role alone has hundreds.
SECOND_STEP = (NEXUS.Workspace, NEXUS.Organization, ABI.IAMGroup)


def _iris(terms: Iterable[str]) -> str:
    return " ".join(sparql_iri(term) for term in terms)


def _bound(names: str, keys: Iterable[tuple[str, ...]]) -> str:
    """One ``VALUES`` for the graph and what is looked up in it. Given apart, Oxigraph reads the
    whole graph to join them: 700 ms instead of 4 for 25 individuals among 100,000."""
    return f"VALUES ({names}) {{ {' '.join(f'({_iris(key)})' for key in keys)} }}"


def _links(
    store: QueryStore, graphs: list[str], sources: Iterable[str], targets: Iterable[str]
) -> list[tuple[str, str, str, str]]:
    """The links from ``sources`` to ``targets``: (graph, source, property, target)."""
    found = rows(
        store,
        f"""
        SELECT ?g ?s ?p ?o WHERE {{
            {_bound("?g ?s", product(graphs, sources))} GRAPH ?g {{ ?s ?p ?o }}
            FILTER(?p != rdf:type && ?o IN ({", ".join(map(sparql_iri, targets))}))
        }}
    """,
    )
    return sorted((str(row["g"]), str(row["s"]), str(row["p"]), str(row["o"])) for row in found)


def _first_step(
    store: QueryStore, graphs: list[str], centre: str, room: int
) -> tuple[list[str], bool]:
    """The individuals ``centre`` is linked to, ``room`` at most, some of each property: one
    that leads to thousands leaves the others their place. And whether some are left out."""
    node = sparql_iri(centre)
    sides = rows(
        store,
        f"""
        SELECT DISTINCT ?dir ?p WHERE {{ {values(graphs)}
            {{ GRAPH ?g {{ {node} ?p ?other }} BIND("out" AS ?dir) }}
            UNION {{ GRAPH ?g {{ ?other ?p {node} }} BIND("in" AS ?dir) }}
            FILTER(isIRI(?other) && ?p != rdf:type)
        }}
    """,
    )
    pages = []
    for direction, predicate in sorted((str(row["dir"]), str(row["p"])) for row in sides):
        p = sparql_iri(predicate)
        ends = f"{node} {p} ?other" if direction == "out" else f"?other {p} {node}"
        # In the store's order: sorting thousands of IRIs to keep a few takes seconds.
        page = rows(
            store,
            f"""
            SELECT DISTINCT ?other WHERE {{ {values(graphs)} GRAPH ?g {{ {ends} FILTER(isIRI(?other)) }} }}
            LIMIT {room + 1}
        """,
        )
        pages.append(sorted(str(row["other"]) for row in page))
    turns = (uri for turn in zip_longest(*pages) for uri in turn if uri and uri != centre)
    near = list(dict.fromkeys(turns))
    return near[:room], len(near) > room


def _second_step(
    store: QueryStore, graphs: list[str], centre: str, near: list[str], room: int
) -> tuple[list[str], bool]:
    """The workspaces, organizations and groups ``near`` leads to, ``room`` at most, those the
    most of them share first. And whether some are left out."""
    # Few in a person's graphs, whatever these hold: the graph that links one to a card is not
    # always the one that says what it is.
    kinds = _bound("?g ?kind", product(graphs, map(str, SECOND_STEP)))
    query = f"SELECT DISTINCT ?other WHERE {{ {kinds} GRAPH ?g {{ ?other a ?kind }} }}"
    known = {str(row["other"]) for row in rows(store, query)} - {centre, *near}
    if not known:
        return [], False
    shared = Counter(
        end
        for source, _p, target in {link[1:] for link in _links(store, graphs, near, known)}
        | {link[1:] for link in _links(store, graphs, known, near)}
        for end in {source, target} & known
    )
    far = sorted(shared, key=lambda uri: (-shared[uri], uri))
    return far[:room], len(far) > room


def _cards(store: QueryStore, graphs: list[str], uris: list[str]) -> list[dict[str, str]]:
    """One card per IRI, described in the first graph that types it: another graph may only
    name it, to link it to its own individuals."""
    described = describe_resources(store, product(graphs, uris))
    return [
        next(
            (card for graph in graphs if (card := described[(graph, uri)])["class_uri"]),
            described[(graphs[0], uri)],
        )
        for uri in uris
    ]


def opening(
    store: QueryStore, graphs: list[str], centre: str, schema_uri: str, limit: int = OPENING_CARDS
) -> dict[str, Any]:
    """``centre`` and what stands around it in ``graphs``, ``limit`` individuals at most, with
    every link between them. ``truncated``: some of what these two steps draw did not fit."""
    result: dict[str, Any] = {"uri": centre, "items": [], "relations": [], "truncated": False}
    if not graphs:
        return result
    # Half the room at most for the first step, or what it leads to would never be seen.
    near, near_left = _first_step(store, graphs, centre, (limit - 1) // 2)
    if not near:
        return result
    far, far_left = _second_step(store, graphs, centre, near, limit - 1 - len(near))
    uris = [centre, *near, *far]
    cards = _cards(store, graphs, uris)
    # Said by two graphs, a link is one.
    links = {
        (source, p, target): graph for graph, source, p, target in _links(store, graphs, uris, uris)
    }
    names = term_labels(
        store,
        {p for _source, p, _target in links} | {c["class_uri"] for c in cards if c["class_uri"]},
        graphs,
        schema_uri,
    )
    for card in cards:
        card["class_label"] = names.get(card["class_uri"], card["class_label"])
    result["items"] = cards
    result["relations"] = [
        {
            "graph_uri": graph,
            "source": source,
            "target": target,
            "predicate": p,
            "label": names.get(p, local_name(p)),
        }
        for (source, p, target), graph in links.items()
    ]
    result["truncated"] = near_left or far_left
    return result
