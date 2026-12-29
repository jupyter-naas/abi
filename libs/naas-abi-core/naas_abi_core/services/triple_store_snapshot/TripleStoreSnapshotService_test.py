import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__Filesystem import (
    TripleStoreService__SecondaryAdaptor__Filesystem,
)
from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__OxigraphEmbedded import (
    TripleStoreService__SecondaryAdaptor__OxigraphEmbedded,
)
from naas_abi_core.services.triple_store.iam_catalog import USER_GRAPHS
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from naas_abi_core.services.triple_store_snapshot.adapters.secondary.SnapshotCodecNQuadsGzip import (
    SnapshotCodecNQuadsGzip,
)
from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotPorts import (
    COMPLETE,
    FAILED,
    INCOMPLETE,
    Exceptions,
)
from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotService import (
    MANIFEST,
    TripleStoreSnapshotService,
    graph_file_name,
)
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import RDF, RDFS, XSD

EX = "http://example.org/"
SALES = URIRef("https://ontology.example.org/graph/sales")
PEOPLE = URIRef("https://ontology.example.org/graph/people")
SCHEMA = URIRef("http://ontology.naas.ai/graph/schema")
PREFIX = "triple_store/snapshots"


class Clock:
    """A clock that moves a minute every time it is read."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 2, 1, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def sales() -> Graph:
    graph = Graph()
    deal = URIRef(EX + "deal/1")
    restriction, inner = BNode(), BNode()
    graph.add((deal, RDF.type, URIRef(EX + "Deal")))
    graph.add((deal, RDFS.label, Literal("Acme renewal", lang="en")))
    graph.add((deal, RDFS.label, Literal("Renouvellement Acme", lang="fr")))
    graph.add((deal, URIRef(EX + "amount"), Literal("1250.50", datatype=XSD.decimal)))
    graph.add((deal, URIRef(EX + "closed"), Literal("2026-11-30", datatype=XSD.date)))
    graph.add((deal, URIRef(EX + "note"), Literal('multi\nline "quoted"')))
    graph.add((deal, URIRef(EX + "terms"), restriction))
    graph.add((restriction, URIRef(EX + "clause"), inner))
    graph.add((inner, RDFS.label, Literal("net 30")))
    return graph


def people() -> Graph:
    graph = Graph()
    for i in range(20):
        person = URIRef(f"{EX}person/{i}")
        graph.add((person, RDF.type, URIRef(EX + "Person")))
        graph.add((person, URIRef(EX + "age"), Literal(20 + i)))
    return graph


def read(store: TripleStoreService, graph: URIRef) -> Graph:
    with store.export(graph) as triples:
        found = Graph()
        for triple in triples:
            found.add(triple)
    return found


@pytest.fixture
def store(tmp_path) -> TripleStoreService:
    pytest.importorskip("pyoxigraph")
    service = TripleStoreService(
        TripleStoreService__SecondaryAdaptor__OxigraphEmbedded(
            str(tmp_path / "oxigraph")
        )
    )
    service.insert(sales(), SALES)
    service.insert(people(), PEOPLE)
    return service


@pytest.fixture
def storage(tmp_path) -> ObjectStorageService:
    return ObjectStorageService(
        ObjectStorageSecondaryAdapterFS(str(tmp_path / "storage"))
    )


@pytest.fixture
def snapshots(store, storage) -> TripleStoreSnapshotService:
    return TripleStoreSnapshotService(
        store, storage, SnapshotCodecNQuadsGzip(), batch_size=7, clock=Clock()
    )


def test_a_snapshot_round_trips_every_graph_with_literals_and_blank_nodes(
    store, snapshots
):
    original = {g: read(store, g) for g in (SALES, PEOPLE, SCHEMA)}
    manifest = snapshots.take_snapshot()
    assert manifest.status == COMPLETE
    # Every named graph, the system (schema) graph included.
    assert {g.iri for g in manifest.graphs} >= {str(SALES), str(PEOPLE), str(SCHEMA)}

    for graph in (SALES, PEOPLE):
        store.clear_graph(graph)
    store.insert(people(), URIRef(EX + "graph/later"))  # made after the snapshot

    result = snapshots.restore(manifest.id)
    assert {g.iri for g in result.graphs} == {g.iri for g in manifest.graphs}
    for graph, before in original.items():
        assert isomorphic(read(store, graph), before), graph
    # A graph the snapshot does not hold is left as it is.
    assert len(read(store, URIRef(EX + "graph/later"))) == len(people())


def test_a_persons_own_graph_is_not_copied(store, snapshots):
    """Its readers are one person; a snapshot's file has others. Nexus derives it again."""
    mine = URIRef(f"{USER_GRAPHS}usr_1")
    store.insert(people(), mine)
    manifest = snapshots.take_snapshot()
    assert str(mine) not in {g.iri for g in manifest.graphs}
    snapshots.restore(manifest.id)
    assert len(read(store, mine)) == len(people())


