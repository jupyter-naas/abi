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

The guards (a name another graph holds, a namespace holding someone else's
tables) check the registry, then write: that is not atomic across processes.
They assume one writer of a given graph at a time and no two writers choosing
the same new name at once, which the sync jobs of an instance provide.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from naas_abi_core.services.dataset.DatasetPort import (
    ColumnSpec,
    DatasetAlreadyExistsError,
    DatasetSpec,
)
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


# A chosen name: lower case, as the dataset adapter folds names.
CHOSEN_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
# The registry's one table, in ``data.registry_namespace``. ``previous`` holds
# the graph's earlier chosen names (space separated): what may be dropped.
# ``pending`` is the name a writer is writing the graph to, before it switches:
# promised to that graph, invisible to readers.
REGISTRY_TABLE = "graph_namespaces"
REGISTRY_COLUMNS = (
    "graph",
    "namespace",
    "label",
    "description",
    "previous",
    "pending",
)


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


class NamespaceChangedError(NamespaceCopyError):
    """The dataset being renamed was written while it was copied: run it again."""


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


def _ensure_registry(service: DatasetService, namespace: str) -> DatasetSpec:
    """The registry table, created if missing, brought to today's columns if
    it predates one, every row kept.

    The port cannot add a column, so an older table is read, recreated and
    written back: never ``ensure_dataset``, which drops a table whose columns
    changed, and the registry with it.
    """
    spec = _registry_spec(namespace)
    try:
        service.create(spec)
        return spec
    except DatasetAlreadyExistsError:
        pass
    columns = {c.name for c in service.describe(spec.name, namespace=namespace).columns}
    if columns >= set(REGISTRY_COLUMNS):
        return spec
    rows = ds.query(
        service,
        f"SELECT * FROM {REGISTRY_TABLE}",
        namespace=namespace,
        table=REGISTRY_TABLE,
    )
    service.drop(spec.name, namespace=namespace)
    service.create(spec)
    if rows:
        service.write(
            spec.name,
            [{column: row.get(column) for column in REGISTRY_COLUMNS} for row in rows],
            namespace=namespace,
            mode="upsert",
        )
    service.flush(spec.name, namespace=namespace)
    return spec


def _write_row(
    service: DatasetService, config: dict[str, Any], row: dict[str, Any]
) -> None:
    namespace = registry_namespace(config)
    assert namespace is not None
    spec = _ensure_registry(service, namespace)
    service.write(
        spec.name,
        [{column: row.get(column) for column in REGISTRY_COLUMNS}],
        namespace=namespace,
        mode="upsert",
    )
    service.flush(spec.name, namespace=namespace)


def _registry_rows(
    service: DatasetService, config: dict[str, Any]
) -> list[dict[str, Any]]:
    namespace = registry_namespace(config)
    if namespace is None:
        return []
    try:
        return ds.query(
            service,
            f"SELECT * FROM {REGISTRY_TABLE}",
            namespace=namespace,
            table=REGISTRY_TABLE,
        )
    except ds.DatasetsMissingError:
        return []


def read_registry(
    service: DatasetService, config: dict[str, Any]
) -> dict[str, GraphNamespace]:
    """Graph IRI -> its entry. Empty when the instance keeps no registry or
    nothing was recorded yet; the service is not asked in the first case."""
    return _entries(_registry_rows(service, config))


def _entries(rows: list[dict[str, Any]]) -> dict[str, GraphNamespace]:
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


def check_chosen_name(config: dict[str, Any], namespace: str) -> None:
    """Refuse a name no graph (or export) may choose: not a lower-case SQL
    identifier, the registry, ``data.namespace`` or a name in the rule's space
    (``<data.namespace>__*``, every unregistered graph's dataset)."""
    if not CHOSEN_NAME.match(namespace):
        raise ValueError(
            "A chosen dataset namespace must be a lower-case SQL identifier "
            f"(a-z, then a-z, 0-9 or _): {namespace!r}"
        )
    if namespace == _fold(registry_namespace(config)):
        raise ValueError(f"{namespace!r} is the registry, not a graph's dataset")
    base = config["data"]["namespace"]
    if namespace == base.lower() or namespace.startswith(f"{base.lower()}__"):
        raise ValueError(
            f"{namespace!r} is in the rule's space ({base}, {base}__<graph>): "
            "the dataset of a graph that chose no name"
        )


def _check_name(config: dict[str, Any], entry: GraphNamespace) -> None:
    check_chosen_name(config, entry.namespace)


