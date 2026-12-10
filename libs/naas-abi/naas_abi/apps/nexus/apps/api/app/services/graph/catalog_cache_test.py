"""The Graph catalog read, cached in the API process (#1849).

``GraphService._list_graphs_sync`` read Nexus's catalog (the ``KnowledgeGraph``
rows of ``graph/nexus``) from the triple store on every Graph and Ontology route.
The rows are now kept per catalog store in this process: a warm read sends no
query; every write to a graph, a workspace refresh, a full wipe, the same three
heard from another API process, and the TTL drop them. The caller's own view
(the graphs it reads and writes, those its offer gives that the catalog does not
list) is still applied on every call.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from naas_abi import ABIModule
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.local_broadcast import (  # noqa: E501
    LocalBroadcast,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.invalidation import (
    CacheInvalidation,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.runtime import use_coordination
from naas_abi.apps.nexus.apps.api.app.services.graph.access import GraphAccessScope
from naas_abi.apps.nexus.apps.api.app.services.graph.access_test import MemoryStore
from naas_abi.apps.nexus.graph_policy_config import NEXUS_GRAPH
from naas_abi.ontologies.modules.NexusPlatformOntology import KnowledgeGraph
from rdflib import RDF, RDFS, Graph, Literal, URIRef

_CONFIG = SimpleNamespace(
    configuration=SimpleNamespace(
        nexus_config=SimpleNamespace(ontology_base_uri="http://ontology.naas.ai/nexus/")
    )
)
with patch.object(ABIModule, "get_instance", return_value=_CONFIG):
    from naas_abi.apps.nexus.apps.api.app.services.graph import service as graph_service
    from naas_abi.apps.nexus.apps.api.app.services.graph.service import GraphService

ALPHA, BETA, REF = "urn:graph:alpha", "urn:graph:beta", "urn:graph:reference"
OFFERED = "urn:graph:offered-not-in-catalog"
ROLE = URIRef("http://ontology.naas.ai/nexus/hasKnowledgeGraphRole")


class CountingStore(MemoryStore):
    """``MemoryStore`` that counts the catalog reads, and can hold one until told."""

    def __init__(self) -> None:
        super().__init__()
        self.catalog_reads = 0
        self.entered = threading.Event()
        self.release: threading.Event | None = None
        self.fail_next = False

    def query(self, query):
        if "?uri ?label ?role_label" in query:
            with self.lock:
                self.catalog_reads += 1
                fail, self.fail_next = self.fail_next, False
            self.entered.set()
            if self.release is not None:
                assert self.release.wait(5)
            if fail:
                raise RuntimeError("store unavailable")
        return super().query(query)


def _register(store: MemoryStore, uri: str, label: str, role: str) -> None:
    role_uri = URIRef(f"urn:role:{role}")
    g = Graph()
    g.add((URIRef(uri), RDF.type, URIRef(KnowledgeGraph._class_uri)))
    g.add((URIRef(uri), RDFS.label, Literal(label)))
    g.add((URIRef(uri), ROLE, role_uri))
    g.add((role_uri, RDFS.label, Literal(role)))
    store.insert(g, URIRef(NEXUS_GRAPH))


def _scope(readable, writable=(), ws="alpha") -> GraphAccessScope:
    return GraphAccessScope(ws, frozenset(readable), frozenset(writable), True)


def _listed(packs) -> dict[str, tuple[str, str, bool]]:
    return {g.uri: (g.label, pack.role_label, g.can_write) for pack in packs for g in pack.graphs}


@pytest.fixture(autouse=True)
def _no_prune(monkeypatch) -> None:
    monkeypatch.setattr(graph_service, "_schedule_cache_prune", lambda: None)


@pytest.fixture
def store() -> CountingStore:
    found = CountingStore()
    _register(found, ALPHA, "Alpha", "domain")
    _register(found, BETA, "Beta", "domain")
    _register(found, REF, "Reference", "core")
    return found


def _service(store, readable=(ALPHA, REF), writable=(ALPHA,), ws="alpha") -> GraphService:
    return GraphService(lambda: store, access_scope=_scope(readable, writable, ws))


@pytest.fixture
def other() -> Iterator[CacheInvalidation]:
    """Another API process, on the same broadcast."""
    bus = LocalBroadcast()
    with use_coordination(broadcast=bus):
        yield CacheInvalidation(bus)


# -- reads ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_warm_catalog_sends_no_query(store) -> None:
    service = _service(store)
    first = await service.list_graphs("alpha")
    second = await service.list_graphs("alpha")
    assert _listed(first) == _listed(second)
    assert store.catalog_reads == 1


@pytest.mark.asyncio
async def test_each_caller_sees_its_own_view_of_one_warm_catalog(store) -> None:
    alpha = _service(store, readable=(ALPHA, REF), writable=(ALPHA,), ws="alpha")
    beta = _service(store, readable=(BETA, REF, OFFERED), writable=(BETA, REF), ws="beta")

    seen_by_alpha = _listed(await alpha.list_graphs("alpha"))
    seen_by_beta = _listed(await beta.list_graphs("beta"))
    again_by_alpha = _listed(await alpha.list_graphs("alpha"))

    assert store.catalog_reads == 1
    assert (
        seen_by_alpha
        == again_by_alpha
        == {
            ALPHA: ("Alpha", "domain", True),
            REF: ("Reference", "core", False),
        }
    )
    assert seen_by_beta == {
        BETA: ("Beta", "domain", True),
        REF: ("Reference", "core", True),
        OFFERED: (OFFERED, "unknown", False),
    }


@pytest.mark.asyncio
async def test_callers_cannot_change_what_the_next_one_reads(store) -> None:
    service = _service(store)
    packs = await service.list_graphs("alpha")
    for pack in packs:
        pack.graphs.clear()
    packs.clear()
    raw = await asyncio.to_thread(service._list_graphs_sync)
    raw[0].graphs.clear()
    assert _listed(await service.list_graphs("alpha")) == {
        ALPHA: ("Alpha", "domain", True),
        REF: ("Reference", "core", False),
    }
    assert store.catalog_reads == 1


@pytest.mark.asyncio
async def test_another_catalog_store_is_read_on_its_own(store) -> None:
    other_store = CountingStore()
    _register(other_store, ALPHA, "Alpha elsewhere", "core")
    assert _listed(await _service(store).list_graphs("alpha"))[ALPHA][0] == "Alpha"
    assert _listed(await _service(other_store).list_graphs("alpha"))[ALPHA][0] == (
        "Alpha elsewhere"
    )
    assert (store.catalog_reads, other_store.catalog_reads) == (1, 1)


def test_concurrent_cold_reads_send_one_query(store) -> None:
    service = _service(store)
    store.release = threading.Event()
    results: list = []
    threads = [
        threading.Thread(target=lambda: results.append(service._list_graphs_sync()))
        for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    assert store.entered.wait(5)
    store.release.set()
    for thread in threads:
        thread.join(5)
    assert len(results) == 8
    assert store.catalog_reads == 1


def test_a_read_that_overlaps_a_write_is_not_kept(store) -> None:
    service = _service(store)
    store.release = threading.Event()
    reader = threading.Thread(target=service._list_graphs_sync)
    reader.start()
    assert store.entered.wait(5)
    graph_service._invalidate_graph_cache(ALPHA)  # a write lands while it reads
    store.release.set()
    reader.join(5)
    store.release = None
    service._list_graphs_sync()
    assert store.catalog_reads == 2


def test_a_failed_read_is_not_kept(store) -> None:
    service = _service(store)
    store.fail_next = True
    with pytest.raises(RuntimeError):
        service._list_graphs_sync()
    service._list_graphs_sync()
    service._list_graphs_sync()
    assert store.catalog_reads == 2


def test_the_catalog_is_read_again_after_its_ttl(store, monkeypatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(graph_service._CATALOG, "_clock", lambda: now[0])
    service = _service(store)
    service._list_graphs_sync()
    now[0] += graph_service.CATALOG_TTL_SECONDS - 1
    service._list_graphs_sync()
    assert store.catalog_reads == 1
    now[0] += 2
    service._list_graphs_sync()
    assert store.catalog_reads == 2


# -- writes in this process -----------------------------------------------------------


@pytest.mark.asyncio
async def test_creating_a_graph_lists_it_at_once(store) -> None:
    service = _service(store)
    await service.list_graphs("alpha")
    created = await service.create_graph("alpha", "Fresh", None, "user", "domain")
    reader = _service(store, readable=(ALPHA, created.uri), writable=(created.uri,))
    assert _listed(await reader.list_graphs("alpha"))[created.uri] == ("Fresh", "domain", True)
    assert store.catalog_reads == 2


@pytest.mark.asyncio
async def test_renaming_or_moving_a_graph_to_another_role_lists_it_at_once(
    store, monkeypatch
) -> None:
    # Its owner edits it (#904, B7: whoever may drop it): decided in
    # graph_offer_test, here IAM says yes.
    monkeypatch.setattr(
        graph_service.graph_iam, "allowed", lambda action, graphs, user=None: list(graphs)
    )
    service = _service(store)
    await service.list_graphs("alpha")
    await service.update_graph("alpha", ALPHA, "Alpha renamed", None, "application")
    assert _listed(await service.list_graphs("alpha"))[ALPHA] == (
        "Alpha renamed",
        "application",
        True,
    )
    assert store.catalog_reads == 2


@pytest.mark.asyncio
async def test_deleting_a_graph_unlists_it_at_once(store) -> None:
    service = _service(store, readable=(ALPHA, REF), writable=(ALPHA,))
    await service.list_graphs("alpha")
    store.create_graph(ALPHA)
    await service.delete_graph("alpha", ALPHA)
    # Still in the caller's view (as IAM may keep it a moment): listed as unknown,
    # no longer with the catalog's label and role.
    assert _listed(await service.list_graphs("alpha"))[ALPHA] == (ALPHA, "unknown", True)
    assert store.catalog_reads == 2


@pytest.mark.asyncio
async def test_a_write_to_a_graph_drops_the_catalog(store) -> None:
    service = _service(store)
    await service.list_graphs("alpha")
    await service.clear_graph("alpha", ALPHA)
    await service.list_graphs("alpha")
    assert store.catalog_reads == 2


@pytest.mark.asyncio
async def test_a_workspace_refresh_and_a_full_wipe_drop_the_catalog(store) -> None:
    service = _service(store)
    await service.list_graphs("alpha")
    await service.clear_cache("alpha")
    await service.list_graphs("alpha")
    graph_service.clear_graph_service_caches()
    await service.list_graphs("alpha")
    assert store.catalog_reads == 3


@pytest.mark.asyncio
async def test_creating_a_graph_tells_the_other_processes(store, other) -> None:
    told: list[str | None] = []
    other.on(graph_service.CHANNEL_GRAPH, told.append)
    created = await _service(store).create_graph("alpha", "Fresh", None, "user")
    assert told == [created.uri]


# -- writes in another process --------------------------------------------------------


@pytest.mark.parametrize(
    ("channel", "key"),
    [
        (graph_service.CHANNEL_GRAPH, ALPHA),
        (graph_service.CHANNEL_SCOPE, "alpha"),
        (graph_service.CHANNEL_WIPE, None),
    ],
)
def test_what_another_process_changed_drops_the_catalog(store, other, channel, key) -> None:
    service = _service(store)
    service._list_graphs_sync()
    other.invalidate(channel, key)
    service._list_graphs_sync()
    assert store.catalog_reads == 2
