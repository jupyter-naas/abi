import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import rdflib
from rdflib import Graph, URIRef
from rdflib.term import Node

Triple = tuple[Node, Node, Node]


class Exceptions:
    class InvalidRequest(ValueError):
        """A request refused for what it says (a SPARQL the authorization cannot
        classify, a malformed IRI): its message is safe to show the caller. Any
        other ``ValueError`` comes from a backend and is not."""

    class SubjectNotFoundError(Exception):
        pass

    class SubscriptionNotFoundError(Exception):
        pass

    class ViewNotFoundError(Exception):
        pass

    class GraphNotFoundError(Exception):
        pass

    class InvalidSchemaError(Exception):
        """Schema content that cannot be loaded: not parseable, or it writes the
        service's own ``internal:`` vocabulary."""

    class GraphAlreadyExistsError(Exception):
        pass

    class RequestError(Exception):
        """Raised by HTTP-backed adapters when the triple-store server rejects a request.

        Carries the server's own diagnostics (status code + response body) so the
        domain layer can record a meaningful ``TripleStoreError`` event instead of a
        generic transport-error string. This is a plain-data domain exception: the
        ``TripleStoreService`` catches it without importing any HTTP library, keeping
        business logic technology-agnostic.

        Attributes:
            operation: The triple-store operation that failed (e.g. ``"update"``,
                ``"query"``, ``"acquire_write_lock"``).
            status_code: HTTP status returned by the server, when applicable.
            response_body: The server's response body (already truncated by the
                adapter), which holds the real cause — OOM, disk-full, lock abort,
                a TDB2 stack trace, etc.
            endpoint: The endpoint the request targeted.
            attempts: How many attempts were made before giving up.
        """

        def __init__(
            self,
            *,
            operation: str,
            message: str,
            status_code: int | None = None,
            response_body: str | None = None,
            endpoint: str | None = None,
            attempts: int | None = None,
        ) -> None:
            self.operation = operation
            self.status_code = status_code
            self.response_body = response_body
            self.endpoint = endpoint
            self.attempts = attempts
            super().__init__(message)

        def detail(self) -> str:
            """Single multi-line summary suitable for logs and event messages."""
            fields = [f"operation={self.operation}"]
            if self.status_code is not None:
                fields.append(f"status={self.status_code}")
            if self.endpoint:
                fields.append(f"endpoint={self.endpoint}")
            if self.attempts is not None:
                fields.append(f"attempts={self.attempts}")
            summary = f"{' '.join(fields)}: {super().__str__()}"
            if self.response_body:
                summary += f"\nServer response:\n{self.response_body}"
            return summary


class OntologyEvent(Enum):
    INSERT = "INSERT"
    DELETE = "DELETE"


@dataclass
class QueryStream:
    """A SPARQL result read incrementally.

    ``result_type`` is rdflib's: SELECT, ASK, CONSTRUCT or DESCRIBE. ``rows``
    (SELECT: variable name -> term, unbound variables absent) and ``triples``
    (CONSTRUCT/DESCRIBE) are single-use iterators, valid inside the
    ``query_stream`` block only; the one that does not apply is empty.
    """

    result_type: str
    vars: list[str] = field(default_factory=list)
    ask_answer: bool | None = None
    rows: Iterator[dict[str, Node]] = field(default_factory=lambda: iter(()))
    triples: Iterator[Triple] = field(default_factory=lambda: iter(()))

    @classmethod
    def from_result(cls, result: Any) -> "QueryStream":
        """Read a materialized result; some adapters return a bare bool (ASK)
        or a bare Graph (CONSTRUCT/DESCRIBE) instead of an rdflib Result."""
        if isinstance(result, bool):
            return cls("ASK", ask_answer=result)
        if isinstance(result, Graph):
            return cls("CONSTRUCT", triples=iter(result))
        if result.type == "ASK":
            return cls("ASK", ask_answer=bool(result.askAnswer))
        if result.type in ("CONSTRUCT", "DESCRIBE"):
            return cls(result.type, triples=iter(result.graph or ()))
        return cls(
            "SELECT",
            vars=[str(var) for var in result.vars or ()],
            rows=(
                {str(var): term for var, term in row.items() if term is not None}
                for row in result.bindings
            ),
        )


_IRI = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:[^\s<>\"{}|^`\\]*")


# A graph no store holds: it names an empty default graph, or no named graph,
# where a protocol has no other way to say "none".
NO_GRAPH = URIRef("urn:abi:iam:no-graph")