def _has_tables(service: DatasetService, namespace: str) -> bool:
    return any(
        info.namespace == namespace for info in service.list(namespace=namespace)
    )


def _fold(namespace: str | None) -> str | None:
    """Namespaces compare as the dataset adapter stores them: lower case."""
    return namespace.lower() if namespace else namespace


def _claims(rows: list[dict[str, Any]]) -> dict[str, tuple[str, bool]]:
    """Namespace (folded) -> (graph, pending) for every name the registry
    gives a graph, or promises one while its writer writes it."""
    claims: dict[str, tuple[str, bool]] = {}
    for row in rows:
        graph = str(row.get("graph") or "")
        for column, pending in (("namespace", False), ("pending", True)):
            name = _fold(str(row.get(column) or ""))
            if graph and name:
                claims.setdefault(name, (graph, pending))
    return claims


def namespace_claimant(
    service: DatasetService, config: dict[str, Any], namespace: str
) -> str | None:
    """The graph the registry gives *namespace* to, or promises it to."""
    claim = _claims(_registry_rows(service, config)).get(_fold(namespace) or "")
    return claim[0] if claim else None


def _refuse_taken(rows: list[dict[str, Any]], entry: GraphNamespace) -> None:
    claim = _claims(rows).get(_fold(entry.namespace) or "")
    if claim is not None and claim[0] != entry.graph:
        raise NamespaceTakenError(
            f"{entry.namespace} is already the dataset of {claim[0]}, not of {entry.graph}"
        )


def _refuse_target(
    service: DatasetService,
    rows: list[dict[str, Any]],
    entry: GraphNamespace,
) -> None:
    """Refuse a name another graph holds or is being written to, or one
    holding tables the registry neither gives nor promises this graph: they
    are someone else's. Tables under a name promised to this graph are its
    own, from a write whose switch failed: written over, so it runs again."""
    _refuse_taken(rows, entry)
    if _fold(entry.namespace) not in _claims(rows) and _has_tables(
        service, entry.namespace
    ):
        raise NamespaceTakenError(
            f"{entry.namespace} already holds tables that are not {entry.graph}'s "
            "dataset; drop them first (drop_namespace(..., force=True)) if they "
            "are a copy that failed"
        )


