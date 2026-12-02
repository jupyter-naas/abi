"""The graph read model's source (``IGraphSource``): the triple store, through
``TripleStoreService``, the only source of truth.

- the catalog: the ``KnowledgeGraph`` records of Nexus's ``nexus`` graph, read as
  Nexus (``NexusCatalogStore``), each with the workspace IAM placed it in;
- the stats: the Explorer's per-graph snapshot (``explorer.graph_snapshot``);
- the terms: the graph's individuals with their class and label, the classes they
  use with their label (from the graph or the schema graph) and instance count.

Counting reads whole graphs: it runs in the background as Nexus's ``api`` service
account, never as a request's caller (the pages filter by what the caller reads).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.query.sparql_safe import sparql_iri
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    CLASS,
    INDIVIDUAL,
    GraphRecord,
    GraphStats,
    GraphTerm,
    IGraphSource,
)
from naas_abi_core.engine.call_context import as_service_account

logger = logging.getLogger(__name__)

NEXUS_GRAPH = "http://ontology.naas.ai/graph/nexus"
SCHEMA_GRAPH = "http://ontology.naas.ai/graph/schema"
KNOWLEDGE_GRAPH_CLASS = "http://ontology.naas.ai/nexus/KnowledgeGraph"
OWL_CLASS = "http://www.w3.org/2002/07/owl#Class"
# Individuals indexed per graph at most: past it, search reads the first ones.
MAX_TERM_ROWS = 500_000
_LABEL_BATCH = 80


def _date(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = value.toPython() if hasattr(value, "toPython") else value
        if isinstance(parsed, str):
            parsed = datetime.fromisoformat(parsed)
        if not isinstance(parsed, datetime):
            return None
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    except (TypeError, ValueError):
        return None


def _later(a: datetime | None, b: datetime | None) -> datetime | None:
    if a is None or b is None:
        return a or b
    return max(a, b)


class TripleStoreGraphSource(IGraphSource):
    def __init__(
        self,
        triple_store: Callable[[], Any],
        owners: Callable[[], dict[str, str]] | None = None,
    ) -> None:
        self._store = triple_store
        self._owners = owners

    def _query(self, sparql: str) -> list[Any]:
        with as_service_account("api"):
            return list(self._store().query(sparql))

    def _placements(self) -> dict[str, str]:
        if self._owners is None:
            return {}
        try:
            return self._owners()
        except Exception as exc:  # noqa: BLE001 - an owner is a nicety of the list
            logger.warning("Read model: graph owners unavailable (%s)", exc)
            return {}

    def _records(self, only: str | None = None) -> list[GraphRecord]:
        subject = sparql_iri(only) if only else "?g"
        bind = f"BIND({subject} AS ?g)" if only else ""
        rows = self._query(
            f"""
            PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
            PREFIX dcterms: <http://purl.org/dc/terms/>
            PREFIX nexus: <http://ontology.naas.ai/nexus/>
            SELECT ?g ?label ?description ?role ?creator ?created ?modified WHERE {{
              GRAPH {sparql_iri(NEXUS_GRAPH)} {{
                {bind}
                {subject} a {sparql_iri(KNOWLEDGE_GRAPH_CLASS)} .
                OPTIONAL {{ {subject} rdfs:label ?label . }}
                OPTIONAL {{ {subject} nexus:description ?description . }}
                OPTIONAL {{ {subject} nexus:hasKnowledgeGraphRole ?r . ?r rdfs:label ?role . }}
                OPTIONAL {{ {subject} dcterms:creator ?creator . }}
                OPTIONAL {{ {subject} dcterms:created ?created . }}
                OPTIONAL {{ {subject} dcterms:modified ?modified . }}
              }}
            }}
            """
        )
        found: dict[str, dict[str, Any]] = {}
        for row in rows:
            iri = str(row.g)
            entry = found.setdefault(iri, {})
            for name in ("label", "description", "role", "creator"):
                value = getattr(row, name, None)
                if value is not None and str(value).strip():
                    # One value per record; the smallest when several (stable).
                    entry[name] = min(entry.get(name, str(value)), str(value))
            entry["created"] = _later(entry.get("created"), _date(getattr(row, "created", None)))
            entry["modified"] = _later(entry.get("modified"), _date(getattr(row, "modified", None)))
        owners = self._placements()
        records = []
        for iri, entry in found.items():
            graph_id = iri.rstrip("/").split("/")[-1] or iri
            created = entry.get("created")
            records.append(
                GraphRecord(
                    iri=iri,
                    label=entry.get("label") or graph_id,
                    role=(entry.get("role") or "unknown").strip().lower() or "unknown",
                    description=entry.get("description"),
                    owner_workspace_id=owners.get(iri),
                    creator=entry.get("creator"),
                    created_at=created,
                    updated_at=entry.get("modified") or created,
                )
            )
        return sorted(records, key=lambda r: r.iri)

    def knowledge_graphs(self) -> list[GraphRecord]:
        return self._records()

    def knowledge_graph(self, iri: str) -> GraphRecord | None:
        found = self._records(iri)
        return found[0] if found else None

    def stats(self, iri: str) -> GraphStats:
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import graph_snapshot

        now = datetime.now(UTC)
        with as_service_account("api"):
            snapshot = graph_snapshot(self._store(), iri)
        snapshot["computed_at"] = now.isoformat()
        classes = snapshot.get("classes")
        predicates = snapshot.get("predicates")
        return GraphStats(
            subject=iri,
            kind="graph",
            computed_at=now,
            triples=snapshot.get("triples"),
            instances=snapshot.get("instances"),
            classes=None if classes is None else sum(1 for n in classes.values() if n > 0),
            predicates=None if predicates is None else len(predicates),
            labeled=snapshot.get("labeled_instances"),
            data=snapshot,
        )

    def terms(self, iri: str) -> list[GraphTerm]:
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import (
            _SCHEMA_TYPE_URIS,
            NAMED,
            local_name,
        )

        rows = self._query(
            f"""
            PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
            SELECT ?s ?type ?label WHERE {{
              GRAPH {sparql_iri(iri)} {{
                ?s a ?type . FILTER(isIRI(?s) && isIRI(?type))
                OPTIONAL {{ ?s rdfs:label ?label . FILTER(isLiteral(?label)) }}
              }}
            }} LIMIT {MAX_TERM_ROWS}
            """
        )
        types: dict[str, set[str]] = {}
        labels: dict[str, str] = {}
        for row in rows:
            subject, kind = str(row.s), str(row.type)
            types.setdefault(subject, set()).add(kind)
            label = getattr(row, "label", None)
            if label is not None and str(label).strip():
                text = str(label)
                labels[subject] = min(labels.get(subject, text), text)
        counts: dict[str, int] = {}
        individuals: dict[str, str] = {}
        for subject, kinds in types.items():
            if kinds & _SCHEMA_TYPE_URIS:
                continue  # a class or a property: the schema, not an instance
            classes = kinds - {NAMED}
            for cls in classes:
                counts[cls] = counts.get(cls, 0) + 1
            individuals[subject] = min(classes) if classes else NAMED
        class_labels = self._labels(iri, sorted(set(counts) | set(individuals.values())))
        terms = [
            GraphTerm(
                graph=iri,
                iri=cls,
                kind=CLASS,
                label=class_labels.get(cls) or local_name(cls),
                type=OWL_CLASS,
                instances=count,
            )
            for cls, count in counts.items()
        ]
        terms.extend(
            GraphTerm(
                graph=iri,
                iri=subject,
                kind=INDIVIDUAL,
                label=labels.get(subject) or local_name(subject),
                type=cls,
                type_label=class_labels.get(cls) or local_name(cls),
            )
            for subject, cls in individuals.items()
        )
        return terms

    def _labels(self, graph: str, classes: list[str]) -> dict[str, str]:
        """Class labels from the graph itself or the schema graph; best effort."""
        found: dict[str, str] = {}
        scope = f"VALUES ?g {{ {sparql_iri(graph)} {sparql_iri(SCHEMA_GRAPH)} }}"
        for start in range(0, len(classes), _LABEL_BATCH):
            batch = " ".join(sparql_iri(c) for c in classes[start : start + _LABEL_BATCH])
            try:
                rows = self._query(
                    f"""
                    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
                    SELECT ?cls (MIN(STR(?raw)) AS ?label) WHERE {{
                      VALUES ?cls {{ {batch} }} {scope}
                      GRAPH ?g {{ ?cls rdfs:label ?raw . FILTER(isLiteral(?raw)) }}
                    }} GROUP BY ?cls
                    """
                )
            except Exception as exc:  # noqa: BLE001 - a missing label is the local name
                logger.debug("Read model: class labels skipped (%s)", exc)
                continue
            for row in rows:
                if getattr(row, "label", None) is not None:
                    found[str(row.cls)] = str(row.label)
        return found


__all__ = ["TripleStoreGraphSource"]
