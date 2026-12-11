"""No caller makes the store reach out: SERVICE and LOAD are refused for every
caller, broad ones and the engine included (finding F6 of #904).

The store would dereference the IRI itself (rdflib's ``urlopen``, any scheme
with ``file://`` among them, Oxigraph's and Fuseki's HTTP clients), from its own
host and network.
"""

from __future__ import annotations

import socket
import threading

import pytest
from naas_abi_core.engine.call_context import use_call_context
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.enforcement import internal_call
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.names import encode_segment
from naas_abi_core.services.iam.tests.data_service_contract import caller
from naas_abi_core.services.iam.tests.iam_harness import document, statement
from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__OxigraphEmbedded import (
    TripleStoreService__SecondaryAdaptor__OxigraphEmbedded as OxigraphEmbedded,
)
from naas_abi_core.services.triple_store.iam_catalog import CATALOG
from naas_abi_core.services.triple_store.TripleStorePorts import Exceptions
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from rdflib import Graph, Literal, URIRef

GRAPH = URIRef("http://g/shared")
# Refused: reaching out, or a request the service cannot tell about.
_REFUSED = (PermissionDeniedError, Exceptions.InvalidRequest)


class _Bus:
    def publish_many(self, *_args, **_kwargs) -> None:
        return None


class _Listener:
    """A local port that counts the connections it is asked for."""

    def __init__(self) -> None:
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen()
        self._socket.settimeout(0.2)
        self.port = self._socket.getsockname()[1]
        self.connections = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._socket.accept()
            except OSError:
                continue
            self.connections += 1
            connection.close()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self._socket.close()


@pytest.fixture
def listener():
    listening = _Listener()
    yield listening
    listening.close()


def _requests(url: str) -> list[str]:
    return [
        f"SELECT * WHERE {{ SERVICE <{url}> {{ ?s ?p ?o }} }}",
        f"select * where {{ service silent <{url}> {{ ?s ?p ?o }} }}",
        f"SELECT * WHERE {{ OPTIONAL {{ SERVICE <{url}> {{ ?s ?p ?o }} }} }}",
        (
            f"INSERT {{ GRAPH <{GRAPH}> {{ ?s ?p ?o }} }} "
            f"WHERE {{ SERVICE <{url}> {{ ?s ?p ?o }} }}"
        ),
        f"LOAD <{url}>",
        f"LOAD SILENT <{url}> INTO GRAPH <{GRAPH}>",
        "LOAD <file:///etc/hostname>",
        # SPARQL escapes are expanded before the request is parsed (rdflib,
        # Oxigraph, Fuseki): the keyword hides behind one.
        f"SELECT * WHERE {{ \\u0053ERVICE <{url}> {{ ?s ?p ?o }} }}",
        f"SELECT * WHERE {{ \\U00000053ervice\\u0020<{url}> {{ ?s ?p ?o }} }}",
        f"\\u004cOAD <{url}>",
        "\\u004COAD <file:///etc/hostname>",
        f"SELECT * WHERE {{ SERVICE # a comment\n <{url}> {{ ?s ?p ?o }} }}",
        f"PREFIX x: <{url}> SELECT * WHERE {{ SERVICE x: {{ ?s ?p ?o }} }}",
        f"SELECT * WHERE {{ VALUES ?u {{ <{url}> }} SERVICE ?u {{ ?s ?p ?o }} }}",
        # A comment ends at CR as at LF (#921 security review).
        f"SELECT * WHERE {{ SERVICE #x\r<{url}> {{ ?s ?p ?o }} }}",
        f"LOAD #x\r<{url}>",
        "LOAD #x\r<file:///etc/hostname>",
        # Escapes parsers read differently: rdflib takes 8 hex digits after
        # \\u where the spec takes 4; JavaCC (Jena) reads \\uu as \\u.
        f"PREFIX beef: <{url}> SELECT * WHERE {{ SERVICE \\u000abeef:x {{ ?s ?p ?o }} }}",
        f"SELECT * WHERE {{ \\uu0053ERVICE <{url}> {{ ?s ?p ?o }} }}",
        # Oxigraph needs no space after a boolean: trueSERVICE is true, SERVICE
        # (#921 review round 3).
        f"SELECT * WHERE {{ GRAPH ?g {{ ?s ?p trueSERVICE <{url}> {{ ?a ?b ?c }} }} }}",
        f"SELECT * WHERE {{ GRAPH ?g {{ ?s ?p FALSESERVICE <{url}> {{ ?a ?b ?c }} }} }}",
        f"SELECT * WHERE {{ GRAPH ?g {{ ?s ?p falseSERVICE <{url}> {{ ?a ?b ?c }} }} }}",
        (
            f"PREFIX x: <{url}> "
            "SELECT * WHERE { GRAPH ?g { ?s ?p trueSERVICE x: { ?a ?b ?c } } }"
        ),
        (
            f"PREFIX x: <{url}> "
            "SELECT * WHERE { GRAPH ?g { ?s ?p falseService x:y { ?a ?b ?c } } }"
        ),
        # A prefix may start with what Python's \\w does not match: ZWNJ, CJK
        # punctuation, letter-like symbols, Kangxi radicals (security review 2).
        *(
            form
            # U+1680 is a space to Python's \\s and a letter to SPARQL.
            for prefix in ("\u200ca", "\u3001a", "\u2103a", "\u2f00a", "\u1680.a")
            for form in (
                f"PREFIX {prefix}: <{url}> SELECT * WHERE {{ SERVICE {prefix}:x {{ ?s ?p ?o }} }}",
                f"PREFIX {prefix}: <{url}> LOAD {prefix}:x",
            )
        ),
    ]