def _promise(
    service: DatasetService,
    rows: list[dict[str, Any]],
    config: dict[str, Any],
    entry: GraphNamespace,
) -> bool:
    """Record *entry*'s name as pending for its graph before writing there,
    the live entry left as it is; False when the name is already the graph's."""
    row = next((r for r in rows if str(r.get("graph")) == entry.graph), None)
    if row is not None and _fold(str(row.get("namespace") or "")) == _fold(
        entry.namespace
    ):
        return False
    _write_row(
        service, config, {**(row or {"graph": entry.graph}), "pending": entry.namespace}
    )
    return True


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
    raw = _registry_rows(service, config)
    rows = {str(row.get("graph")): row for row in raw}
    registry = _entries(raw)
    _refuse_taken(raw, entry)
    previous = registry.get(entry.graph)
    row = rows.get(entry.graph) or {}
    if previous == entry and not row.get("pending"):
        return previous
    earlier = str(row.get("previous") or "").split()
    if previous is not None:
        earlier.append(previous.namespace)
    earlier = [name for name in dict.fromkeys(earlier) if name != entry.namespace]
    _write_row(
        service,
        config,
        {
            "graph": entry.graph,
            "namespace": entry.namespace,
            "label": entry.label,
            "description": entry.description,
            "previous": " ".join(earlier) or None,
            "pending": None,
        },
    )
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
    rows = _registry_rows(service, config)
    registry = _entries(rows)
    if name is None:
        namespace = graph_namespace(config, iri, registry)
        claim = _claims(rows).get(_fold(namespace) or "")
        holder = claim[0] if claim else None
        if holder is not None and holder != iri:
            raise NamespaceTakenError(
                f"{namespace} is the dataset of {holder}: not written for {iri}"
            )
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
        _refuse_target(service, rows, name)
        _promise(service, rows, config, name)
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
    as many rows of each; return those counts. Nothing is recorded.

    *target* must hold no tables. Raises ``DatasetsMissingError`` if *source*
    was never written and ``NamespaceCopyError`` if a table came out with
    another row count; the tables written to *target* are then dropped, so the
    copy can be made again.
    """
    if _has_tables(service, target):
        raise NamespaceTakenError(f"{target} already holds tables: not copied over")
    tables = read_namespace(service, config, source)
    if tables is None:
        raise ds.DatasetsMissingError(
            config["data"]["tables"]["people"], source, command=SYNC_COMMAND
        )
    try:
        export.publish(service, _for_namespace(config, target), tables)
    except Exception:
        _drop_tables(service, config, target)
        raise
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
        _drop_tables(service, config, target)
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
    label and description recorded: running it again is safe, and so is
    running it again after a failed copy (its partial copy is dropped) or a
    failed switch (the name stays promised to the graph, and is copied again).

    **A rename must not overlap a sync of the same graph.** A sync that read
    the old entry writes the old namespace: if that lands during the copy, the
    copy is stale, so the source's snapshot version is compared before the copy
    and before the switch and ``NamespaceChangedError`` is raised (nothing
    switched, the copy dropped; run it again). A sync landing after the switch
    still writes the old namespace, and *drop_previous* can drop it under a
    sync or a reader still on it: stop the graph's syncs while renaming, and
    drop the old dataset on a later run.
    """
    if registry_namespace(config) is None:
        raise ValueError("Renaming needs a registry: set data.registry_namespace")
    _check_name(config, entry)
    rows = _registry_rows(service, config)
    registry = _entries(rows)
    current = graph_namespace(config, entry.graph, registry)
    if current != entry.namespace:
        _refuse_target(service, rows, entry)
        if _promise(service, rows, config, entry):
            # Left by a run whose switch failed: this graph's, copied again.
            _drop_tables(service, config, entry.namespace)
    else:
        _refuse_taken(rows, entry)
    result: dict[str, Any] = {
        "graph": entry.graph,
        "from": current,
        "to": entry.namespace,
        "rows": {},
        "dropped": [],
    }
    if current != entry.namespace:
        before = dataset_version(service, config, current)
        result["rows"] = copy_namespace(service, config, current, entry.namespace)
        if dataset_version(service, config, current) != before:
            _drop_tables(service, config, entry.namespace)
            raise NamespaceChangedError(
                f"{current} was written during the copy to {entry.namespace} "
                "(a sync?): nothing switched, run the rename again"
            )
    record_namespace(service, config, entry)
    if drop_previous and current != entry.namespace:
        result["dropped"] = drop_namespace(service, config, current)
    return result


def _previous_names(service: DatasetService, config: dict[str, Any]) -> set[str]:
    """The namespaces graphs held before their current registry entry: their
    default-rule name and their earlier chosen names."""
    names: set[str] = set()
    live: set[str] = set()
    for row in _registry_rows(service, config):
        graph = str(row.get("graph") or "")
        if not graph:
            continue
        rule = graph_namespace(config, graph).lower()
        if row.get("namespace"):
            names.add(rule)
        else:
            # Only promised a name: its default-named dataset is still live.
            live.add(rule)
        names.update(name.lower() for name in str(row.get("previous") or "").split())
        live.update(
            str(row.get(column) or "").lower() for column in ("namespace", "pending")
        )
    return names - live


def drop_namespace(
    service: DatasetService,
    config: dict[str, Any],
    namespace: str,
    *,
    force: bool = False,
) -> list[str]:
    """Drop the app's tables in *namespace*; return the ones dropped.

    Never the registry, nor a namespace the registry gives a graph. Without
    *force*, only a graph's previous dataset (its default-rule name or an
    earlier chosen name, its entry now pointing elsewhere): anything else, a
    live default-named dataset, ``data.namespace``, or anything at all when
    there is no registry, needs *force*. Tables of other names are left alone.
    Dropping under a sync or a reader still on the old name loses their write
    or read: drop after the graph's syncs moved to the new name.
    """
    folded = namespace.lower()
    if folded == _fold(registry_namespace(config)):
        raise ValueError(f"{namespace} is the registry, not a graph's dataset")
    claim = _claims(_registry_rows(service, config)).get(folded)
    if claim is not None:
        graph, pending = claim
        if pending:
            raise ValueError(f"{namespace} is being written for {graph}")
        raise ValueError(f"{namespace} is still the dataset of {graph}")
    if not force and folded not in _previous_names(service, config):
        raise ValueError(
            f"{namespace} is no graph's previous dataset: it may be live "
            "(a default-named graph, data.namespace); pass force=True to drop it"
        )
    return _drop_tables(service, config, namespace)


def _drop_tables(
    service: DatasetService, config: dict[str, Any], namespace: str
) -> list[str]:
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
