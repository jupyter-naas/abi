import uuid
from abc import ABC, abstractmethod

import pytest
from rdflib import Graph, Literal, URIRef


class GenericTripleStoreSecondaryAdapterTest(ABC):
    @pytest.fixture
    @abstractmethod
    def adapter(self):
        raise NotImplementedError()

    @pytest.fixture
    def supports_named_graphs(self) -> bool:
        return False

    @pytest.fixture
    def supports_graph_management(self, supports_named_graphs: bool) -> bool:
        return supports_named_graphs

    def test_adapter_has_required_methods(self, adapter):
        assert callable(getattr(adapter, "insert", None))
        assert callable(getattr(adapter, "remove", None))
        assert callable(getattr(adapter, "query", None))
        assert callable(getattr(adapter, "get", None))
        assert callable(getattr(adapter, "get_subject_graph", None))
        assert callable(getattr(adapter, "create_graph", None))
        assert callable(getattr(adapter, "clear_graph", None))
        assert callable(getattr(adapter, "drop_graph", None))
        assert callable(getattr(adapter, "list_graphs", None))

    def test_insert_query_remove_roundtrip_default_graph(self, adapter):
        marker = uuid.uuid4().hex
        graph_name = URIRef(f"http://test.example.org/default/{marker}")
        subject = URIRef(f"http://test.example.org/{marker}/entity")
        predicate = URIRef("http://test.example.org/value")
        obj = Literal(f"value-{marker}")

        g = Graph()
        g.add((subject, predicate, obj))

        adapter.insert(g, graph_name)

        result = list(
            adapter.query(
                f"""
                SELECT ?o WHERE {{
                    GRAPH <{graph_name}> {{
                        <{subject}> <{predicate}> ?o .
                    }}
                }}
                """
            )
        )
        assert len(result) == 1
        assert str(result[0].o) == str(obj)

        subject_graph = adapter.get_subject_graph(subject, graph_name)
        assert len(list(subject_graph.triples((subject, predicate, obj)))) == 1

        adapter.remove(g, graph_name)

        result_after_delete = list(
            adapter.query(
                f"""
                SELECT ?o WHERE {{
                    GRAPH <{graph_name}> {{
                        <{subject}> <{predicate}> ?o .
                    }}
                }}
                """
            )
        )
        assert len(result_after_delete) == 0

    def test_insert_query_remove_roundtrip_named_graph(
        self, adapter, supports_named_graphs: bool
    ):
        if not supports_named_graphs:
            pytest.skip("Adapter does not support named graphs")

        marker = uuid.uuid4().hex
        graph_name = URIRef(f"http://test.example.org/graph/{marker}")
        subject = URIRef(f"http://test.example.org/{marker}/entity")
        predicate = URIRef("http://test.example.org/value")
        obj = Literal(f"value-{marker}")

        g = Graph()
        g.add((subject, predicate, obj))

        adapter.insert(g, graph_name)

        named_graph_result = list(
            adapter.query(
                f"""
                SELECT ?o WHERE {{
                    GRAPH <{graph_name}> {{
                        <{subject}> <{predicate}> ?o .
                    }}
                }}
                """
            )
        )
        assert len(named_graph_result) == 1
        assert str(named_graph_result[0].o) == str(obj)

        adapter.remove(g, graph_name)

        named_graph_result_after_delete = list(
            adapter.query(
                f"""
                SELECT ?o WHERE {{
                    GRAPH <{graph_name}> {{
                        <{subject}> <{predicate}> ?o .
                    }}
                }}
                """
            )
        )
        assert len(named_graph_result_after_delete) == 0

    def test_named_graph_management_roundtrip(
        self, adapter, supports_graph_management: bool
    ):
        if not supports_graph_management:
            pytest.skip("Adapter does not support graph management")

        marker = uuid.uuid4().hex
        graph_name = URIRef(f"http://test.example.org/graph-management/{marker}")
        subject = URIRef(f"http://test.example.org/{marker}/entity")
        predicate = URIRef("http://test.example.org/value")
        obj = Literal(f"value-{marker}")

        g = Graph()
        g.add((subject, predicate, obj))

        adapter.create_graph(graph_name)
        adapter.insert(g, graph_name)

        listed_graphs = adapter.list_graphs()
        assert graph_name in listed_graphs

        adapter.clear_graph(graph_name)

        after_clear = list(
            adapter.query(
                f"""
                SELECT ?o WHERE {{
                    GRAPH <{graph_name}> {{
                        <{subject}> <{predicate}> ?o .
                    }}
                }}
                """
            )
        )
        assert len(after_clear) == 0

        adapter.drop_graph(graph_name)

        listed_graphs_after_drop = adapter.list_graphs()
        assert graph_name not in listed_graphs_after_drop

    # --- streamed reads

    def _streamed_graph(self, adapter):
        marker = uuid.uuid4().hex
        graph_name = URIRef(f"http://test.example.org/stream/{marker}")
        ex = f"http://test.example.org/{marker}/"
        g = Graph()
        g.add((URIRef(ex + "a"), URIRef(ex + "label"), Literal("Alice", lang="en")))
        g.add((URIRef(ex + "a"), URIRef(ex + "age"), Literal(42)))
        g.add((URIRef(ex + "b"), URIRef(ex + "label"), Literal('tab\there "quoted"')))
        adapter.insert(g, graph_name)
        return graph_name, g, ex

    def test_query_stream_reads_select_rows_like_query(
        self, adapter, supports_named_graphs: bool
    ):
        if not supports_named_graphs:
            pytest.skip("Adapter does not support named graphs")
        graph_name, g, ex = self._streamed_graph(adapter)
        sparql = (
            f"SELECT ?s ?label ?age WHERE {{ GRAPH <{graph_name}> {{"
            f" ?s <{ex}label> ?label OPTIONAL {{ ?s <{ex}age> ?age }} }} }} ORDER BY ?s"
        )
        try:
            with adapter.query_stream(sparql) as result:
                assert result.result_type == "SELECT"
                assert result.vars == ["s", "label", "age"]
                rows = list(result.rows)
            assert rows == [
                {
                    "s": URIRef(ex + "a"),
                    "label": Literal("Alice", lang="en"),
                    "age": Literal(42),
                },
                {"s": URIRef(ex + "b"), "label": Literal('tab\there "quoted"')},
            ]
        finally:
            adapter.remove(g, graph_name)

    def test_query_stream_answers_ask_and_export_reads_one_graph(
        self, adapter, supports_named_graphs: bool
    ):
        if not supports_named_graphs:
            pytest.skip("Adapter does not support named graphs")
        graph_name, g, ex = self._streamed_graph(adapter)
        try:
            with adapter.query_stream(
                f"ASK {{ GRAPH <{graph_name}> {{ ?s <{ex}age> 42 }} }}"
            ) as asked:
                assert (asked.result_type, asked.ask_answer) == ("ASK", True)
            with adapter.export(graph_name) as triples:
                assert set(triples) == set(g)
        finally:
            adapter.remove(g, graph_name)