def test_a_dropped_graph_comes_back(store, snapshots):
    before = read(store, SALES)
    manifest = snapshots.take_snapshot()
    store.drop_graph(SALES)
    snapshots.restore(manifest.id, str(SALES))
    assert isomorphic(read(store, SALES), before)


def test_restoring_one_graph_leaves_the_others_alone(store, snapshots):
    sales_then = read(store, SALES)
    manifest = snapshots.take_snapshot()
    store.insert(
        Graph().add((URIRef(EX + "s"), URIRef(EX + "p"), Literal("after"))), SALES
    )
    changed_people = Graph().add((URIRef(EX + "x"), URIRef(EX + "p"), Literal("kept")))
    store.insert(changed_people, PEOPLE)
    people_now = read(store, PEOPLE)

    result = snapshots.restore(manifest.id, str(SALES))

    assert [g.iri for g in result.graphs] == [str(SALES)]
    assert isomorphic(read(store, SALES), sales_then)
    assert isomorphic(read(store, PEOPLE), people_now)


def test_the_manifest_lists_each_graph_with_its_count_size_and_checksum(
    store, storage, snapshots
):
    manifest = snapshots.take_snapshot()
    folder = f"{PREFIX}/{manifest.id}"
    stored = json.loads(storage.get_object(folder, MANIFEST))
    assert stored["status"] == COMPLETE
    assert stored["version"] == 1
    assert stored["codec"] == "n-quads+gzip"
    assert stored["graph_count"] == len(manifest.graphs)
    for entry in stored["graphs"]:
        data = storage.get_object(folder, entry["file"])
        assert entry["sha256"] == hashlib.sha256(data).hexdigest()
        assert entry["size_bytes"] == len(data)
        assert entry["file"] == graph_file_name(entry["iri"], ".nq.gz")
    by_iri = {entry["iri"]: entry for entry in stored["graphs"]}
    assert by_iri[str(SALES)]["triples"] == len(sales())
    assert by_iri[str(PEOPLE)]["triples"] == len(people())
    assert stored["triple_count"] == sum(e["triples"] for e in stored["graphs"])


def test_a_file_that_does_not_match_its_checksum_restores_nothing(
    store, storage, snapshots
):
    manifest = snapshots.take_snapshot()
    entry = manifest.graph(str(SALES))
    folder = f"{PREFIX}/{manifest.id}"
    storage.put_object(
        folder, entry.file, storage.get_object(folder, entry.file) + b"x"
    )
    store.insert(
        Graph().add((URIRef(EX + "s"), URIRef(EX + "p"), Literal("now"))), SALES
    )
    current = read(store, SALES)

    with pytest.raises(Exceptions.ChecksumMismatch):
        snapshots.restore(manifest.id)
    assert isomorphic(read(store, SALES), current)


def test_the_list_says_status_graphs_and_size_newest_first(storage, snapshots):
    first = snapshots.take_snapshot()
    second = snapshots.take_snapshot()
    storage.put_object(f"{PREFIX}/20261201T000000Z", "orphan.nq.gz", b"partial")
    listed = snapshots.list_snapshots()
    assert [s.id for s in listed] == [second.id, first.id, "20261201T000000Z"]
    assert listed[0].status == COMPLETE
    assert listed[0].graph_count == len(second.graphs)
    assert listed[0].size_bytes == second.size_bytes > 0
    assert listed[2].status == INCOMPLETE


def test_retention_keeps_the_newest_complete_snapshots(storage, snapshots):
    taken = [snapshots.take_snapshot().id for _ in range(4)]
    storage.put_object(f"{PREFIX}/20261130T000000Z", "orphan.nq.gz", b"partial")

    deleted = snapshots.apply_retention(2)

    assert sorted(deleted) == sorted(["20261130T000000Z", *taken[:2]])
    assert [s.id for s in snapshots.list_snapshots()] == taken[:1:-1]
    assert snapshots.apply_retention(2) == []


def test_retention_keeps_a_newer_unfinished_snapshot(storage, snapshots):
    taken = [snapshots.take_snapshot().id for _ in range(2)]
    storage.put_object(f"{PREFIX}/20271231T000000Z", "running.nq.gz", b"partial")
    assert snapshots.apply_retention(1) == [taken[0]]
    assert {s.id for s in snapshots.list_snapshots()} == {taken[1], "20271231T000000Z"}


def test_a_failed_snapshot_is_recorded_and_never_restored(store, storage, snapshots):
    def broken(_graph):
        raise RuntimeError("store went away")

    store.export = broken  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        snapshots.take_snapshot()
    (listed,) = snapshots.list_snapshots()
    assert listed.status == FAILED
    assert "store went away" in (listed.error or "")
    with pytest.raises(Exceptions.SnapshotNotComplete):
        snapshots.restore(listed.id)