def _store(tmp_path, *, wired: bool) -> TripleStoreService:
    store = TripleStoreService(OxigraphEmbedded(str(tmp_path / "oxigraph")))
    if wired:
        iam = IAMService(IAMStoreMemory())
        iam.bootstrap()
        with internal_call():
            iam.register_catalog(CATALOG)
            for name, resources in (
                ("broad", ["*"]),
                ("confined", [f"abi:triple_store:graph/{encode_segment(str(GRAPH))}"]),
            ):
                iam.create_service_account(name)
                policy = iam.create_policy(
                    name,
                    document(statement("Allow", [f"{CATALOG.service}:*"], resources)),
                )
                record = iam.store.find_service_account(name)
                assert record is not None
                iam.attach_policy(policy.id, record.id)
        store.set_services(IEngine.Services(iam=iam, bus=_Bus()))  # type: ignore[arg-type]
    graph = Graph()
    graph.add((URIRef("http://s/x"), URIRef("http://p"), Literal("x")))
    # Objects true and false: a pattern ending in them is joined with what
    # follows, so a glued SERVICE is really called.
    graph.add((URIRef("http://s/t"), URIRef("http://p"), Literal(True)))
    graph.add((URIRef("http://s/f"), URIRef("http://p"), Literal(False)))
    with internal_call():
        store.insert(graph, GRAPH)
    return store


@pytest.mark.parametrize("index", range(len(_requests(""))))
def test_a_caller_allowed_every_graph_cannot_reach_out(tmp_path, listener, index):
    store = _store(tmp_path, wired=True)
    request = _requests(f"http://127.0.0.1:{listener.port}/sparql")[index]
    for name in ("broad", "confined"):
        with use_call_context(caller(name)):
            with pytest.raises(_REFUSED):
                store.query(request)
            with pytest.raises(_REFUSED), store.query_stream(request):
                pass
    with internal_call(), pytest.raises(_REFUSED):
        store.query(request)
    assert listener.connections == 0


@pytest.mark.parametrize("index", range(len(_requests(""))))
def test_a_store_wired_into_no_iam_cannot_reach_out_either(tmp_path, listener, index):
    store = _store(tmp_path, wired=False)
    request = _requests(f"http://127.0.0.1:{listener.port}/sparql")[index]
    with pytest.raises(_REFUSED):
        store.query(request)
    assert listener.connections == 0


def test_the_word_service_in_a_literal_is_no_service(tmp_path):
    store = _store(tmp_path, wired=True)
    with use_call_context(caller("broad")):
        rows = list(
            store.query(
                f"SELECT ?s WHERE {{ GRAPH <{GRAPH}> {{ ?s ?p ?o "
                'FILTER(?o != "SERVICE <http://x> LOAD") }}'
            )
        )
    assert len(rows) == 3


@pytest.mark.parametrize(
    "query",
    [
        (
            "PREFIX schema: <http://schema.org/> "
            "SELECT ?s WHERE { GRAPH ?g { ?s a schema:Service } }"
        ),
        "SELECT ?s WHERE { GRAPH ?g { ?s <http://x/service> ?o } }",
        "PREFIX ex: <http://x/> SELECT ?load WHERE { GRAPH ?g { ?load ex:load ?o } }",
    ],
)
def test_a_name_that_says_service_is_not_parsed_for_it(tmp_path, monkeypatch, query):
    """Only SERVICE and LOAD in keyword position are parsed for: a query in a
    store's own syntax that names schema:Service still runs as it is."""
    from naas_abi_core.services.triple_store import sparql_access

    def analyze(*_args, **_kwargs):
        raise AssertionError("parsed")

    store = _store(tmp_path, wired=False)
    monkeypatch.setattr(sparql_access, "analyze", analyze)
    assert list(store.query(query)) == []


@pytest.mark.parametrize("wired", [True, False])
def test_an_update_that_says_load_in_a_literal_still_runs(tmp_path, monkeypatch, wired):
    """A request parsed for SERVICE or LOAD is not refused as "not a query"
    when it is an update sent to query(): it reaches the store."""
    store = _store(tmp_path, wired=wired)
    sent: list[str] = []
    monkeypatch.setattr(store.adapter, "query", lambda request: sent.append(request))
    update = f'INSERT DATA {{ GRAPH <{GRAPH}> {{ <http://a> <http://b> "run LOAD <http://x>" }} }}'
    with use_call_context(caller("broad")) if wired else internal_call():
        store.query(update)
    assert sent == [update]


@pytest.mark.parametrize("wired", [True, False])
def test_a_query_with_plain_escapes_still_runs(tmp_path, wired):
    store = _store(tmp_path, wired=wired)
    query = (
        f"SELECT ?o WHERE {{ GRAPH <{GRAPH}> {{ ?s ?p ?o "
        'FILTER(?o != "caf\\u00e9" && ?o != "C:\\\\users") } }'
    )
    with use_call_context(caller("broad")) if wired else internal_call():
        rows = list(store.query(query))
    assert sorted(str(row[0]) for row in rows) == ["false", "true", "x"]
