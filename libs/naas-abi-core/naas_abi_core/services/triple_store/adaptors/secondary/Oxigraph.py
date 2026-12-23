"""
Oxigraph Triple Store Adapter

This module provides an adapter for connecting to Oxigraph graph database instances,
enabling lightweight, high-performance RDF triple storage and SPARQL querying capabilities.

Features:
- Direct HTTP/REST API connection to Oxigraph
- Full SPARQL 1.1 query and update operations
- Named graph support
- RDFLib integration for seamless graph operations
- Minimal resource footprint, ideal for development and Apple Silicon

Classes:
    Oxigraph: Triple store adapter for Oxigraph instances

Example:
    >>> oxigraph = Oxigraph(
    ...     oxigraph_url="http://localhost:7878"
    ... )
    >>>
    >>> # Insert RDF triples
    >>> graph = Graph()
    >>> graph.add((URIRef("http://example.org/person1"),
    ...           RDF.type,
    ...           URIRef("http://example.org/Person")))
    >>> oxigraph.insert(graph)
    >>>
    >>> # Query the data
    >>> results = oxigraph.query("SELECT ?s ?p ?o WHERE { ?s ?p ?o }")

Author: ABI Project
License: MIT
"""

import logging
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import NamedTuple
from urllib.parse import quote

import rdflib
import requests
from naas_abi_core.services.triple_store.adaptors.secondary.base import sparql_stream
from naas_abi_core.services.triple_store.adaptors.secondary.base.sparql_batches import (
    blank_node_units,
    byte_batches,
)
from naas_abi_core.services.triple_store.resolve import (
    abi_dev_oxigraph_token_for,
    resolve_local_http_url,
)
from naas_abi_core.services.triple_store.TripleStorePorts import (
    Exceptions,
    ITripleStorePort,
    OntologyEvent,
    QueryDataset,
    QueryStream,
    Triple,
    checked_iri,
    dataset_parameters,
    graph_export_query,
    iri_n3,
)
from rdflib import BNode, Graph, URIRef

logger = logging.getLogger(__name__)

_DEFAULT_OXIGRAPH_URL = "http://localhost:7878"


_UPDATE_KEYWORDS = (
    "INSERT",
    "DELETE",
    "CREATE",
    "DROP",
    "CLEAR",
    "LOAD",
    "COPY",
    "MOVE",
    "ADD",
)


def _is_update(query: str) -> bool:
    return query.strip().upper().startswith(_UPDATE_KEYWORDS)


# Bytes per SPARQL Update request: under the 1 MiB that a proxy often accepts
# by default (nginx's client_max_body_size).
DEFAULT_CHUNK_SIZE = 1_000_000


class _Unit(NamedTuple):
    """Triples sent whole in one request (one triple, or a blank-node
    structure), their SPARQL text and its size in bytes. ``operation``: the
    text is an update operation of its own, not statements of a DATA block."""

    triples: list[Triple]
    text: str
    size: int
    operation: bool = False


def _unit_size(unit: _Unit) -> int:
    return unit.size


def _has_blank_node(triple: Triple) -> bool:
    return any(isinstance(term, BNode) for term in triple)


def _statements(triples: list[Triple]) -> str:
    return "".join(f"{s.n3()} {p.n3()} {o.n3()} .\n" for s, p, o in triples)


def _in_graph(pattern: str, graph_name: URIRef | None) -> str:
    """``pattern`` in ``graph_name``, or as it is for the default graph."""
    if graph_name is None:
        return pattern
    return f"GRAPH {iri_n3(graph_name)} {{\n{pattern}}}\n"


def _insert_data(statements: str, graph_name: URIRef | None) -> str:
    return f"INSERT DATA {{\n{_in_graph(statements, graph_name)}}}"


def _delete_data(statements: str, graph_name: URIRef | None) -> str:
    return f"DELETE DATA {{\n{_in_graph(statements, graph_name)}}}"


def _delete_where(triples: list[Triple], graph_name: URIRef | None) -> str:
    """Delete one blank-node structure: a variable for each of its blank nodes,
    bound to blank nodes only."""
    variables: dict[BNode, str] = {}

    def term(node) -> str:
        if isinstance(node, BNode):
            return variables.setdefault(node, f"?b{len(variables)}")
        return node.n3()

    pattern = "".join(f"{term(s)} {term(p)} {term(o)} .\n" for s, p, o in triples)
    blank = " && ".join(f"isBlank({variable})" for variable in variables.values())
    return (
        f"DELETE {{\n{_in_graph(pattern, graph_name)}}}\n"
        f"WHERE {{\n{_in_graph(pattern, graph_name)}FILTER({blank})\n}}"
    )