class ConfinedQueryContract:
    """``query_dataset`` / ``query_stream_dataset``: an adapter that
    confines queries reads only the graphs of the dataset it is given, whatever
    the query names. Mixed into an adapter's generic test."""

    @staticmethod
    def _seed(adapter, marker: str) -> tuple[URIRef, URIRef, URIRef]:
        readable = URIRef(f"http://test.example.org/{marker}/readable")
        hidden = URIRef(f"http://test.example.org/{marker}/hidden")
        predicate = URIRef(f"http://test.example.org/{marker}/p")
        for graph in (readable, hidden):
            g = Graph()
            g.add((URIRef(f"{graph}/s"), predicate, Literal(str(graph))))
            adapter.insert(g, graph)
        return readable, hidden, predicate

    def test_a_confined_query_reads_only_its_dataset(self, adapter):
        from naas_abi_core.services.triple_store.TripleStorePorts import QueryDataset

        readable, hidden, p = self._seed(adapter, uuid.uuid4().hex)
        only = QueryDataset(False, (readable,), (readable,))

        def objects(query: str, dataset: QueryDataset) -> list[str]:
            return sorted(str(row[0]) for row in adapter.query_dataset(query, dataset))

        any_graph = f"SELECT ?o WHERE {{ GRAPH ?g {{ ?s <{p}> ?o }} }}"
        assert objects(any_graph, only) == [str(readable)]
        # The dataset wins over the query's own FROM and GRAPH <iri>.
        assert objects(f"SELECT ?o FROM <{hidden}> WHERE {{ ?s <{p}> ?o }}", only) == [
            str(readable)
        ]
        assert (
            objects(f"SELECT ?o WHERE {{ GRAPH <{hidden}> {{ ?s <{p}> ?o }} }}", only)
            == []
        )
        # No graph at all reads nothing, the default graph included.
        nothing = QueryDataset()
        assert objects(any_graph, nothing) == []
        assert objects(f"SELECT ?o WHERE {{ ?s <{p}> ?o }}", nothing) == []

    def test_a_confined_stream_reads_only_its_dataset(self, adapter):
        from naas_abi_core.services.triple_store.TripleStorePorts import QueryDataset

        readable, _hidden, p = self._seed(adapter, uuid.uuid4().hex)
        with adapter.query_stream_dataset(
            f"CONSTRUCT {{ ?s <{p}> ?o }} WHERE {{ GRAPH ?g {{ ?s <{p}> ?o }} }}",
            QueryDataset(False, (), (readable,)),
        ) as result:
            assert sorted(str(o) for _, _, o in result.triples) == [str(readable)]


