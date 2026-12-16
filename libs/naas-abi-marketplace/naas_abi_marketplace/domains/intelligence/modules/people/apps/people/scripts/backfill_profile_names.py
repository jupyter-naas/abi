#!/usr/bin/env python3
"""Give the people a LinkedIn import made before #1402 their ``linkedin:profile_name``.

    python -m …apps.people.scripts.backfill_profile_names --graph <iri> [--graph …]
    python -m …apps.people.scripts.backfill_profile_names --graph <iri> --apply

An import now states the name a LinkedIn export gives a connection as
``linkedin:profile_name``, apart from the label the person is shown under. A
graph imported before that has the label only. This states the source name of
every connection that lacks one, from the name fields the import wrote
(``abi:given_name`` and ``abi:family_name``, the export's First and Last Name),
and changes nothing else: labels, IRIs, slugs and URLs stay as they are, and
nobody's display label is edited (that is the curation graph's, which starts
empty). Re-importing the export does the same.

Without ``--apply`` it only counts what it would add. Sync the graph's dataset
afterwards so the People app reads the new names.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import XSD

ABI = Namespace("http://ontology.naas.ai/abi/")
LINKEDIN = Namespace("http://ontology.naas.ai/abi/linkedin/")

# What the backfill reads of a graph: who was imported as a connection, and the
# name fields the import wrote for them.
SOURCE_QUERY = """
PREFIX abi: <http://ontology.naas.ai/abi/>
PREFIX linkedin: <http://ontology.naas.ai/abi/linkedin/>
CONSTRUCT {
  ?person linkedin:isConnectedPersonIn ?act .
  ?person abi:given_name ?given .
  ?person abi:family_name ?family .
  ?person linkedin:profile_name ?name .
}
WHERE {
  GRAPH <%(graph)s> {
    ?person linkedin:isConnectedPersonIn ?act .
    OPTIONAL { ?person abi:given_name ?given . }
    OPTIONAL { ?person abi:family_name ?family . }
    OPTIONAL { ?person linkedin:profile_name ?name . }
  }
}
"""


def missing_profile_names(graph: Graph) -> Graph:
    """The ``linkedin:profile_name`` triples *graph*'s connections lack."""
    added = Graph()
    for person in set(graph.subjects(LINKEDIN.isConnectedPersonIn, None)):
        if not isinstance(person, URIRef):
            continue
        if (person, LINKEDIN.profile_name, None) in graph:
            continue
        name = " ".join(
            str(value).strip()
            for value in (
                graph.value(person, ABI.given_name),
                graph.value(person, ABI.family_name),
            )
            if value is not None and str(value).strip()
        )
        if name:
            added.add(
                (person, LINKEDIN.profile_name, Literal(name, datatype=XSD.string))
            )
    return added


def backfill(store: Any, graph_iri: str, *, apply: bool) -> int:
    """How many names *graph_iri* lacks; written to it when *apply*."""
    source = Graph()
    for triple in store.query(SOURCE_QUERY % {"graph": graph_iri}):
        source.add(triple)
    added = missing_profile_names(source)
    if apply and len(added):
        store.insert(added, graph_name=URIRef(graph_iri))
    return len(added)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--graph",
        action="append",
        required=True,
        help="IRI of a LinkedIn graph to backfill (repeat for several)",
    )
    parser.add_argument(
        "--apply", action="store_true", help="write the names (default: count only)"
    )
    args = parser.parse_args(argv)

    from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.people_resolver import (
        _triple_store,
    )

    store = _triple_store()
    for graph_iri in args.graph:
        count = backfill(store, graph_iri, apply=args.apply)
        verb = "added" if args.apply else "missing"
        print(f"{graph_iri}: {count} profile name(s) {verb}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
