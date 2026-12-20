"""The ontologies in the graph read model (#1737): the Ontology page's list read from the
read model gives what the live listing gives, narrowed the same way; the registry's
writes are projected (and a failing projection never fails them); each file's counts
are the web's dictionary counts."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.factory import (
    build_graph_read_model,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import ONTOLOGY
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_registry_memory import (  # noqa: E501
    InMemoryOntologyRegistry,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_registry_projecting import (  # noqa: E501
    ProjectingOntologyRegistry,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.read_model_source import (  # noqa: E501
    OntologyListingSource,
    module_key,
    ontology_counts,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    CreatedOntologyData,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.service import OntologyService
from rdflib import Graph

MODULE = """@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
<http://example.org/Reports> a owl:Ontology ; rdfs:label "Reports" .
<http://example.org/Reports/Report> a owl:Class ; rdfs:label "Report" ;
    skos:definition "A document that reports." .
<http://example.org/Reports/Draft> a owl:Class .
"""
SALES = "http://example.org/ontology/Sales"
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


class Broken:
    def ontology_written(self, path: str) -> None:
        raise ConnectionError("read model down")

    def ontology_removed(self, path: str) -> None:
        raise ConnectionError("read model down")


@pytest.fixture
def module_file(tmp_path):
    path = tmp_path / "acme" / "ontologies" / "modules" / "ReportsOntology.ttl"
    path.parent.mkdir(parents=True)
    path.write_text(MODULE, encoding="utf-8")
    return str(path)


@pytest.fixture
def registry():
    registry = InMemoryOntologyRegistry()
    registry.add(
        CreatedOntologyData(
            iri=SALES,
            name="Sales",
            label="Sales",
            workspace_id="ws-1",
            creator="member",
            created=NOW,
            description="Deals and pipelines",
        )
    )
    return registry


def _service(module_file: str, registry, read_model=None) -> OntologyService:
    abi = SimpleNamespace(ontologies=[module_file], engine=SimpleNamespace(modules={}))

    def no_store():
        raise ConnectionError("no triple store here")

    return OntologyService(
        triple_store_getter=no_store,
        abi_module_getter=lambda: abi,
        registry=registry,
        read_model=read_model,
    )


def _rows(items) -> list[tuple]:
    return [
        (i.path, i.name, i.module_name, i.source, i.iri, i.workspace_id, i.description)
        for i in items
    ]


@pytest.mark.asyncio
async def test_the_list_from_the_read_model_is_the_live_list_narrowed_the_same_way(
    module_file, registry
):
    live = _service(module_file, registry)
    read_model = build_graph_read_model("memory")
    read_model.bind_sources(ontology_source=OntologyListingSource(live, registry))
    await read_model.rebuild()
    projected = _service(module_file, registry, read_model)

    for refs in (None, [SALES], [module_file], [module_file, SALES], ["acme:Other.ttl"]):
        expected = _rows(await live.list_ontology_files_live(refs))
        assert _rows(await projected._list_ontology_files(refs)) == expected, refs
    assert {i.source for i in await projected._list_ontology_files(None)} == {
        "module",
        "workspace",
    }


@pytest.mark.asyncio
async def test_without_a_built_read_model_the_list_is_live(module_file, registry):
    read_model = build_graph_read_model("memory")  # never built: empty
    service = _service(module_file, registry, read_model)
    listed = await service._list_ontology_files(None)
    assert {i.path for i in listed} == {module_file, SALES}


@pytest.mark.asyncio
async def test_the_registry_writes_are_projected_and_counted(module_file, registry):
    read_model = build_graph_read_model("memory")
    read_model.debouncer.delay = 0.01
    read_model.bind_loop(asyncio.get_running_loop())
    live = _service(module_file, registry)
    read_model.bind_sources(ontology_source=OntologyListingSource(live, registry))
    projecting = ProjectingOntologyRegistry(registry, read_model)

    entry = CreatedOntologyData(
        iri="http://example.org/ontology/Hr",
        name="Hr",
        label="HR",
        workspace_id="ws-2",
        creator="admin2",
        created=NOW,
    )
    await asyncio.to_thread(projecting.add, entry)  # the service's blocking call
    row = await read_model.catalog.get_ontology(entry.iri)
    assert row is not None
    assert (row.name, row.source, row.workspace_id, row.creator) == (
        "HR",
        "workspace",
        "ws-2",
        "admin2",
    )

    later = datetime(2026, 12, 2, 13, 0, tzinfo=UTC)
    await asyncio.to_thread(projecting.touch, entry.iri, later)
    assert (await read_model.catalog.get_ontology(entry.iri)).updated_at == later  # type: ignore[union-attr]

    await asyncio.to_thread(projecting.remove, entry.iri)
    assert await read_model.catalog.get_ontology(entry.iri) is None
    assert registry.get(entry.iri) is None


def test_a_failing_projection_never_fails_the_registry_write(registry):
    projecting = ProjectingOntologyRegistry(registry, Broken())  # type: ignore[arg-type]
    projecting.touch(SALES, NOW)
    projecting.remove(SALES)
    assert registry.get(SALES) is None


@pytest.mark.asyncio
async def test_each_file_is_counted_as_the_page_counts_it(module_file, registry):
    graph = Graph().parse(module_file, format="turtle")
    counts = ontology_counts(module_file, graph)
    # The owl:Ontology and two classes; labels 2/3, definitions 1/3, examples 0/3.
    assert counts["types"] == 3
    assert (counts["label"], counts["definition"], counts["example"]) == (2, 1, 0)
    assert counts["coverage"] == pytest.approx((2 / 3 + 1 / 3 + 0) / 3)

    read_model = build_graph_read_model("memory")
    live = _service(module_file, registry)
    read_model.bind_sources(ontology_source=OntologyListingSource(live, registry))
    service = _service(module_file, registry, read_model)
    await read_model.rebuild()
    stats = await service.ontology_stats([module_file])
    assert stats[module_file].data["types"] == 3
    assert await read_model.stats_store.subjects(ONTOLOGY) >= {module_file}


def test_the_module_key_is_the_folder_above_ontologies_or_the_remote_module():
    assert module_key("/libs/acme/ontologies/modules/Reports.ttl") == "acme"
    assert module_key("module/acme.market/ontologies/Prices.ttl") == "acme.market"