@dataclass(frozen=True)
class QueryDataset:
    """The RDF dataset a query may read, for a caller who may not read every
    graph. It replaces the query's own dataset clauses.

    * ``default_graph``: the store's own default graph is part of the query's
      default graph;
    * ``default_graphs``: named graphs merged into the query's default graph
      (``FROM``, or the allowed graphs of a store whose default graph is the
      union of its named graphs);
    * ``named_graphs``: the only graphs ``GRAPH`` reaches.
    """

    default_graph: bool = False
    default_graphs: tuple[URIRef, ...] = ()
    named_graphs: tuple[URIRef, ...] = ()


class DatasetRestrictionUnsupported(NotImplementedError):
    """The store cannot confine a query to some of its graphs."""


def dataset_parameters(
    dataset: QueryDataset, *, default_graph_iri: str | None
) -> list[tuple[str, str]]:
    """SPARQL Protocol ``default-graph-uri`` / ``named-graph-uri`` parameters.

    They take precedence over the query's own ``FROM`` and ``FROM NAMED``.
    ``default_graph_iri`` names the store's own default graph where the store
    has a name for it (Jena: ``urn:x-arq:DefaultGraph``); without one, the
    store's default graph is kept by sending no ``default-graph-uri``.
    """
    parameters: list[tuple[str, str]] = []
    defaults = [str(graph) for graph in dataset.default_graphs]
    if dataset.default_graph:
        if default_graph_iri is not None:
            defaults.append(default_graph_iri)
        elif defaults:
            raise DatasetRestrictionUnsupported(
                "This store cannot merge its default graph with named graphs"
            )
    if defaults or not dataset.default_graph:
        parameters += [("default-graph-uri", g) for g in defaults or [str(NO_GRAPH)]]
    named = [str(graph) for graph in dataset.named_graphs] or [str(NO_GRAPH)]
    parameters += [("named-graph-uri", g) for g in named]
    return parameters


def checked_iri(value: object) -> str:
    """``value`` as an absolute IRI, else ``Exceptions.InvalidRequest``.

    What IAM checks and what a store runs must be the same string: a name with
    a ``>``, ``{``, a space or a newline is no IRI, and interpolated into SPARQL
    it would close the IRI and carry operations of its own.
    """
    text = str(value)
    if not _IRI.fullmatch(text):
        raise Exceptions.InvalidRequest(f"Not an absolute IRI: {text!r}")
    return text


def iri_n3(value: object) -> str:
    """``<iri>`` for SPARQL, after ``checked_iri``: what an adapter that builds
    SPARQL from a string interpolates."""
    return f"<{checked_iri(value)}>"


def graph_export_query(graph_name: URIRef) -> str:
    """The CONSTRUCT reading every triple of one named graph."""
    return f"CONSTRUCT {{ ?s ?p ?o }} WHERE {{ GRAPH {iri_n3(graph_name)} {{ ?s ?p ?o }} }}"


class ITripleStorePort(ABC):
    # Whether a query's default graph is the union of the named graphs.
    union_default_graph: bool = False
    # Whether the store keeps named graphs it lists, creates and clears one by
    # one. The filesystem and object storage adapters do not (their graph
    # methods raise NotImplementedError): snapshots need it.
    supports_graph_management: bool = True

    @abstractmethod
    def insert(self, triples: Graph, graph_name: URIRef):
        pass

    @abstractmethod
    def remove(self, triples: Graph, graph_name: URIRef):
        pass

    @abstractmethod
    def get(self) -> Graph:
        pass

    @abstractmethod
    def handle_view_event(
        self,
        view: tuple[URIRef | None, URIRef | None, URIRef | None],
        event: OntologyEvent,
        triple: tuple[URIRef | None, URIRef | None, URIRef | None],
    ):
        pass

    @abstractmethod
    def query(self, query: str) -> rdflib.query.Result:
        pass

    @abstractmethod
    def query_view(self, view: str, query: str) -> rdflib.query.Result:
        pass

    @abstractmethod
    def get_subject_graph(self, subject: URIRef, graph_name: str | URIRef) -> Graph:
        pass

    @abstractmethod
    def create_graph(self, graph_name: URIRef):
        """Create a named graph.

        Raises:
            Exceptions.GraphAlreadyExistsError: When graph already exists and backend can detect it.
        """

    @abstractmethod
    def clear_graph(self, graph_name: URIRef):
        """Clear triples from a graph.

        Raises:
            Exceptions.GraphNotFoundError: When graph does not exist and backend can detect it.
        """

    @abstractmethod
    def drop_graph(self, graph_name: URIRef):
        """Drop a graph.

        Raises:
            Exceptions.GraphNotFoundError: When graph does not exist and backend can detect it.
        """

    @abstractmethod
    def list_graphs(self) -> list[URIRef]:
        pass

    # Streaming reads. These
    # defaults read the materialized result; adapters that can stream from
    # their backend override them.

    @contextmanager
    def query_stream(self, query: str) -> Iterator[QueryStream]:
        """Run a SPARQL query and read its result incrementally, inside the block."""
        yield QueryStream.from_result(self.query(query))

    # Confined reads: a query over the graphs its caller may read.
    # A store that cannot confine a query keeps these defaults, and such a
    # caller's queries are refused.

    def query_dataset(self, query: str, dataset: QueryDataset) -> Any:
        """Run a SPARQL query over ``dataset`` instead of the whole store."""
        raise DatasetRestrictionUnsupported(
            f"{type(self).__name__} cannot confine a query to some graphs"
        )

    @contextmanager
    def query_stream_dataset(
        self, query: str, dataset: QueryDataset
    ) -> Iterator[QueryStream]:
        """``query_stream`` over ``dataset`` instead of the whole store."""
        yield QueryStream.from_result(self.query_dataset(query, dataset))

    @contextmanager
    def export(self, graph_name: URIRef | None = None) -> Iterator[Iterator[Triple]]:
        """Every triple of one named graph, or of the store as ``get()`` returns it."""
        if graph_name is None:
            yield iter(self.get())
            return
        with self.query_stream(graph_export_query(graph_name)) as result:
            yield result.triples


