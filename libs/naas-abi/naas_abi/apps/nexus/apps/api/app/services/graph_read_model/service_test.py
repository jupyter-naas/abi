"""The graph read model's domain service (#1737), on the in-memory stores and sources
that stand for the triple store: what a write projects, that a failing projection never
fails the write and the reconciliation repairs it, that a rebuild from nothing gives the
rows the projections gave, that a burst of writes is counted once, and that search
reads only the graphs it is given."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.factory import (
    build_graph_read_model,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    CLASS,
    GRAPH,
    INDIVIDUAL,
    ONTOLOGY,
    CatalogQuery,
    GraphRecord,
    GraphStats,
    GraphTerm,
    IGraphSource,
    IOntologySource,
    OntologyRecord,
    TermQuery,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.service import (
    GraphReadModelService,
)

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
G1 = "http://example.org/graph/sales"
G2 = "http://example.org/graph/hr"
PERSON = "http://example.org/Person"


class Graphs(IGraphSource):
    """The triple store, as far as the read model reads it."""

    def __init__(self) -> None:
        self.records: dict[str, GraphRecord] = {}
        self.data: dict[str, list[GraphTerm]] = {}
        self.counted: list[str] = []
        self.broken = False

    def add(self, iri: str, label: str, *people: str) -> None:
        self.records[iri] = GraphRecord(iri=iri, label=label, role="business", created_at=NOW)
        self.data[iri] = [
            GraphTerm(graph=iri, iri=PERSON, kind=CLASS, label="Person", instances=len(people))
        ] + [
            GraphTerm(
                graph=iri,
                iri=f"{iri}/{name.lower()}",
                kind=INDIVIDUAL,
                label=name,
                type=PERSON,
                type_label="Person",
            )
            for name in people
        ]

    def _check(self) -> None:
        if self.broken:
            raise ConnectionError("triple store down")

    def knowledge_graphs(self) -> list[GraphRecord]:
        self._check()
        return list(self.records.values())

    def knowledge_graph(self, iri: str) -> GraphRecord | None:
        self._check()
        return self.records.get(iri)

    def stats(self, iri: str) -> GraphStats:
        self._check()
        self.counted.append(iri)
        people = sum(1 for t in self.data.get(iri, []) if t.kind == INDIVIDUAL)
        return GraphStats(
            subject=iri,
            kind="graph",
            computed_at=NOW,
            triples=people * 2,
            instances=people,
            classes=1,
            data={"instances": people},
        )

    def terms(self, iri: str) -> list[GraphTerm]:
        self._check()
        return list(self.data.get(iri, []))


class Ontologies(IOntologySource):
    def __init__(self) -> None:
        self.records: dict[str, OntologyRecord] = {}
        self.modified: dict[str, datetime] = {}
        self.classes = 3
        self.counted: list[str] = []

    def ontologies(self) -> list[OntologyRecord]:
        return list(self.records.values())

    def ontology(self, path: str) -> OntologyRecord | None:
        return self.records.get(path)

    def stats(self, path: str) -> GraphStats:
        self.counted.append(path)
        return GraphStats(
            subject=path,
            kind="ontology",
            computed_at=NOW,
            classes=self.classes,
            data={"types": 4},
        )

    def modified_at(self, record: OntologyRecord) -> datetime | None:
        return self.modified.get(record.path)


def _service(graphs: Graphs, ontologies: Ontologies | None = None) -> GraphReadModelService:
    service = build_graph_read_model("memory")
    service.debouncer.delay = 0.01
    service.missing_delay_seconds = 0.01
    service._clock = lambda: NOW  # type: ignore[method-assign]
    service.bind_sources(graphs, ontologies or Ontologies())
    return service


async def _rows(service: GraphReadModelService):
    graphs = (await service.catalog.list_graphs(CatalogQuery())).items
    ontologies = (await service.catalog.list_ontologies(CatalogQuery())).items
    iris = [g.iri for g in graphs]
    stats = await service.stats_store.read([*iris, *(o.path for o in ontologies)])
    terms = await service.terms.search(TermQuery(text="", graphs=frozenset(iris), limit=1000))
    return graphs, ontologies, stats, sorted(terms, key=lambda t: (t.graph, t.iri))


# -- projection after create, update and delete -----------------------------------------


@pytest.mark.asyncio
async def test_a_created_graph_is_listed_at_once_and_counted_after_the_burst():
    graphs = Graphs()
    service = _service(graphs)
    graphs.add(G1, "Sales", "Alice")

    await service.graph_written(G1)

    assert [g.label for g in await service.graph_catalog() or []] == ["Sales"]
    assert await service.stats_store.read([G1]) == {}  # counted later, not in the write
    await service.debouncer.drain()
    assert (await service.stats_store.read([G1]))[G1].instances == 1
    found = await service.search(TermQuery(text="ali", graphs=frozenset({G1})))
    assert [t.label for t in found] == ["Alice"]


@pytest.mark.asyncio
async def test_an_updated_graph_replaces_its_row():
    graphs = Graphs()
    service = _service(graphs)
    graphs.add(G1, "Sales")
    await service.graph_written(G1)

    graphs.records[G1] = replace(graphs.records[G1], label="Sales EMEA", role="reference")
    await service.graph_written(G1)

    (row,) = await service.graph_catalog() or []
    assert (row.label, row.role) == ("Sales EMEA", "reference")


@pytest.mark.asyncio
async def test_a_deleted_graph_leaves_no_row_no_stats_and_no_terms():
    graphs = Graphs()
    service = _service(graphs)
    graphs.add(G1, "Sales", "Alice")
    graphs.add(G2, "HR", "Bob")
    for iri in (G1, G2):
        await service.graph_written(iri)
    await service.debouncer.drain()

    del graphs.records[G1]
    await service.graph_removed(G1)

    assert [g.iri for g in await service.graph_catalog() or []] == [G2]
    assert set(await service.stats_store.read([G1, G2])) == {G2}
    assert await service.terms.graphs() == {G2}


@pytest.mark.asyncio
async def test_a_record_gone_from_the_store_is_deleted_by_its_projection():
    graphs = Graphs()
    service = _service(graphs)
    graphs.add(G1, "Sales")
    await service.graph_written(G1)

    del graphs.records[G1]
    await service.graph_written(G1)  # a discarded draft: written, then gone

    assert await service.catalog.get_graph(G1) is None


@pytest.mark.asyncio
async def test_an_ontology_written_from_a_worker_thread_is_projected_on_the_bound_loop():
    ontologies = Ontologies()
    service = _service(Graphs(), ontologies)
    service.bind_loop(asyncio.get_running_loop())
    path = "http://example.org/ontology/Sales"
    ontologies.records[path] = OntologyRecord(path=path, name="Sales", module_name="Workspace")

    await asyncio.to_thread(service.ontology_written, path)
    assert [o.path for o in await service.ontology_catalog() or []] == [path]
    await service.debouncer.drain()
    assert (await service.stats_store.read([path]))[path].data == {"types": 4}

    del ontologies.records[path]
    await asyncio.to_thread(service.ontology_removed, path)
    assert await service.catalog.get_ontology(path) is None
    assert await service.stats_store.read([path]) == {}


# -- a failing projection never fails the write; the reconciliation repairs it ------------


@pytest.mark.asyncio
async def test_a_failing_projection_never_raises_and_the_reconciliation_repairs_it():
    graphs = Graphs()
    service = _service(graphs)
    graphs.add(G1, "Sales", "Alice")
    graphs.broken = True

    await service.graph_written(G1)  # the write stood: nothing raised
    await service.graph_data_changed(G1)
    await service.debouncer.drain()  # the background count failed too, quietly
    assert await service.catalog.get_graph(G1) is None
    assert await service.stats_store.read([G1]) == {}

    graphs.broken = False
    report = await service.rebuild()

    assert (report.graphs, report.stats, report.failed) == (1, 1, [])
    assert (await service.catalog.get_graph(G1)).label == "Sales"  # type: ignore[union-attr]
    assert (await service.stats_store.read([G1]))[G1].instances == 1
    assert await service.terms.graphs() == {G1}


@pytest.mark.asyncio
async def test_the_reconciliation_drops_rows_of_graphs_gone_and_reports_failures():
    graphs = Graphs()
    service = _service(graphs)
    graphs.add(G1, "Sales", "Alice")
    graphs.add(G2, "HR", "Bob")
    await service.rebuild()

    del graphs.records[G1]  # deleted outside Nexus (direct SPARQL)
    report = await service.rebuild()
    assert [g.iri for g in await service.graph_catalog() or []] == [G2]
    assert set(await service.stats_store.read([G1, G2])) == {G2}
    assert await service.terms.graphs() == {G2}
    assert report.removed == 1

    graphs.records[G1] = GraphRecord(iri=G1, label="Sales")

    def broken(iri: str) -> GraphStats:
        raise ConnectionError(iri)

    graphs.stats = broken  # type: ignore[method-assign]
    report = await service.rebuild()
    assert report.failed == [G1]  # one graph failing never stops the others


# -- a rebuild from empty gives the same rows ---------------------------------------------


@pytest.mark.asyncio
async def test_a_rebuild_from_empty_gives_the_rows_the_projections_gave():
    graphs, ontologies = Graphs(), Ontologies()
    graphs.add(G1, "Sales", "Alice", "Carol")
    graphs.add(G2, "HR", "Bob")
    path = "/modules/demo/ontologies/Demo.ttl"
    ontologies.records[path] = OntologyRecord(path=path, name="Demo", module_name="demo")

    projected = _service(graphs, ontologies)
    projected.bind_loop(asyncio.get_running_loop())
    for iri in (G1, G2):
        await projected.graph_written(iri)
    await asyncio.to_thread(projected.ontology_written, path)
    await projected.debouncer.drain()

    rebuilt = _service(graphs, ontologies)
    await rebuilt.rebuild()

    assert await _rows(rebuilt) == await _rows(projected)
    graphs_rows, ontology_rows, stats, terms = await _rows(rebuilt)
    assert (len(graphs_rows), len(ontology_rows), len(stats), len(terms)) == (2, 1, 3, 5)


@pytest.mark.asyncio
async def test_a_rebuild_counts_only_what_is_missing_unless_full():
    graphs = Graphs()
    graphs.add(G1, "Sales")
    service = _service(graphs)
    await service.rebuild()
    graphs.counted.clear()

    await service.rebuild()
    assert graphs.counted == []  # fresh: not counted again

    service._clock = lambda: NOW + timedelta(days=30)  # type: ignore[method-assign]
    await service.rebuild()
    assert graphs.counted == []  # old, never written since: not counted by age

    await service.rebuild(full=True)
    assert graphs.counted == [G1]


@pytest.mark.asyncio
async def test_a_rebuild_counts_once_the_graphs_counted_by_an_older_version():
    graphs = Graphs()
    graphs.add(G1, "Sales")
    service = _service(graphs)
    await service.rebuild()
    stats = (await service.stats_store.read([G1]))[G1]
    older = {key: value for key, value in stats.data.items() if key != "version"}
    await service.stats_store.write(replace(stats, data=older))
    graphs.counted.clear()

    await service.rebuild()
    await service.rebuild()
    assert graphs.counted == [G1]

    # Counted by hand (the page's Recount): up to date too.
    await service.recount_graph(G1)
    graphs.counted.clear()
    await service.rebuild()
    assert graphs.counted == []


@pytest.mark.asyncio
async def test_a_rebuild_counts_an_ontology_again_once_its_file_changed_after_its_count():
    ontologies = Ontologies()
    path = "/modules/sales/ontologies/SalesOntology.ttl"
    ontologies.records[path] = OntologyRecord(path=path, name="Sales", module_name="sales")
    ontologies.modified[path] = NOW - timedelta(days=1)
    service = _service(Graphs(), ontologies)
    await service.rebuild()
    ontologies.counted.clear()

    await service.rebuild()
    assert ontologies.counted == []  # unchanged since counted

    ontologies.modified[path] = NOW + timedelta(minutes=5)  # a deploy replaced the file
    ontologies.classes = 9
    await service.rebuild()

    assert ontologies.counted == [path]
    assert (await service.stats_store.read([path]))[path].classes == 9


# -- the triple store's writes --------------------------------------------------------------


@pytest.mark.asyncio
async def test_old_stats_are_served_and_never_counted_again_for_their_age():
    graphs = Graphs()
    graphs.add(G1, "Sales", "Alice")
    service = _service(graphs)
    await service.rebuild()
    graphs.counted.clear()
    service._clock = lambda: NOW + timedelta(days=30)  # type: ignore[method-assign]

    assert set(await service.stats([G1], GRAPH)) == {G1}
    await asyncio.sleep(0.05)
    await service.debouncer.drain()

    assert graphs.counted == []


@pytest.mark.asyncio
async def test_a_burst_of_store_writes_to_a_graph_counts_it_once_after_the_burst():
    graphs = Graphs()
    graphs.add(G1, "Sales", "Alice")
    service = _service(graphs)
    await service.rebuild()
    graphs.counted.clear()

    for _ in range(5):
        service.store_changed(G1)
    assert graphs.counted == []
    await asyncio.sleep(0.05)
    await service.debouncer.drain()

    assert graphs.counted == [G1]


@pytest.mark.asyncio
async def test_a_store_write_from_another_thread_counts_its_graph_on_the_bound_loop():
    graphs = Graphs()
    graphs.add(G1, "Sales", "Alice")
    service = _service(graphs)
    await service.rebuild()
    graphs.counted.clear()
    service.bind_loop(asyncio.get_running_loop())

    await asyncio.to_thread(service.store_changed, G1)  # as the event bus calls it
    await asyncio.sleep(0.05)
    await service.debouncer.drain()

    assert graphs.counted == [G1]


@pytest.mark.asyncio
async def test_store_writes_to_a_graph_the_catalog_does_not_list_are_not_counted():
    graphs = Graphs()
    graphs.add(G1, "Sales", "Alice")
    service = _service(graphs)
    await service.rebuild()
    graphs.counted.clear()

    service.store_changed("http://ontology.naas.ai/graph/schema")
    await asyncio.sleep(0.05)
    await service.debouncer.drain()

    assert graphs.counted == []


@pytest.mark.asyncio
async def test_a_graph_another_process_counted_since_the_write_is_not_counted_again():
    graphs = Graphs()
    graphs.add(G1, "Sales", "Alice")
    service = _service(graphs)
    await service.rebuild()
    graphs.counted.clear()

    service.store_changed(G1)  # heard at NOW
    newer = (await service.stats_store.read([G1]))[G1]
    await service.stats_store.write(replace(newer, computed_at=NOW + timedelta(seconds=1)))
    await asyncio.sleep(0.05)
    await service.debouncer.drain()

    assert graphs.counted == []


@pytest.mark.asyncio
async def test_a_long_count_spaces_the_next_count_of_its_graph():
    from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.debounce import Debouncer

    runs: list[float] = []
    loop = asyncio.get_running_loop()

    async def work(_: str) -> None:
        runs.append(loop.time())
        await asyncio.sleep(0.05)  # a count that takes "long"

    debouncer = Debouncer(work, 0.01, spacing=4.0)
    debouncer.schedule("graph:g")
    await asyncio.sleep(0.1)
    ended = loop.time()
    debouncer.schedule("graph:g")  # written again right after
    await asyncio.sleep(0.1)
    assert len(runs) == 1  # not before 4 x 0.05 s after the first count ended
    await asyncio.sleep(0.2)
    await debouncer.drain()

    assert len(runs) == 2
    assert runs[1] - ended >= 0.15


@pytest.mark.asyncio
async def test_recounts_asked_at_once_share_one_count():
    graphs = Graphs()
    graphs.add(G1, "Sales", "Alice")
    service = _service(graphs)
    await service.rebuild()
    graphs.counted.clear()
    stats = graphs.stats

    def slow(iri: str) -> GraphStats:
        import time

        time.sleep(0.1)
        return stats(iri)

    graphs.stats = slow  # type: ignore[method-assign]
    first, second = await asyncio.gather(service.recount_graph(G1), service.recount_graph(G1))

    assert graphs.counted == [G1]
    assert first == second
    await service.recount_graph(G1)  # once done, a new ask counts again
    assert graphs.counted == [G1, G1]


@pytest.mark.asyncio
async def test_a_recount_counts_the_graph_now_and_drops_the_pending_count():
    graphs = Graphs()
    graphs.add(G1, "Sales", "Alice", "Bob")
    service = _service(graphs)
    await service.rebuild()
    graphs.counted.clear()
    service.store_changed(G1)

    await service.terms.remove(G1)
    stats = await service.recount_graph(G1)
    assert stats.instances == 2
    assert (await service.stats_store.read([G1]))[G1].instances == 2
    await asyncio.sleep(0.05)
    await service.debouncer.drain()

    assert graphs.counted == [G1]  # once: the pending count was dropped
    assert await service.terms.graphs() == {G1}  # indexed behind the answer


# -- stats debounce -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_burst_of_writes_to_one_graph_is_counted_once():
    graphs = Graphs()
    graphs.add(G1, "Sales", "Alice")
    service = _service(graphs)
    service.debouncer.delay = 0.05

    for _ in range(5):
        await service.graph_data_changed(G1)
    assert graphs.counted == []  # nothing counted while the writes come
    await asyncio.sleep(0.15)
    await service.debouncer.drain()

    assert graphs.counted == [G1]


@pytest.mark.asyncio
async def test_a_write_during_a_count_counts_again_after_it_never_alongside():
    graphs = Graphs()
    graphs.add(G1, "Sales", "Alice")
    service = _service(graphs)
    started, release = asyncio.Event(), asyncio.Event()
    running: list[int] = []
    seen_together: list[int] = []
    count = service.count_graph

    async def slow(iri: str) -> GraphStats:
        running.append(1)
        seen_together.append(len(running))
        started.set()
        await release.wait()
        running.pop()
        return await count(iri)

    service.count_graph = slow  # type: ignore[method-assign]
    await service.graph_data_changed(G1)
    await asyncio.wait_for(started.wait(), 1)
    await service.graph_data_changed(G1)  # while counting
    release.set()
    await asyncio.sleep(0.05)
    await service.debouncer.drain()

    assert graphs.counted == [G1, G1]
    assert max(seen_together) == 1


@pytest.mark.asyncio
async def test_a_page_reading_missing_stats_gets_none_and_they_are_counted_behind_it():
    graphs = Graphs()
    graphs.add(G1, "Sales", "Alice")
    service = _service(graphs)

    assert await service.stats([G1], GRAPH) == {}  # pending, never counted in the read
    assert graphs.counted == []
    await asyncio.sleep(0.05)
    await service.debouncer.drain()

    assert set(await service.stats([G1], GRAPH)) == {G1}
    assert graphs.counted == [G1]


# -- search respects the graphs the caller reads ------------------------------------------


@pytest.mark.asyncio
async def test_search_reads_only_the_graphs_it_is_given():
    graphs = Graphs()
    graphs.add(G1, "Sales", "Alice Martin")
    graphs.add(G2, "HR", "Alice Durand")
    service = _service(graphs)
    await service.rebuild()

    mine = await service.search(TermQuery(text="alice", graphs=frozenset({G1})))
    both = await service.search(TermQuery(text="alice", graphs=frozenset({G1, G2})))

    assert [t.label for t in mine] == ["Alice Martin"]
    assert {t.graph for t in both} == {G1, G2}
    assert await service.search(TermQuery(text="alice", graphs=frozenset())) == []
    assert await service.search(TermQuery(text="  ", graphs=frozenset({G1}))) == []


@pytest.mark.asyncio
async def test_an_empty_catalog_is_not_built_yet_so_callers_read_the_store():
    service = _service(Graphs())
    assert await service.graph_catalog() is None
    assert await service.ontology_catalog() is None
    await service.rebuild()
    assert await service.graph_catalog() == []  # built, and empty


@pytest.mark.asyncio
async def test_ontology_stats_are_kept_apart_from_graph_stats():
    ontologies = Ontologies()
    path = "/modules/demo/ontologies/Demo.ttl"
    ontologies.records[path] = OntologyRecord(path=path, name="Demo", module_name="demo")
    service = _service(Graphs(), ontologies)
    await service.rebuild()

    assert await service.stats_store.subjects(ONTOLOGY) == {path}
    assert await service.stats_store.subjects(GRAPH) == set()
    status = await service.status()
    assert (status["ontologies"], status["ontologies_counted"]) == (1, 1)
