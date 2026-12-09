"""One materialized dataset per people graph: the read model of ``workspace_dataset``.

    named graph (source of truth)  ->  build_rows + gate  ->  <namespace>__<graph>

A sync job writes a graph, then calls ``materialize_graph`` for it. The app
never runs ``build_rows`` on a request: it loads the datasets of the graphs the
workspace may read (``load_store``), which is a few table scans, and caches the
result until one of those datasets gets a new snapshot.

Which graphs a workspace may read is Nexus's answer, not this module's. This
only maps a graph IRI to the namespace its rows live in.

The name of a graph's namespace is the instance's to choose
(``data.registry_namespace``): a writer that names it (``materialize_graph(...,
name=GraphNamespace(...))``) records the name, a label and a description in the
registry, a table of that namespace, and the reader looks the graph up there.
A graph with no entry, or an instance with no registry, keeps the rule
``<namespace>__<graph>``. ``rename_graph_namespace`` and ``drop_namespace``
move an existing graph's dataset to its chosen name.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from naas_abi_core.services.dataset.DatasetPort import ColumnSpec, DatasetSpec
from naas_abi_core.services.dataset.DatasetService import DatasetService
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    datasets as ds,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    export_people_from_graph as export,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    triple_store_graph as tg,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.memory_people_store import (
    MemoryPeopleStore,
)
from rdflib import Graph

GRAPH_MARKER = "/graph/"
# What builds a workspace's people: shown after "Run:" when they are missing.
SYNC_COMMAND = (
    "people_intelligence_sync_workspace_people_job (Dagster), which writes the "
    "workspace people graph and its dataset"
)


IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
# The registry's one table, in ``data.registry_namespace``.
REGISTRY_TABLE = "graph_namespaces"
REGISTRY_COLUMNS = ("graph", "namespace", "label", "description")


@dataclass(frozen=True)
class GraphNamespace:
    """The dataset namespace an instance chose for *graph*, and what it says of it.

    ``label`` and ``description`` are for people: what Nexus shows beside the
    namespace on its Datasets pages.
    """

    graph: str
    namespace: str
    label: str | None = None
    description: str | None = None


class NamespaceTakenError(ValueError):
    """The chosen namespace already holds another graph's dataset."""


class NamespaceCopyError(RuntimeError):
    """A copied dataset does not hold the rows of the one it was copied from."""


def registry_namespace(config: dict[str, Any]) -> str | None:
    """Where the instance records its graphs' namespaces; None if it keeps no registry."""
    return config["data"].get("registry_namespace") or None


def _registry_spec(namespace: str) -> DatasetSpec:
    return DatasetSpec(
        name=REGISTRY_TABLE,
        namespace=namespace,
        columns=tuple(
            ColumnSpec(name=name, type="string") for name in REGISTRY_COLUMNS
        ),
        primary_key=("graph",),
    )


def read_registry(
    service: DatasetService, config: dict[str, Any]
) -> dict[str, GraphNamespace]:
    """Graph IRI -> its entry. Empty when the instance keeps no registry or
    nothing was recorded yet; the service is not asked in the first case."""
    namespace = registry_namespace(config)
    if namespace is None:
        return {}
    try:
        rows = ds.query(
            service,
            f"SELECT {', '.join(REGISTRY_COLUMNS)} FROM {REGISTRY_TABLE}",
            namespace=namespace,
            table=REGISTRY_TABLE,
        )
    except ds.DatasetsMissingError:
        return {}
    return {
        str(row["graph"]): GraphNamespace(
            graph=str(row["graph"]),
            namespace=str(row["namespace"]),
            label=row.get("label"),
            description=row.get("description"),
        )
        for row in rows
        if row.get("graph") and row.get("namespace")
    }


def _check_name(config: dict[str, Any], entry: GraphNamespace) -> None:
    if not IDENTIFIER.match(entry.namespace):
        raise ValueError(
            f"A dataset namespace must be a SQL identifier: {entry.namespace!r}"
        )
    if entry.namespace == registry_namespace(config):
        raise ValueError(f"{entry.namespace!r} is the registry, not a graph's dataset")