def test_restore_refuses_an_unknown_snapshot_or_graph(snapshots):
    manifest = snapshots.take_snapshot()
    with pytest.raises(Exceptions.SnapshotNotFound):
        snapshots.restore("20200101T000000Z")
    with pytest.raises(Exceptions.GraphNotInSnapshot):
        snapshots.restore(manifest.id, EX + "graph/none")
    with pytest.raises(Exceptions.InvalidSnapshotId):
        snapshots.restore("../../etc")


def test_a_store_without_named_graphs_cannot_snapshot_nor_restore(storage):
    # The filesystem and object storage adapters keep no graph names.
    assert (
        TripleStoreService__SecondaryAdaptor__Filesystem.supports_graph_management
        is False
    )

    class NoGraphs:
        supports_graph_management = False

    service = TripleStoreSnapshotService(
        NoGraphs(),  # type: ignore[arg-type]
        storage,
        SnapshotCodecNQuadsGzip(),
    )
    with pytest.raises(NotImplementedError):
        service.take_snapshot()
    with pytest.raises(NotImplementedError):
        service.plan_restore("20261202T010000Z")


# --- streaming: a large graph is never held whole --------------------------------------


class StreamingStore:
    """Just the triple store calls the snapshot service makes. ``export`` yields a
    generated graph lazily; ``insert`` records each batch's size."""

    supports_graph_management = True

    def __init__(self, size: int) -> None:
        self.size = size
        self.batches: list[int] = []
        self.produced = 0
        self.cleared: list[URIRef] = []

    def list_graphs(self) -> list[URIRef]:
        return [SALES]

    @contextmanager
    def export(self, graph_name: URIRef) -> Iterator[Iterator]:
        def triples():
            p = URIRef(EX + "value")
            for i in range(self.size):
                self.produced += 1
                yield (URIRef(f"{EX}item/{i}"), p, Literal(i))

        yield triples()

    def clear_graph(self, graph_name: URIRef) -> None:
        self.cleared.append(graph_name)

    def create_graph(self, graph_name: URIRef) -> None:
        raise AssertionError("the graph exists")

    def insert(self, triples: Graph, graph_name: URIRef) -> None:
        self.batches.append(len(triples))


class RecordingStorage(ObjectStorageService):
    def __init__(self, base_path: str) -> None:
        super().__init__(ObjectStorageSecondaryAdapterFS(base_path))
        self.whole_puts: list[str] = []
        self.streamed_puts: list[str] = []

    def put_object(self, prefix: str, key: str, content: bytes) -> None:
        self.whole_puts.append(key)
        super().put_object(prefix, key, content)

    def put_object_stream(self, prefix, key, stream) -> None:
        self.streamed_puts.append(key)
        super().put_object_stream(prefix, key, stream)


def test_a_large_graph_is_streamed_out_and_restored_in_batches(tmp_path):
    size = 250_000
    store = StreamingStore(size)
    storage = RecordingStorage(str(tmp_path / "storage"))
    service = TripleStoreSnapshotService(
        store,  # type: ignore[arg-type]
        storage,
        SnapshotCodecNQuadsGzip(compresslevel=1),
        batch_size=10_000,
        spool_bytes=64 * 1024,
    )

    manifest = service.take_snapshot()

    # The graph's file goes up as a stream; only the small manifest is put whole.
    assert storage.streamed_puts == [manifest.graphs[0].file]
    assert set(storage.whole_puts) == {MANIFEST}
    assert manifest.graphs[0].triples == store.produced == size

    service.restore(manifest.id, str(SALES))

    assert store.cleared == [SALES]
    assert len(store.batches) == size // 10_000
    assert max(store.batches) == 10_000
    assert sum(store.batches) == size


def test_triples_sharing_blank_nodes_are_inserted_together(tmp_path):
    class BlankStore(StreamingStore):
        @contextmanager
        def export(self, graph_name):
            p = URIRef(EX + "p")
            chains = []
            for i in range(30):  # 30 groups of 3 triples: a -> b -> c
                a, b = BNode(), BNode()
                chains += [
                    (URIRef(f"{EX}s/{i}"), p, a),
                    (a, p, b),
                    (b, p, Literal(i)),
                ]
            plain = [(URIRef(f"{EX}x/{i}"), p, Literal(i)) for i in range(12)]
            # Interleaved, as a store returns them.
            yield iter(chains[::2] + plain + chains[1::2])

        def insert(self, triples, graph_name):
            super().insert(triples, graph_name)
            self.inserted = getattr(self, "inserted", []) + [triples]

    store = BlankStore(0)
    storage = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "s")))
    service = TripleStoreSnapshotService(
        store,  # type: ignore[arg-type]
        storage,
        SnapshotCodecNQuadsGzip(),
        batch_size=10,
    )
    manifest = service.take_snapshot()
    service.restore(manifest.id, str(SALES))

    assert sum(store.batches) == 30 * 3 + 12
    assert max(store.batches) <= 10
    for batch in store.inserted:
        # Every blank node of a batch has all its triples in that batch.
        nodes = {t for triple in batch for t in triple if isinstance(t, BNode)}
        for node in nodes:
            assert len([t for t in batch if node in t]) == 2