class Oxigraph(ITripleStorePort):
    """
    Oxigraph Triple Store Adapter

    This adapter provides a connection to Oxigraph graph database instances,
    enabling storage and querying of RDF triples using SPARQL. It implements
    the ITripleStorePort interface for seamless integration with the triple
    store service.

    The adapter handles:
    - HTTP REST API communication with Oxigraph
    - SPARQL query and update operations
    - RDFLib Graph integration
    - Content negotiation for different RDF formats

    Attributes:
        oxigraph_url (str): Base URL of the Oxigraph instance
        query_endpoint (str): SPARQL query endpoint URL
        update_endpoint (str): SPARQL update endpoint URL
        store_endpoint (str): RDF store endpoint URL
        timeout (int): HTTP request timeout in seconds

    Example:
        >>> oxigraph = Oxigraph(
        ...     oxigraph_url="http://localhost:7878"
        ... )
        >>>
        >>> # Create and insert triples
        >>> from rdflib import Graph, URIRef, RDF, Literal
        >>> g = Graph()
        >>> g.add((URIRef("http://example.org/alice"),
        ...        RDF.type,
        ...        URIRef("http://example.org/Person")))
        >>> g.add((URIRef("http://example.org/alice"),
        ...        URIRef("http://example.org/name"),
        ...        Literal("Alice")))
        >>> oxigraph.insert(g)
        >>>
        >>> # Query the data
        >>> result = oxigraph.query('''
        ...     SELECT ?person ?name WHERE {
        ...         ?person a <http://example.org/Person> .
        ...         ?person <http://example.org/name> ?name .
        ...     }
        ... ''')
        >>> for row in result:
        ...     print(f"Person: {row.person}, Name: {row.name}")
    """

    def __init__(
        self,
        oxigraph_url: str = _DEFAULT_OXIGRAPH_URL,
        timeout: int = 60,
        token: str | None = None,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
    ):
        """
        Initialize Oxigraph adapter.

        Args:
            oxigraph_url (str): Base URL of the Oxigraph instance.
                Defaults to "http://localhost:7878".
                Overridden by the ``OXIGRAPH_URL`` env var when set — this
                lets ``abi dev`` inject a per-worktree URL without rewriting
                the config file.
            timeout (int): Request timeout in seconds. Defaults to 60
            token (str, optional): Bearer token sent with every request.
                Defaults to the ``OXIGRAPH_TOKEN`` env var, which ``abi dev``
                sets to its SPARQL server's per-run token, then, when the URL
                is the local ``abi dev`` server's (loopback, at its port), to
                that server's token.
            chunk_size (int): Maximum size in bytes of one SPARQL Update
                request of ``insert`` and ``remove``. Defaults to 1,000,000.

        Raises:
            requests.exceptions.ConnectionError: If Oxigraph is not accessible
        """
        if oxigraph_url == _DEFAULT_OXIGRAPH_URL:
            oxigraph_url = resolve_local_http_url(
                "oxigraph",
                env_var="OXIGRAPH_URL",
                default_url=_DEFAULT_OXIGRAPH_URL,
            )
        else:
            oxigraph_url = os.environ.get("OXIGRAPH_URL", oxigraph_url)
        self.oxigraph_url = oxigraph_url.rstrip("/")
        self.query_endpoint = f"{self.oxigraph_url}/query"
        self.update_endpoint = f"{self.oxigraph_url}/update"
        self.store_endpoint = f"{self.oxigraph_url}/store"
        self.timeout = timeout
        self.chunk_size = chunk_size
        # The local `abi dev` server's own token, when this URL is that server.
        token = (
            token
            or os.environ.get("OXIGRAPH_TOKEN")
            or abi_dev_oxigraph_token_for(self.oxigraph_url)
        )
        self._auth: dict[str, str] = (
            {"Authorization": f"Bearer {token}"} if token else {}
        )

        # Test connection
        self._test_connection()

        logger.info(f"Oxigraph adapter initialized with endpoint: {self.oxigraph_url}")

    def _test_connection(self):
        """
        Test if Oxigraph is accessible.

        Raises:
            requests.exceptions.ConnectionError: If Oxigraph is not accessible
        """
        try:
            response = requests.get(
                self.query_endpoint,
                params={"query": "SELECT * WHERE { ?s ?p ?o } LIMIT 1"},
                headers=self._auth,
                timeout=self.timeout,
            )
            response.raise_for_status()
        except Exception as e:
            logger.error(f"Failed to connect to Oxigraph at {self.oxigraph_url}: {e}")
            raise

    # --- writes ---------------------------------------------------------------
    # A write is cut into SPARQL Update requests of at most ``chunk_size`` bytes
    # (``base/sparql_batches.py``), each blank-node structure whole in one request,
    # since a store gives fresh blank nodes to each request.

    def insert(self, triples: Graph, graph_name: URIRef | None):
        """
        Insert RDF triples into Oxigraph, blank nodes included.

        The triples go into ``graph_name``, or the default graph when it is
        ``None``, as ``INSERT DATA`` requests of at most ``chunk_size`` bytes.
        The triples that share a blank node always go in the same request. A
        request the server (or a proxy before it) refuses as too large (413) is
        split in two; a single blank-node structure still too large is posted
        as N-Triples to the Graph Store Protocol endpoint, into the same graph.

        Args:
            triples (Graph): RDFLib Graph containing triples to insert
            graph_name (URIRef | None): The named graph, ``None`` for the default graph

        Raises:
            requests.exceptions.HTTPError: If the insert operation fails
            requests.exceptions.Timeout: If the request times out
        """
        wrapper = _insert_data("", graph_name)  # validates the graph name first
        units = [
            _Unit(unit, text, len(text.encode("utf-8")))
            for unit in blank_node_units(triples)
            for text in [_statements(unit)]
        ]
        limit = self.chunk_size - len(wrapper.encode("utf-8"))
        for batch in byte_batches(units, _unit_size, limit):
            self._insert_batch(batch, graph_name)
        logger.debug(f"Inserted {len(triples)} triples into Oxigraph")

    def _insert_batch(self, batch: list["_Unit"], graph_name: URIRef | None) -> None:
        response = self._update(
            _insert_data("".join(unit.text for unit in batch), graph_name)
        )
        if response.status_code != 413:
            response.raise_for_status()
            return
        if len(batch) > 1:
            half = len(batch) // 2
            self._insert_batch(batch[:half], graph_name)
            self._insert_batch(batch[half:], graph_name)
            return
        self._load(batch[0].triples, graph_name)

    def _load(self, triples: list[Triple], graph_name: URIRef | None) -> None:
        """POST ``triples`` as one N-Triples document to the Graph Store Protocol
        endpoint, into ``graph_name`` (``?graph=``) or the default graph
        (``?default``). One document, so its blank nodes stay one structure."""
        document = Graph()
        for triple in triples:
            document.add(triple)
        target = (
            "default"
            if graph_name is None
            else f"graph={quote(checked_iri(graph_name), safe='')}"
        )
        response = requests.post(
            f"{self.store_endpoint}?{target}",
            headers={**self._auth, "Content-Type": "application/n-triples"},
            data=document.serialize(format="nt", encoding="utf-8"),
            timeout=self.timeout,
        )
        response.raise_for_status()

    def remove(self, triples: Graph, graph_name: URIRef | None):
        """
        Remove RDF triples from Oxigraph, blank nodes included.

        The triples are removed from ``graph_name``, or the default graph when
        it is ``None``, by SPARQL Update requests of at most ``chunk_size``
        bytes: ``DELETE DATA`` for the triples without blank nodes, and for each
        blank-node structure a ``DELETE ... WHERE`` with a variable for each
        blank node (``DELETE DATA`` cannot name a stored blank node). A stored
        structure is removed when all its triples match, and every copy of it
        is removed. A request refused as too large (413) is split in two; one
        structure still too large raises. A remove never inserts.

        Args:
            triples (Graph): RDFLib Graph containing triples to remove
            graph_name (URIRef | None): The named graph, ``None`` for the default graph

        Raises:
            requests.exceptions.HTTPError: If the remove operation fails
        """
        wrapper = _delete_data("", graph_name)  # validates the graph name first
        units = []
        for unit in blank_node_units(triples):
            if _has_blank_node(unit[0]):
                text = _delete_where(unit, graph_name)
                units.append(_Unit(unit, text, len(text.encode("utf-8")) + 3, True))
            else:
                text = _statements(unit)
                units.append(_Unit(unit, text, len(text.encode("utf-8"))))
        limit = self.chunk_size - len(wrapper.encode("utf-8")) - 3
        for batch in byte_batches(units, _unit_size, limit):
            self._remove_batch(batch, graph_name)
        logger.debug(f"Removed {len(triples)} triples from Oxigraph")

    def _remove_batch(self, batch: list["_Unit"], graph_name: URIRef | None) -> None:
        ground = "".join(unit.text for unit in batch if not unit.operation)
        operations = [_delete_data(ground, graph_name)] if ground else []
        operations += [unit.text for unit in batch if unit.operation]
        response = self._update(" ;\n".join(operations))
        if response.status_code != 413:
            response.raise_for_status()
            return
        if len(batch) > 1:
            half = len(batch) // 2
            self._remove_batch(batch[:half], graph_name)
            self._remove_batch(batch[half:], graph_name)
            return
        raise requests.exceptions.HTTPError(
            f"Oxigraph refused as too large (413) the removal of "
            f"{len(batch[0].triples)} triple(s) that must go in one request "
            "(they share blank nodes): raise the request size limit of the "
            "server or of the proxy before it",
            response=response,
        )

    def _update(self, update: str) -> requests.Response:
        return requests.post(
            self.update_endpoint,
            headers={**self._auth, "Content-Type": "application/sparql-update"},
            data=update.encode("utf-8"),
            timeout=self.timeout,
        )

    def get(self) -> Graph:
        """
        Retrieve all triples from Oxigraph as an RDFLib Graph.

        Warning:
            This operation can be expensive for large datasets as it retrieves
            ALL triples from the database. Consider using query() with specific
            patterns for better performance.

        Returns:
            Graph: RDFLib Graph containing all triples from Oxigraph

        Raises:
            requests.exceptions.HTTPError: If the query fails
        """
        response = requests.get(
            self.store_endpoint,
            headers={**self._auth, "Accept": "text/turtle"},
            timeout=self.timeout,
        )

        response.raise_for_status()

        graph = Graph()
        graph.parse(data=response.text, format="turtle")
        return graph

    def handle_view_event(
        self,
        view: tuple[URIRef | None, URIRef | None, URIRef | None],
        event: OntologyEvent,
        triple: tuple[URIRef | None, URIRef | None, URIRef | None],
    ):
        """
        Handle ontology change events for views.

        Note:
            This method is part of the ITripleStorePort interface but is
            currently not implemented for Oxigraph. Override this method
            in a subclass if you need custom event handling.

        Args:
            view: View pattern (subject, predicate, object)
            event: Type of event (INSERT or DELETE)
            triple: The actual triple that triggered the event
        """

    def query(self, query: str) -> rdflib.query.Result:  # type: ignore
        return self._query(query)

    def query_dataset(self, query: str, dataset: QueryDataset) -> rdflib.query.Result:
        """``query`` over ``dataset``, sent as SPARQL Protocol parameters."""
        return self._query(query, dataset_parameters(dataset, default_graph_iri=None))

    def _query(
        self, query: str, params: list[tuple[str, str]] | None = None
    ) -> rdflib.query.Result:  # type: ignore
        """
        Execute a SPARQL query against Oxigraph.

        This method submits SPARQL queries (SELECT, CONSTRUCT, ASK, DESCRIBE)
        or updates (INSERT, DELETE, UPDATE) to Oxigraph and returns the results.

        Args:
            query (str): SPARQL query string

        Returns:
            rdflib.query.Result: Query results that can be iterated over

        Raises:
            requests.exceptions.HTTPError: If the query fails
            ValueError: If query type cannot be determined

        Example:
            >>> # SELECT query
            >>> result = oxigraph.query('''
            ...     SELECT ?person ?name WHERE {
            ...         ?person a <http://example.org/Person> .
            ...         ?person <http://example.org/name> ?name .
            ...     }
            ... ''')
            >>> for row in result:
            ...     print(f"Person: {row.person}, Name: {row.name}")
        """
        # Determine if this is a query or update
        is_update = _is_update(query)

        if is_update:
            response = self._update(query)
        else:
            # SPARQL Query
            response = requests.post(
                self.query_endpoint,
                headers={
                    **self._auth,
                    "Content-Type": "application/sparql-query",
                    "Accept": "application/sparql-results+json,application/n-triples",
                },
                params=params,
                data=query.encode("utf-8"),
                timeout=self.timeout,
            )

        response.raise_for_status()

        if is_update:
            # For updates, return an empty result
            return rdflib.query.Result("SELECT")

        # Parse the results based on content type
        content_type = response.headers.get("Content-Type", "")

        if "sparql-results" in content_type:
            # SELECT or ASK query - parse JSON results
            import json

            result_data = json.loads(response.text)

            if "boolean" in result_data:
                ask_result = rdflib.query.Result("ASK")
                ask_result.askAnswer = bool(result_data["boolean"])
                return ask_result

            from rdflib.term import BNode, Identifier, Literal, URIRef, Variable

            # Extract variables
            vars = result_data.get("head", {}).get("vars", [])
            bindings = result_data.get("results", {}).get("bindings", [])

            results: list[Mapping[Variable, Identifier]] = []

            for binding in bindings:
                row_values = {}

                for var in vars:
                    var_obj = Variable(var)

                    if var in binding:
                        binding_info = binding[var]
                        value_str = binding_info["value"]
                        binding_type = binding_info.get("type", "literal")

                        # Convert to appropriate RDFLib term
                        value: URIRef | BNode | Literal | None
                        if binding_type == "uri":
                            value = URIRef(value_str)
                        elif binding_type == "bnode":
                            value = BNode(value_str)
                        else:  # literal
                            datatype = binding_info.get("datatype")
                            lang = binding_info.get("xml:lang")

                            if datatype:
                                # Handle numeric datatypes
                                if datatype in [
                                    "http://www.w3.org/2001/XMLSchema#integer",
                                    "http://www.w3.org/2001/XMLSchema#long",
                                ]:
                                    try:
                                        value = Literal(
                                            int(value_str), datatype=URIRef(datatype)
                                        )
                                    except ValueError:
                                        value = Literal(
                                            value_str, datatype=URIRef(datatype)
                                        )
                                else:
                                    value = Literal(
                                        value_str, datatype=URIRef(datatype)
                                    )
                            elif lang:
                                value = Literal(value_str, lang=lang)
                            else:
                                value = Literal(value_str)

                        row_values[var_obj] = value

                # Unbound variables stay out of the binding; ResultRow reads them as None.
                results.append(row_values)

            # The port's rdflib Result (re-iterable), which the NATS primary can send;
            # a bare iterator of rows failed every SELECT over NATS with INTERNAL.
            select_result = rdflib.query.Result("SELECT")
            select_result.vars = [Variable(var) for var in vars]
            select_result.bindings = results
            return select_result
        elif "n-triples" in content_type or "turtle" in content_type:
            # CONSTRUCT or DESCRIBE query
            graph = Graph()
            format_type = "nt" if "n-triples" in content_type else "turtle"
            graph.parse(data=response.text, format=format_type)
            return graph  # type: ignore
        else:
            raise ValueError(f"Unexpected content type: {content_type}")

    @contextmanager
    def query_stream(self, query: str) -> Iterator[QueryStream]:
        """Read a query's result as Oxigraph writes it: TSV rows or N-Triples,
        parsed line by line."""
        with self._query_stream(query) as result:
            yield result

    @contextmanager
    def query_stream_dataset(
        self, query: str, dataset: QueryDataset
    ) -> Iterator[QueryStream]:
        params = dataset_parameters(dataset, default_graph_iri=None)
        with self._query_stream(query, params) as result:
            yield result

    @contextmanager
    def _query_stream(
        self, query: str, params: list[tuple[str, str]] | None = None
    ) -> Iterator[QueryStream]:
        if _is_update(query):
            with super().query_stream(query) as result:
                yield result
            return
        response = requests.post(
            self.query_endpoint,
            headers={
                **self._auth,
                "Content-Type": "application/sparql-query",
                "Accept": sparql_stream.ACCEPT,
            },
            params=params,
            data=query.encode("utf-8"),
            timeout=self.timeout,
            stream=True,
        )
        try:
            response.raise_for_status()
            yield sparql_stream.read_query_response(
                response, operation="query", endpoint=self.query_endpoint
            )
        finally:
            response.close()

    @contextmanager
    def export(self, graph_name: URIRef | None = None) -> Iterator[Iterator[Triple]]:
        query = (
            graph_export_query(graph_name)
            if graph_name is not None
            else "CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }"  # the default graph, as get()
        )
        with self.query_stream(query) as result:
            yield result.triples

    def query_view(self, view: str, query: str) -> rdflib.query.Result:  # type: ignore
        """
        Execute a SPARQL query against a specific view.

        Note:
            This implementation currently ignores the view parameter and
            executes the query against the entire dataset. Override this
            method if you need view-specific querying behavior.

        Args:
            view (str): View identifier (currently ignored)
            query (str): SPARQL query string

        Returns:
            rdflib.query.Result: Query results
        """
        return self.query(query)

    def get_subject_graph(self, subject: URIRef, graph_name: str | URIRef) -> Graph:
        """
        Get all triples for a specific subject as an RDFLib Graph.

        Args:
            subject (URIRef): The subject URI to get triples for

        Returns:
            Graph: RDFLib Graph containing all triples for the subject

        Example:
            >>> alice_uri = URIRef("http://example.org/alice")
            >>> alice_graph = oxigraph.get_subject_graph(alice_uri)
            >>> print(f"Alice has {len(alice_graph)} properties")
        """
        query = f"""
        CONSTRUCT {{ {iri_n3(subject)} ?p ?o }}
        WHERE {{ GRAPH {iri_n3(graph_name)} {{ {iri_n3(subject)} ?p ?o }} }}
        """

        result = self.query(query)

        if isinstance(result, Graph):
            return result
        else:
            # If query returns non-graph result, create empty graph
            return Graph()

    def create_graph(self, graph_name: URIRef) -> None:
        assert graph_name is not None
        assert isinstance(graph_name, URIRef)
        try:
            self.query(f"CREATE GRAPH {iri_n3(graph_name)}")
        except requests.exceptions.HTTPError as exc:
            # The server refuses CREATE GRAPH on an existing graph, empty ones
            # included (which list_graphs, reading triples, does not show).
            if exc.response is not None and "already exists" in exc.response.text:
                raise Exceptions.GraphAlreadyExistsError(
                    f"Graph {graph_name} already exists"
                ) from exc
            raise

    def clear_graph(self, graph_name: URIRef) -> None:
        assert graph_name is not None
        assert isinstance(graph_name, URIRef)
        self.query(f"CLEAR GRAPH {iri_n3(graph_name)}")

    def drop_graph(self, graph_name: URIRef) -> None:
        assert graph_name is not None
        assert isinstance(graph_name, URIRef)
        self.query(f"DROP GRAPH {iri_n3(graph_name)}")

    def list_graphs(self) -> list[URIRef]:
        result = self.query("SELECT DISTINCT ?g WHERE { GRAPH ?g { ?s ?p ?o } }")
        graphs: list[URIRef] = []
        for row in result:
            graph = getattr(row, "g", None)
            if isinstance(graph, URIRef):
                graphs.append(graph)
        return graphs