def _holder(registry: dict[str, GraphNamespace], namespace: str) -> str | None:
    """The graph whose dataset *namespace* is, if any."""
    return next(
        (graph for graph, entry in registry.items() if entry.namespace == namespace),
        None,
    )


def _refuse_taken(registry: dict[str, GraphNamespace], entry: GraphNamespace) -> None:
    holder = _holder(registry, entry.namespace)
    if holder is not None and holder != entry.graph:
        raise NamespaceTakenError(
            f"{entry.namespace} is already the dataset of {holder}, not of {entry.graph}"
        )


def record_namespace(
    service: DatasetService, config: dict[str, Any], entry: GraphNamespace
) -> GraphNamespace | None:
    """Make *entry* the graph's namespace for every reader; return the entry it
    replaced. Records nothing when the entry is already there as it is."""
    namespace = registry_namespace(config)
    if namespace is None:
        raise ValueError(
            "A chosen dataset name needs a registry: set data.registry_namespace"
        )
    _check_name(config, entry)
    registry = read_registry(service, config)
    _refuse_taken(registry, entry)
    previous = registry.get(entry.graph)
    if previous == entry:
        return previous
    spec = _registry_spec(namespace)
    ds.ensure_dataset(service, spec)
    service.write(
        spec.name,
        [
            {
                "graph": entry.graph,
                "namespace": entry.namespace,
                "label": entry.label,
                "description": entry.description,
            }
        ],
        namespace=namespace,
        mode="upsert",
    )
    service.flush(spec.name, namespace=namespace)
    return previous


def graph_namespace(
    config: dict[str, Any],
    iri: str,
    registry: dict[str, GraphNamespace] | None = None,
) -> str:
    """The dataset namespace holding the rows of named graph *iri*.

    The name *registry* (``read_registry``) records for it; else the rule:
    ``http://ontology.naas.ai/graph/ws-1fe2cd925ef1/people`` under namespace
    ``people_fmz`` is ``people_fmz__ws_1fe2cd925ef1_people``.
    """
    if registry and iri in registry:
        return registry[iri].namespace
    tail = iri.split(GRAPH_MARKER, 1)[1] if GRAPH_MARKER in iri else iri
    slug = re.sub(r"[^A-Za-z0-9]+", "_", tail).strip("_").lower()
    if not slug:
        raise ValueError(f"Cannot name a dataset namespace after graph {iri!r}")
    return f"{config['data']['namespace']}__{slug}"


def _for_namespace(config: dict[str, Any], namespace: str) -> dict[str, Any]:
    return {**config, "data": {**config["data"], "namespace": namespace}}


def materialize_graph(
    service: DatasetService,
    config: dict[str, Any],
    iri: str,
    graph: Graph,
    *,
    name: GraphNamespace | None = None,
) -> dict[str, Any]:
    """Replace the dataset of *iri* with the people in *graph*.

    An empty graph writes empty tables, so "synced, nobody on the slides" reads
    as an empty directory rather than as a missing export.

    With *name*, the dataset is written there and the registry then points the
    graph at it, with its label and description. A graph that had another
    name is switched to this one (``previous`` in the result); its old dataset
    stays until ``drop_namespace``. Without, the name the registry records,
    else the rule.
    """
    registry = read_registry(service, config)
    if name is None:
        namespace = graph_namespace(config, iri, registry)
    else:
        if name.graph != iri:
            raise ValueError(
                f"The name {name.namespace} names graph {name.graph}, not {iri}"
            )
        if registry_namespace(config) is None:
            raise ValueError(
                "A chosen dataset name needs a registry: set data.registry_namespace"
            )
        _check_name(config, name)
        _refuse_taken(registry, name)
        namespace = name.namespace
    tables = export.build_rows(graph, config)
    export.publish(service, _for_namespace(config, namespace), tables)
    result: dict[str, Any] = {
        "graph": iri,
        "namespace": namespace,
        "people": len(tables["people"]),
    }
    if name is not None:
        previous = record_namespace(service, config, name)
        if previous is not None and previous.namespace != namespace:
            result["previous"] = previous.namespace
    return result