class FaithfulWriteContract:
    """``insert`` and ``remove`` store and remove exactly the triples they are
    given, blank nodes included, in the graph they are given (the default graph
    when it is ``None``), at any size (#1745). Mixed into an adapter's generic
    test.

    The tests on a refused request patch ``requests.post``: they are for the
    adapters that send SPARQL Update over HTTP with ``requests``."""

    PREFIXES = """
        @prefix owl: <http://www.w3.org/2002/07/owl#> .
        @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
        @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
    """

    def _structures(self, marker: str, members: int = 3) -> Graph:
        """An OWL restriction, a union (an RDF list) and a nested blank node."""
        ex = f"http://test.example.org/{marker}/"
        union = " ".join(f"<{ex}Member{n}>" for n in range(members))
        g = Graph()
        g.parse(
            data=f"""{self.PREFIXES}
            <{ex}Person> rdfs:subClassOf [
                a owl:Restriction ;
                owl:onProperty <{ex}hasName> ;
                owl:someValuesFrom xsd:string
            ] .
            <{ex}Party> owl:equivalentClass [ a owl:Class ; owl:unionOf ( {union} ) ] .
            <{ex}alice> <{ex}address> [ <{ex}street> "1 Main St" ;
                                        <{ex}geo> [ <{ex}lat> 48.85 ] ] .
            <{ex}alice> <{ex}name> "Alice" .
            """,
            format="turtle",
        )
        return g

    @staticmethod
    def _stored(adapter, graph_name: URIRef | None) -> Graph:
        stored = Graph()
        with adapter.export(graph_name) as triples:
            for triple in triples:
                stored.add(triple)
        return stored

    @staticmethod
    def _count(adapter, graph_name: URIRef | None) -> int:
        pattern = "?s ?p ?o"
        if graph_name is not None:
            pattern = f"GRAPH <{graph_name}> {{ {pattern} }}"
        rows = list(adapter.query(f"SELECT (COUNT(*) AS ?n) WHERE {{ {pattern} }}"))
        return int(rows[0][0])

    @staticmethod
    def _refuse_updates_over(monkeypatch, limit: int) -> list[str]:
        """A server (or the proxy before it) that answers 413 to a SPARQL Update
        body over ``limit`` bytes. Returns the URLs of the requests let through."""
        import requests

        post = requests.post
        sent: list[str] = []

        def refusing(url, *args, **kwargs):
            headers = kwargs.get("headers") or {}
            body = kwargs.get("data") or b""
            if (
                headers.get("Content-Type") == "application/sparql-update"
                and len(body) > limit
            ):
                refused = requests.Response()
                refused.status_code = 413
                refused.reason = "Payload Too Large"
                refused.url = url
                refused._content = b"request entity too large"
                return refused
            response = post(url, *args, **kwargs)
            sent.append(response.url)
            return response

        monkeypatch.setattr(requests, "post", refusing)
        return sent

    @pytest.mark.parametrize("named", [True, False], ids=["named", "default"])
    def test_blank_node_structures_round_trip(self, adapter, named: bool):
        from rdflib.compare import isomorphic

        marker = uuid.uuid4().hex
        graph_name = (
            URIRef(f"http://test.example.org/bnodes/{marker}") if named else None
        )
        g = self._structures(marker)

        adapter.insert(g, graph_name)
        try:
            assert isomorphic(self._stored(adapter, graph_name), g)
        finally:
            adapter.remove(g, graph_name)
        assert self._count(adapter, graph_name) == 0

    def test_removing_blank_node_structures_leaves_other_ones(self, adapter):
        from rdflib.compare import isomorphic

        marker = uuid.uuid4().hex
        graph_name = URIRef(f"http://test.example.org/bnodes/{marker}")
        kept, removed = self._structures(marker), self._structures(marker + "-gone")
        adapter.insert(kept + removed, graph_name)
        try:
            adapter.remove(removed, graph_name)
            assert isomorphic(self._stored(adapter, graph_name), kept)
        finally:
            adapter.remove(kept, graph_name)
        assert self._count(adapter, graph_name) == 0

    @pytest.mark.parametrize("named", [True, False], ids=["named", "default"])
    def test_more_than_100_000_triples_are_all_stored_then_all_removed(
        self, adapter, named: bool
    ):
        marker = uuid.uuid4().hex
        graph_name = (
            URIRef(f"http://test.example.org/large/{marker}") if named else None
        )
        ex = f"http://test.example.org/{marker}/"
        g = self._structures(marker)
        kind = URIRef(ex + "Entity")
        for n in range(100_001):
            g.add((URIRef(f"{ex}e{n}"), URIRef(ex + "kind"), kind))

        adapter.insert(g, graph_name)
        try:
            assert self._count(adapter, graph_name) == len(g)
        finally:
            adapter.remove(g, graph_name)
        assert self._count(adapter, graph_name) == 0

    def test_inserts_refused_as_too_large_still_land_in_the_named_graph(
        self, adapter, monkeypatch
    ):
        from rdflib.compare import isomorphic

        marker = uuid.uuid4().hex
        graph_name = URIRef(f"http://test.example.org/refused/{marker}")
        ex = f"http://test.example.org/{marker}/"
        # A union of 200 classes is one blank-node structure far over the limit.
        g = self._structures(marker, members=200)
        for n in range(100):
            g.add((URIRef(f"{ex}e{n}"), URIRef(ex + "n"), Literal(n)))
        sent = self._refuse_updates_over(monkeypatch, limit=2_000)

        adapter.insert(g, graph_name)
        monkeypatch.undo()
        try:
            assert isomorphic(self._stored(adapter, graph_name), g)
            assert self._count(adapter, None) == 0  # nothing in the default graph
            assert sent  # smaller requests went through
        finally:
            adapter.remove(g, graph_name)
        assert self._count(adapter, graph_name) == 0

    def test_removes_refused_as_too_large_still_remove_and_never_insert(
        self, adapter, monkeypatch
    ):
        marker = uuid.uuid4().hex
        graph_name = URIRef(f"http://test.example.org/refused/{marker}")
        ex = f"http://test.example.org/{marker}/"
        g = self._structures(marker)
        for n in range(100):
            g.add((URIRef(f"{ex}e{n}"), URIRef(ex + "n"), Literal(n)))
        adapter.insert(g, graph_name)
        self._refuse_updates_over(monkeypatch, limit=2_000)

        adapter.remove(g, graph_name)
        monkeypatch.undo()

        assert self._count(adapter, graph_name) == 0
        assert self._count(adapter, None) == 0

    def test_a_triple_store_snapshot_round_trips_onto_this_adapter(
        self, adapter, tmp_path
    ):
        """The snapshot of #1738, taken from this adapter and restored onto it,
        gives back every graph as it was: blank nodes, literals, graph names."""
        from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (
            ObjectStorageSecondaryAdapterFS,
        )
        from naas_abi_core.services.object_storage.ObjectStorageService import (
            ObjectStorageService,
        )
        from naas_abi_core.services.triple_store.TripleStoreService import (
            TripleStoreService,
        )
        from naas_abi_core.services.triple_store_snapshot.adapters.secondary.SnapshotCodecNQuadsGzip import (
            SnapshotCodecNQuadsGzip,
        )
        from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotService import (
            TripleStoreSnapshotService,
        )
        from rdflib.compare import isomorphic
        from rdflib.namespace import RDFS, XSD

        marker = uuid.uuid4().hex
        ex = f"http://test.example.org/{marker}/"
        graph_name = URIRef(f"http://test.example.org/snapshot/{marker}")
        g = self._structures(marker)
        deal = URIRef(ex + "deal")
        g.add((deal, RDFS.label, Literal("Acme renewal", lang="en")))
        g.add((deal, RDFS.label, Literal("Renouvellement Acme", lang="fr")))
        g.add((deal, URIRef(ex + "amount"), Literal("1250.50", datatype=XSD.decimal)))
        g.add((deal, URIRef(ex + "note"), Literal('multi\nline "quoted"')))
        store = TripleStoreService(adapter)
        store.insert(g, graph_name)
        try:
            before = {name: self._stored(adapter, name) for name in store.list_graphs()}
            snapshots = TripleStoreSnapshotService(
                store,
                ObjectStorageService(
                    ObjectStorageSecondaryAdapterFS(str(tmp_path / "storage"))
                ),
                SnapshotCodecNQuadsGzip(),
                batch_size=7,
            )
            manifest = snapshots.take_snapshot()
            store.clear_graph(graph_name)

            snapshots.restore(manifest.id)

            # As the store held them: it may write a literal in its canonical
            # form ("1250.50" as "1250.5").
            assert len(before[graph_name]) == len(g)
            for name, triples in before.items():
                assert isomorphic(self._stored(adapter, name), triples), name
        finally:
            adapter.remove(g, graph_name)
        assert self._count(adapter, graph_name) == 0
