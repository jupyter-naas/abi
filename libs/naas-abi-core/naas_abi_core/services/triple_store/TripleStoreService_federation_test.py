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
from naas_abi_core.services.iam.tests.data_service_contract import caller
from naas_abi_core.services.iam.tests.iam_harness import document, statement
from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__OxigraphEmbedded import (
    TripleStoreService__SecondaryAdaptor__OxigraphEmbedded as OxigraphEmbedded,
)
from naas_abi_core.services.triple_store.iam_catalog import CATALOG
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from rdflib import Graph, Literal, URIRef

GRAPH = URIRef("http://g/shared")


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
    ]


def _store(tmp_path, *, wired: bool) -> TripleStoreService:
    store = TripleStoreService(OxigraphEmbedded(str(tmp_path / "oxigraph")))
    if wired:
        iam = IAMService(IAMStoreMemory())
        iam.bootstrap()
        with internal_call():
            iam.register_catalog(CATALOG)
            iam.create_service_account("broad")
            policy = iam.create_policy(
                "broad",
                document(statement("Allow", [f"{CATALOG.service}:*"], ["*"])),
            )
            record = iam.store.find_service_account("broad")
            assert record is not None
            iam.attach_policy(policy.id, record.id)
        store.set_services(IEngine.Services(iam=iam, bus=_Bus()))  # type: ignore[arg-type]
    graph = Graph()
    graph.add((URIRef("http://s/x"), URIRef("http://p"), Literal("x")))
    with internal_call():
        store.insert(graph, GRAPH)
    return store


@pytest.mark.parametrize("index", range(len(_requests(""))))
def test_a_caller_allowed_every_graph_cannot_reach_out(tmp_path, listener, index):
    store = _store(tmp_path, wired=True)
    request = _requests(f"http://127.0.0.1:{listener.port}/sparql")[index]
    with use_call_context(caller("broad")):
        with pytest.raises(PermissionDeniedError):
            store.query(request)
        with pytest.raises(PermissionDeniedError), store.query_stream(request):
            pass
    with internal_call(), pytest.raises(PermissionDeniedError):
        store.query(request)
    assert listener.connections == 0


@pytest.mark.parametrize("index", range(len(_requests(""))))
def test_a_store_wired_into_no_iam_cannot_reach_out_either(tmp_path, listener, index):
    store = _store(tmp_path, wired=False)
    request = _requests(f"http://127.0.0.1:{listener.port}/sparql")[index]
    with pytest.raises(PermissionDeniedError):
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
    assert len(rows) == 1