def materialize_from_triple_store(
    triple_store: Any,
    service: DatasetService,
    config: dict[str, Any],
    iri: str,
    *,
    name: GraphNamespace | None = None,
) -> dict[str, Any]:
    """``materialize_graph`` for a graph read back from the triple store."""
    try:
        graph = tg.read_named_graph(triple_store, iri)
    except tg.GraphNotFoundError:
        graph = Graph()
    return materialize_graph(service, config, iri, graph, name=name)


def copy_namespace(
    service: DatasetService, config: dict[str, Any], source: str, target: str
) -> dict[str, int]:
    """Write every table of *source* into *target*, then check *target* holds
    as many rows of each; return those counts. Nothing is recorded or dropped.

    Raises ``DatasetsMissingError`` if *source* was never written and
    ``NamespaceCopyError`` if a table came out with another row count.
    """
    tables = read_namespace(service, config, source)
    if tables is None:
        raise ds.DatasetsMissingError(
            config["data"]["tables"]["people"], source, command=SYNC_COMMAND
        )
    export.publish(service, _for_namespace(config, target), tables)
    copied = read_namespace(service, config, target) or {}
    wrong = {
        logical: (len(rows), len(copied.get(logical) or []))
        for logical, rows in tables.items()
        if len(rows) != len(copied.get(logical) or [])
    }
    if wrong:
        detail = ", ".join(
            f"{logical}: {expected} rows, {found} copied"
            for logical, (expected, found) in sorted(wrong.items())
        )
        raise NamespaceCopyError(f"{source} -> {target}: {detail}")
    return {logical: len(rows) for logical, rows in tables.items()}


def rename_graph_namespace(
    service: DatasetService,
    config: dict[str, Any],
    entry: GraphNamespace,
    *,
    drop_previous: bool = False,
) -> dict[str, Any]:
    """Move the dataset of ``entry.graph`` to ``entry.namespace``, from the rows
    already written (the graph is not read again).

    Copies the current dataset, checks the row counts, then switches the
    registry entry, so readers move only to a complete copy. The old dataset
    stays unless *drop_previous*. A graph already under that name only has its
    label and description recorded: running it again is safe.
    """
    if registry_namespace(config) is None:
        raise ValueError("Renaming needs a registry: set data.registry_namespace")
    _check_name(config, entry)
    registry = read_registry(service, config)
    _refuse_taken(registry, entry)
    current = graph_namespace(config, entry.graph, registry)
    result: dict[str, Any] = {
        "graph": entry.graph,
        "from": current,
        "to": entry.namespace,
        "rows": {},
        "dropped": [],
    }
    if current != entry.namespace:
        result["rows"] = copy_namespace(service, config, current, entry.namespace)
    record_namespace(service, config, entry)
    if drop_previous and current != entry.namespace:
        result["dropped"] = drop_namespace(service, config, current)
    return result


def drop_namespace(
    service: DatasetService, config: dict[str, Any], namespace: str
) -> list[str]:
    """Drop the app's tables in *namespace*; return the ones dropped.

    Refused while the registry points a graph at it, and for the registry
    itself. Tables of other names are left alone.
    """
    if namespace == registry_namespace(config):
        raise ValueError(f"{namespace} is the registry, not a graph's dataset")
    holder = _holder(read_registry(service, config), namespace)
    if holder is not None:
        raise ValueError(f"{namespace} is still the dataset of {holder}")
    ours = set(config["data"]["tables"].values())
    dropped = []
    for info in service.list(namespace=namespace):
        if info.namespace == namespace and info.name in ours:
            service.drop(info.name, namespace=namespace)
            dropped.append(info.name)
    return sorted(dropped)


def dataset_version(
    service: DatasetService, config: dict[str, Any], namespace: str
) -> int | None:
    """The last snapshot that changed *namespace*; None if never written.

    Per namespace on purpose: the catalog's current snapshot moves on every
    write anywhere, and keying the app's cache on it would drop every
    workspace's people whenever one workspace syncs.
    """
    del config
    return service.namespace_version(namespace)