class ITripleStoreService(ABC):
    __ontology_adaptor: ITripleStorePort

    @property
    def supports_graph_management(self) -> bool:
        """Whether the store lists, creates and clears one named graph at a time
        (``ITripleStorePort.supports_graph_management``)."""
        return True

    __event_listeners: dict[
        tuple, dict[OntologyEvent, list[tuple[str, Callable, bool]]]
    ]

    __views: list[tuple[URIRef | None, URIRef | None, URIRef | None]]

    @abstractmethod
    def subscribe(
        self,
        topic: tuple[URIRef | None, URIRef | None, URIRef | None],
        callback: Callable[[bytes], None],
        event_type: OntologyEvent | None = None,
        graph_name: URIRef | str = "*",
    ) -> None:
        """
        Register a callback function to receive notifications for triple store events matching the given
        subject-predicate-object (SPO) pattern.

        This subscription method allows users to listen for INSERT and/or DELETE events—indicated by
        `event_type`—emitted when triples in the store match the specified SPO pattern. Each
        element of the `topic` tuple can be a URIRef to filter on that subject, predicate, or object.
        Specifying None in any position acts as a wildcard, matching any value for that component.

        The provided callback will be invoked with the serialized triple event (as bytes) for
        each matching occurrence.

        Args:
            topic (tuple[URIRef | None, URIRef | None, URIRef | None]):
                The subject, predicate, object pattern to match. Use None for any element to match all.
            callback (Callable[[bytes], None]):
                Function that is called with serialized triple event bytes when a match occurs.
            event_type (OntologyEvent | None, optional):
                Restrict matches to INSERT, DELETE, or receive both event types if None. Defaults to None.

        Returns:
            str: A unique subscription ID that can later be used to unsubscribe.

        Example:
            >>> def print_triple(triple: bytes):
            ...     print(triple)
            >>> subscription_id = triple_store_service.subscribe(
            ...     (None, RDF.type, None), print_triple, OntologyEvent.INSERT)
        """

    # @abstractmethod
    # def unsubscribe(self, subscription_id: str):
    #     """Unsubscribe from events using a subscription ID.

    #     This method removes a subscription based on its ID, stopping any further callbacks
    #     for that subscription.

    #     Args:
    #         subscription_id (str): The subscription ID returned from a previous subscribe() call

    #     Raises:
    #         SubscriptionNotFoundError: If no subscription exists with the provided ID

    #     Returns:
    #         None
    #     """
    #     pass

    @abstractmethod
    def insert(
        self,
        triples: Graph,
        graph_name: URIRef,
        *,
        timeout_seconds: float | None = None,
    ):
        """Insert triples from the provided graph into the store.

        This method takes a graph of triples and inserts them into the triple store. The triples
        are partitioned and stored by subject to enable efficient subject-based querying.

        Args:
            triples (Graph): The RDF graph containing triples to insert
            graph_name (URIRef): Named graph URI target.
            timeout_seconds: how long the caller waits when the store is served
                by another process (a write can queue behind a long one); an
                in-process store runs to completion. ``None`` keeps the
                adapter's default.

        Returns:
            None
        """

    @abstractmethod
    def remove(
        self,
        triples: Graph,
        graph_name: URIRef,
        *,
        timeout_seconds: float | None = None,
    ):
        """Remove triples from the provided graph from the store.

        This method takes a graph of triples and removes them from the triple store. The triples
        are matched against existing triples and removed where matches are found.

        Args:
            triples (Graph): The RDF graph containing triples to remove
            graph_name (URIRef): Named graph URI target.
            timeout_seconds: as for ``insert``.

        Returns:
            None
        """

    @abstractmethod
    def get(self) -> Graph:
        """Get the complete RDF graph from the triple store.

        This method retrieves and returns the full RDF graph containing all triples
        stored in the triple store.

        Returns:
            Graph: The complete RDF graph containing all stored triples
        """

    @abstractmethod
    def query(self, query: str) -> rdflib.query.Result:
        """Execute a SPARQL query against the triple store.

        This method executes the provided SPARQL query string against all triples in the store
        and returns the results as a new RDF graph.

        Args:
            query (str): The SPARQL query string to execute against the triple store

        Returns:
            Graph: A new RDF graph containing the query results

        Example:
            >>> store.query("SELECT ?s WHERE { ?s a owl:Class }")
        """

    @abstractmethod
    def query_view(self, view: str, query: str) -> rdflib.query.Result:
        pass

    @abstractmethod
    def get_subject_graph(self, subject: str, graph_name: str | URIRef) -> Graph:
        """Get the RDF graph containing all triples for a specific subject.

        This method retrieves and returns an RDFlib Graph containing all triples
        that have the specified subject.

        Args:
            subject (str): The subject to retrieve triples for

        Returns:
            Graph: An RDFlib Graph containing all triples for the specified subject

        Raises:
            SubjectNotFoundError: If no triples exist with the specified subject
        """

    @abstractmethod
    def create_graph(self, graph_name: URIRef, *, timeout_seconds: float | None = None):
        """Create an empty named graph in the underlying store.

        Args:
            graph_name (URIRef): URI of the graph to create
            timeout_seconds: as for ``insert``.

        Returns:
            None

        Raises:
            Exceptions.GraphAlreadyExistsError: When graph already exists and backend can detect it.
        """

    @abstractmethod
    def clear_graph(self, graph_name: URIRef, *, timeout_seconds: float | None = None):
        """Clear triples from a graph.

        Args:
            graph_name (URIRef | None): Target named graph URI. If None, clear default graph.
            timeout_seconds: as for ``insert``.

        Returns:
            None

        Raises:
            Exceptions.GraphNotFoundError: When graph does not exist and backend can detect it.
        """

    @abstractmethod
    def drop_graph(self, graph_name: URIRef, *, timeout_seconds: float | None = None):
        """Drop a named graph and all its triples.

        Args:
            graph_name (URIRef): URI of the graph to drop
            timeout_seconds: as for ``insert``.

        Returns:
            None

        Raises:
            Exceptions.GraphNotFoundError: When graph does not exist and backend can detect it.
        """

    @abstractmethod
    def list_graphs(self) -> list[URIRef]:
        """List named graph URIs currently present in the store.

        Returns:
            list[URIRef]: Distinct named graph URIs.
        """

    @abstractmethod
    def query_stream(self, query: str) -> AbstractContextManager[QueryStream]:
        """Run a SPARQL query and read its result incrementally.

        Constant memory where the backend streams; read ``rows`` or ``triples``
        inside the ``with`` block.
        """

    @abstractmethod
    def export(
        self, graph_name: URIRef | None = None
    ) -> AbstractContextManager[Iterator[Triple]]:
        """Read every triple of one named graph (or of the store, as ``get()``)."""

    @abstractmethod
    def load_schema(self, filepath: str):
        """Load an RDF/OWL schema file into the triple store.

        This method takes a file path string pointing to an RDF/OWL schema file,
        loads it into an RDFlib Graph, and inserts all schema triples into the triple store.
        The schema defines the ontology structure including classes, properties and restrictions.

        Args:
            filepath (str): Path to the RDF/OWL schema file to load

        Returns:
            None

        Example:
            >>> store.load_schema("path/to/schema.ttl")
        """

    @abstractmethod
    def load_schema_content(
        self,
        source: str,
        content: str,
        file_last_update_time: float | None = None,
    ) -> bool:
        """Load Turtle ``content`` into the schema graph, keyed by ``source``.

        Same bookkeeping as ``load_schema``, for a schema that is not a file of
        this process (a remote module's ontology, ``module/<id>/<path>``).

        Returns:
            bool: True when the schema graph was written, False when ``source``
                already held this content.

        Raises:
            Exceptions.InvalidSchemaError: Content that is not Turtle (nothing
                is written), or that uses the service's ``internal:`` vocabulary.
        """

    @abstractmethod
    def get_schema_graph(self) -> Graph:
        """Get the RDF graph containing just the schema/ontology triples.

        This method returns an RDFlib Graph containing only the schema/ontology triples
        that define classes, properties, and other structural elements. It excludes
        instance data triples.

        Returns:
            Graph: An RDF graph containing only the schema/ontology triples

        Example:
            >>> schema = store.get_schema_graph()
        """