if __name__ == "__main__":
    """
    Example usage and interactive testing for Oxigraph adapter.
    
    Usage:
        python Oxigraph.py
    """
    import os

    from dotenv import load_dotenv

    load_dotenv()

    oxigraph_url = resolve_local_http_url(
        "oxigraph",
        env_var="OXIGRAPH_URL",
        default_url=_DEFAULT_OXIGRAPH_URL,
    )

    print(f"Connecting to Oxigraph at {oxigraph_url}")

    try:
        adapter = Oxigraph(oxigraph_url=oxigraph_url)
        print("✓ Connected successfully")

        # Test operations
        print("\nTesting basic operations...")

        # Create test data
        test_graph_name = URIRef("http://example.org/test/graph1")
        test_graph = Graph()
        test_subject = URIRef("http://example.org/test/person1")
        test_graph.add(
            (test_subject, rdflib.RDF.type, URIRef("http://example.org/Person"))
        )
        test_graph.add(
            (
                test_subject,
                URIRef("http://example.org/name"),
                rdflib.Literal("Test Person"),
            )
        )

        # Insert
        print("- Inserting test data...")
        adapter.insert(test_graph, test_graph_name)
        print("  ✓ Insert successful")

        # Query
        print("- Querying data...")
        result = adapter.query("SELECT (COUNT(*) as ?count) WHERE { ?s ?p ?o }")
        for row in result:  # type: ignore
            print(f"  Total triples: {row.count}")  # type: ignore

        # Get subject graph
        print("- Getting subject graph...")
        subject_graph = adapter.get_subject_graph(test_subject, test_graph_name)
        print(f"  Subject has {len(subject_graph)} triples")

        # Clean up
        print("- Removing test data...")
        adapter.remove(test_graph, test_graph_name)
        print("  ✓ Remove successful")

        print("\n✓ All tests passed!")

    except Exception as e:  # noqa: BLE001
        print(f"✗ Error: {e}")
        print("Make sure Oxigraph is running and accessible")
