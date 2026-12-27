"""The graph read model's use cases (#1737): projection, background stats, reads and
the reconciliation. Knows its ports only (``port.py``): where the rows are kept, and
what the triple store and the ontology listing say.

- **Projection.** After a successful write the graph and ontology services tell the
  projector (``IGraphProjector``); the catalog row is projected at once, the stats and
  the term index are counted later, debounced. A projection that fails is logged and
  never fails the write: the reconciliation repairs it.
- **The triple store's writes** (#2023). Every insert, delete, clear, create or drop
  on a graph of the catalog, through ``TripleStoreService`` in any process, counts
  that graph again (``store_changed``, debounced). Stats never go stale by age: a
  graph is counted again only when it is written, or when someone asks
  (``recount_graph``, the Rebuild).
- **Reads.** The catalogs, the stats and the term index (``IGraphReadModelReader``).
  A catalog that was never built reads as ``None``: the caller reads the source.
  Missing stats are counted in the background, never while a page waits.
- **Reconciliation** (``rebuild``): the catalogs made again from the sources, the
  stats and terms of graphs gone pruned, those missing (all with ``full``) counted.
  At API startup, and when Platform Settings' Rebuild asks: never on a schedule.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable, Iterable
from concurrent.futures import Future
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, TypeVar

from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.debounce import Debouncer
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    GRAPH,
    GRAPH_STATS_VERSION,
    ONTOLOGY,
    CatalogQuery,
    GraphRecord,
    GraphStats,
    GraphTerm,
    IGraphCatalogReadModel,
    IGraphProjector,
    IGraphReadModelReader,
    IGraphSource,
    IGraphStatsReadModel,
    IGraphTermIndex,
    IOntologySource,
    OntologyRecord,
    RebuildReport,
    StatsKind,
    TermQuery,
)

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

# A burst of writes to one graph is counted once, this long after the last.
DEBOUNCE_SECONDS = 5.0
# A graph's next count waits this many times as long as its last count took (at most
# MAX_COUNT_SPACING_SECONDS): one written all the time is not counted back to back.
COUNT_SPACING = 4.0
MAX_COUNT_SPACING_SECONDS = 900.0
# Stats asked for and missing are counted soon (a new graph, a first visit).
MISSING_DELAY_SECONDS = 0.5
# The debouncer's key of a graph's term index alone (a hand-made recount).
_TERMS = "terms"
# How long a write waits for its projection from a worker thread.
SYNC_PROJECTION_TIMEOUT = 30.0


def _now() -> datetime:
    return datetime.now(UTC)


class GraphReadModelService(IGraphProjector, IGraphReadModelReader):
    def __init__(
        self,
        catalog: IGraphCatalogReadModel,
        stats: IGraphStatsReadModel,
        terms: IGraphTermIndex,
        *,
        graph_source: IGraphSource | None = None,
        ontology_source: IOntologySource | None = None,
        debounce_seconds: float = DEBOUNCE_SECONDS,
        missing_delay_seconds: float = MISSING_DELAY_SECONDS,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self.catalog = catalog
        self.stats_store = stats
        self.terms = terms
        self.graph_source = graph_source
        self.ontology_source = ontology_source
        self.missing_delay_seconds = missing_delay_seconds
        self._clock = clock
        # When the store last said a graph changed, by debouncer key: a count that
        # another API process made since is not made again.
        self._changed_at: dict[str, datetime] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._graphs_ready = False
        self._ontologies_ready = False
        self._rebuild_lock = asyncio.Lock()
        self.rebuilding = False
        self.last_rebuild: RebuildReport | None = None
        self.debouncer = Debouncer(
            self._count,
            debounce_seconds,
            spacing=COUNT_SPACING,
            max_spacing=MAX_COUNT_SPACING_SECONDS,
        )
        # Hand-made recounts in flight, by graph: asked again meanwhile, they share it.
        self._recounts: dict[str, asyncio.Future[GraphStats]] = {}

    # ── Wiring ────────────────────────────────────────────────────────────────

    def bind_sources(
        self,
        graph_source: IGraphSource | None = None,
        ontology_source: IOntologySource | None = None,
    ) -> None:
        if graph_source is not None:
            self.graph_source = graph_source
        if ontology_source is not None:
            self.ontology_source = ontology_source

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """The app's loop: projections asked from worker threads (the ontology
        registry's blocking calls) run there, on the app's database engine."""
        self._loop = loop
        self.debouncer.bind(loop)

    def _run_sync(self, work: Awaitable[_T]) -> _T | None:
        """Run ``work`` from a worker thread and wait for it: on the bound loop, else
        on a loop of this thread's own (tests, a job with its own engine)."""
        loop = self._loop
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not None:
            # On a loop already (a caller that should have awaited): never block it.
            running.create_task(work)  # type: ignore[arg-type]
            return None
        if loop is not None and loop.is_running():
            future: Future[_T] = asyncio.run_coroutine_threadsafe(work, loop)  # type: ignore[arg-type]
            return future.result(timeout=SYNC_PROJECTION_TIMEOUT)
        return asyncio.run(work)  # type: ignore[arg-type]

    async def _off_loop(self, call: Callable[..., _T], *args: Any) -> _T:
        return await asyncio.to_thread(call, *args)

    # ── Projection (IGraphProjector) ──────────────────────────────────────────

    async def graph_written(self, iri: str) -> None:
        try:
            await self.project_graph(iri)
        except Exception as exc:  # noqa: BLE001 - never fails the write
            logger.warning("Read model: projecting graph %s failed (%s)", iri, exc)
        self.debouncer.schedule(f"{GRAPH}:{iri}")

    async def graph_removed(self, iri: str) -> None:
        self.debouncer.cancel(f"{GRAPH}:{iri}")
        try:
            await self.catalog.delete_graph(iri)
            await self.stats_store.delete(iri)
            await self.terms.remove(iri)
        except Exception as exc:  # noqa: BLE001 - never fails the write
            logger.warning("Read model: removing graph %s failed (%s)", iri, exc)

    async def graph_data_changed(self, iri: str) -> None:
        self.debouncer.schedule(f"{GRAPH}:{iri}")

    def store_changed(self, iri: str) -> None:
        """The triple store wrote ``iri`` (an insert, a delete, a clear, a create, a
        drop), from any process: count it again, debounced. Called from any thread.
        Every API process hears it: each waits a little more at random, and one that
        finds the graph counted since the change does not count it again."""
        key = f"{GRAPH}:{iri}"
        self._changed_at[key] = self._clock()
        delay = self.debouncer.delay
        self.debouncer.schedule(key, delay + random.uniform(0, delay))

    async def recount_graph(self, iri: str) -> GraphStats:
        """Count ``iri`` now, as asked (the graph's Recount), and index its terms
        after, in the background: a large graph's terms take far longer than its
        counts. Asked again while it counts (two clicks, two people), the callers
        share the one count. Raises."""
        running = self._recounts.get(iri)
        if running is not None:
            return await asyncio.shield(running)
        task = asyncio.ensure_future(self._recount(iri))
        self._recounts[iri] = task
        task.add_done_callback(lambda _: self._recounts.pop(iri, None))
        return await asyncio.shield(task)

    async def _recount(self, iri: str) -> GraphStats:
        key = f"{GRAPH}:{iri}"
        self.debouncer.cancel(key)
        self._changed_at.pop(key, None)
        stats = await self._write_graph_stats(iri)
        self.debouncer.schedule(f"{_TERMS}:{iri}", 0)
        return stats

    async def _write_graph_stats(self, iri: str) -> GraphStats:
        stats = await self._off_loop(self._graph_source().stats, iri)
        stats = replace(stats, data={**stats.data, "version": GRAPH_STATS_VERSION})
        await self.stats_store.write(stats)
        return stats

    def ontology_written(self, path: str) -> None:
        try:
            self._run_sync(self.project_ontology(path))
        except Exception as exc:  # noqa: BLE001 - never fails the write
            logger.warning("Read model: projecting ontology %s failed (%s)", path, exc)
        self.debouncer.schedule(f"{ONTOLOGY}:{path}")

    def ontology_removed(self, path: str) -> None:
        self.debouncer.cancel(f"{ONTOLOGY}:{path}")
        try:
            self._run_sync(self._remove_ontology(path))
        except Exception as exc:  # noqa: BLE001 - never fails the write
            logger.warning("Read model: removing ontology %s failed (%s)", path, exc)

    async def project_graph(self, iri: str) -> GraphRecord | None:
        """The catalog row of ``iri`` as the store says now (gone: deleted). Raises."""
        source = self._graph_source()
        record = await self._off_loop(source.knowledge_graph, iri)
        if record is None:
            await self.catalog.delete_graph(iri)
        else:
            await self.catalog.upsert_graph(record)
        return record

    async def project_ontology(self, path: str) -> OntologyRecord | None:
        source = self._ontology_source()
        record = await self._off_loop(source.ontology, path)
        if record is None:
            await self.catalog.delete_ontology(path)
        else:
            await self.catalog.upsert_ontology(record)
        return record

    async def _remove_ontology(self, path: str) -> None:
        await self.catalog.delete_ontology(path)
        await self.stats_store.delete(path)

    # ── Background counts ─────────────────────────────────────────────────────

    async def _count(self, key: str) -> None:
        kind, _, subject = key.partition(":")
        if kind == _TERMS:
            terms: list[GraphTerm] = await self._off_loop(self._graph_source().terms, subject)
            await self.terms.index(subject, terms)
            return
        if kind == GRAPH:
            changed = self._changed_at.pop(key, None)
            if changed is not None and not await self._count_needed(subject, changed):
                return
            await self.count_graph(subject)
        else:
            await self.count_ontology(subject)

    async def count_graph(self, iri: str) -> GraphStats:
        """Count ``iri`` and index its terms, from the store. Raises."""
        source = self._graph_source()
        stats = await self._write_graph_stats(iri)
        terms: list[GraphTerm] = await self._off_loop(source.terms, iri)
        await self.terms.index(iri, terms)
        return stats

    async def _count_needed(self, iri: str, changed: datetime) -> bool:
        """A write the store told of: only a graph of the catalog (not Nexus's own, the
        schema's or a graph the catalog does not list), not counted since."""
        page = await self.catalog.list_graphs(CatalogQuery(subjects=frozenset({iri}), limit=1))
        if not page.total:
            return False
        found = (await self.stats_store.read([iri])).get(iri)
        return found is None or found.computed_at <= changed

    async def count_ontology(self, path: str) -> GraphStats:
        source = self._ontology_source()
        stats = await self._off_loop(source.stats, path)
        await self.stats_store.write(stats)
        return stats

    # ── Reads (IGraphReadModelReader) ─────────────────────────────────────────

    async def graph_catalog(self) -> list[GraphRecord] | None:
        try:
            if not self._graphs_ready:
                page = await self.catalog.list_graphs(CatalogQuery(limit=1))
                if not page.total:
                    return None
                self._graphs_ready = True
            return list((await self.catalog.list_graphs(CatalogQuery())).items)
        except Exception as exc:  # noqa: BLE001 - the caller reads the source
            logger.warning("Read model: graph catalog unavailable (%s)", exc)
            return None

    async def ontology_catalog(self) -> list[OntologyRecord] | None:
        try:
            if not self._ontologies_ready:
                page = await self.catalog.list_ontologies(CatalogQuery(limit=1))
                if not page.total:
                    return None
                self._ontologies_ready = True
            return list((await self.catalog.list_ontologies(CatalogQuery())).items)
        except Exception as exc:  # noqa: BLE001 - the caller reads the source
            logger.warning("Read model: ontology catalog unavailable (%s)", exc)
            return None

    async def stats(self, subjects: Iterable[str], kind: StatsKind) -> dict[str, GraphStats]:
        wanted = list(dict.fromkeys(subjects))
        try:
            found = await self.stats_store.read(wanted)
        except Exception as exc:  # noqa: BLE001 - a page shows them as pending
            logger.warning("Read model: stats unavailable (%s)", exc)
            return {}
        for subject in wanted:
            key = f"{kind}:{subject}"
            if subject not in found and not self.debouncer.pending(key):
                self.debouncer.schedule(key, self.missing_delay_seconds)
        return found

    async def search(self, query: TermQuery) -> list[GraphTerm]:
        # No text: a listing, of given kinds only (never every term of every kind).
        if not query.graphs or (not query.text.strip() and not query.kinds):
            return []
        return await self.terms.search(query)

    async def status(self) -> dict[str, Any]:
        """What Platform Settings shows: the rows there are, and this process's last
        rebuild."""
        graphs = await self.catalog.list_graphs(CatalogQuery(limit=0))
        ontologies = await self.catalog.list_ontologies(CatalogQuery(limit=0))
        counted = await self.stats_store.subjects(GRAPH)
        indexed = await self.terms.graphs()
        last = self.last_rebuild
        return {
            "graphs": graphs.total,
            "ontologies": ontologies.total,
            "graphs_counted": len(counted),
            "graphs_indexed": len(indexed),
            "ontologies_counted": len(await self.stats_store.subjects(ONTOLOGY)),
            "rebuilding": self.rebuilding,
            "last_rebuild": None
            if last is None
            else {
                "started_at": last.started_at.isoformat(),
                "finished_at": last.finished_at.isoformat(),
                "graphs": last.graphs,
                "ontologies": last.ontologies,
                "counted": last.stats,
                "removed": last.removed,
                "failed": list(last.failed),
            },
        }

    # ── Reconciliation ────────────────────────────────────────────────────────

    async def rebuild(self, *, full: bool = False) -> RebuildReport:
        """Make the read model again from the sources. ``full`` counts every graph and
        ontology again; otherwise only those with no stats (a write counts its graph
        itself). A part without a source bound is left as it is. One rebuild at a time
        per process."""
        async with self._rebuild_lock:
            self.rebuilding = True
            try:
                report = await self._rebuild(full)
            finally:
                self.rebuilding = False
            self.last_rebuild = report
            return report

    async def _rebuild(self, full: bool) -> RebuildReport:
        started = self._clock()
        failed: list[str] = []
        graphs: list[GraphRecord] = []
        if self.graph_source is not None:
            graphs = await self._off_loop(self.graph_source.knowledge_graphs)
            await self.catalog.replace_graphs(graphs)
            self._graphs_ready = True
        ontologies: list[OntologyRecord] = []
        if self.ontology_source is not None:
            ontologies = await self._off_loop(self.ontology_source.ontologies)
            await self.catalog.replace_ontologies(ontologies)
            self._ontologies_ready = True

        graph_iris = sorted({g.iri for g in graphs})
        ontology_paths = sorted({o.path for o in ontologies})
        removed = 0
        if self.graph_source is not None:
            for subject in await self.stats_store.subjects(GRAPH) - set(graph_iris):
                await self.stats_store.delete(subject)
                removed += 1
            for graph in await self.terms.graphs() - set(graph_iris):
                await self.terms.remove(graph)
        if self.ontology_source is not None:
            for subject in await self.stats_store.subjects(ONTOLOGY) - set(ontology_paths):
                await self.stats_store.delete(subject)
                removed += 1

        counted = 0
        indexed = 0
        current = await self.stats_store.read([*graph_iris, *ontology_paths])
        # An ontology is not a triple store write: one changed since it was counted (a
        # module file a deploy replaced, a created one edited) is counted again.
        changed: set[str] = set()
        if self.ontology_source is not None and not full:
            source = self.ontology_source
            modified = await self._off_loop(
                lambda: {o.path: source.modified_at(o) for o in ontologies}
            )
            changed = {
                path
                for path, when in modified.items()
                if when is not None and path in current and when > current[path].computed_at
            }

        def due(subject: str) -> bool:
            return full or subject not in current or subject in changed

        for iri in graph_iris:
            if not due(iri) and current[iri].data.get("version") == GRAPH_STATS_VERSION:
                continue
            try:
                await self.count_graph(iri)
                counted += 1
                indexed += 1
            except Exception as exc:  # noqa: BLE001 - one graph never stops the others
                logger.warning("Read model: counting graph %s failed (%s)", iri, exc)
                failed.append(iri)
        for path in ontology_paths:
            if not due(path):
                continue
            try:
                await self.count_ontology(path)
                counted += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("Read model: counting ontology %s failed (%s)", path, exc)
                failed.append(path)
        return RebuildReport(
            graphs=len(graphs),
            ontologies=len(ontologies),
            stats=counted,
            terms=indexed,
            removed=removed,
            failed=failed,
            started_at=started,
            finished_at=self._clock(),
        )

    # ── Internal ──────────────────────────────────────────────────────────────

    def _graph_source(self) -> IGraphSource:
        if self.graph_source is None:
            raise RuntimeError("The read model has no graph source")
        return self.graph_source

    def _ontology_source(self) -> IOntologySource:
        if self.ontology_source is None:
            raise RuntimeError("The read model has no ontology source")
        return self.ontology_source


__all__ = [
    "COUNT_SPACING",
    "DEBOUNCE_SECONDS",
    "MAX_COUNT_SPACING_SECONDS",
    "GraphReadModelService",
]