def _written_tables(service: DatasetService, namespace: str) -> set[str] | None:
    """The tables *namespace* holds, or None if the service cannot say."""
    try:
        return {info.name for info in service.list(namespace=namespace)}
    except Exception:  # noqa: BLE001
        return None


def read_namespace(
    service: DatasetService, config: dict[str, Any], namespace: str
) -> dict[str, list[dict[str, Any]]] | None:
    """Every table of *namespace*, or None if it was never written."""
    if dataset_version(service, config, namespace) is None:
        return None
    tables: dict[str, list[dict[str, Any]]] = {}
    written = _written_tables(service, namespace)
    for logical, table in config["data"]["tables"].items():
        if written is not None and table not in written and logical != "people":
            # Written before this table existed (connections): read as empty,
            # without a failing query the adapter would log as an error.
            tables[logical] = []
            continue
        try:
            tables[logical] = ds.query(
                service, f"SELECT * FROM {table}", namespace=namespace, table=table
            )
        except ds.DatasetsMissingError:
            # A sync that stopped halfway leaves a section table unwritten:
            # list the people without it rather than not at all.
            if logical == "people":
                raise
            tables[logical] = []
    return tables


# People columns a later source may fill when the first left them empty.
FILLED_COLUMNS = ("linkedin_url",)


def merge_tables(
    config: dict[str, Any], sources: list[dict[str, list[dict[str, Any]]]]
) -> MemoryPeopleStore:
    """One store over *sources*, in that order.

    A person found in two of them is kept from the first, with that source's
    sections only, so a profile never mixes two sources. Shared tables
    (``ds.SHARED_TABLES``: connections) are the exception: each source states
    its own, so they are united, one row per key, the first source's kept.

    A person's LinkedIn URL is the other exception: kept from the first source
    that states it (``FILLED_COLUMNS``). A people graph that never knew it
    (a curated directory) still gets it from the person's own LinkedIn import.
    """
    merged: dict[str, list[dict[str, Any]]] = {
        logical: [] for logical in config["data"]["tables"]
    }
    seen: set[str] = set()
    shared_keys: dict[str, set[tuple[Any, ...]]] = {
        logical: set() for logical in ds.SHARED_TABLES
    }
    kept: dict[str, dict[str, Any]] = {}
    for tables in sources:
        own = {row["slug"] for row in tables.get("people", [])} - seen
        for row in tables.get("people", []):
            first = kept.get(row["slug"])
            if first is None:
                continue
            for column in FILLED_COLUMNS:
                if not first.get(column) and row.get(column):
                    first[column] = row[column]
        for logical, rows in tables.items():
            if logical not in merged:
                continue
            if logical in ds.SHARED_TABLES:
                key_columns = ds.SHARED_TABLES[logical]
                for row in rows:
                    key = tuple(row.get(column) for column in key_columns)
                    if key not in shared_keys[logical]:
                        shared_keys[logical].add(key)
                        merged[logical].append(row)
                continue
            taken = [
                dict(row) if logical == "people" else row
                for row in rows
                if row.get("slug") in own
            ]
            merged[logical].extend(taken)
            if logical == "people":
                kept.update((row["slug"], row) for row in taken)
        seen |= own
    return MemoryPeopleStore(merged, config)


def missing_error(
    config: dict[str, Any], namespaces: list[str]
) -> ds.DatasetsMissingError:
    """No dataset of *namespaces* was ever written: name the job that writes them."""
    return ds.DatasetsMissingError(
        config["data"]["tables"]["people"],
        namespaces[0] if namespaces else config["data"]["namespace"],
        command=SYNC_COMMAND,
    )


def load_store(
    service: DatasetService, config: dict[str, Any], namespaces: list[str]
) -> MemoryPeopleStore:
    """One store over the datasets in *namespaces*, in that order.

    A namespace that was never written is skipped; if none was, the error
    names the sync job.
    """
    sources = [
        tables
        for tables in (read_namespace(service, config, ns) for ns in namespaces)
        if tables is not None
    ]
    if not sources:
        raise missing_error(config, namespaces)
    return merge_tables(config, sources)
