"""One contract, two adapters: the in-memory read model and the SQL one (Nexus's tables,
migration 0077, run twice as every start does) answer every port call the same way."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.core.database import (
    run_migration_statements,
    split_statements,
)
from naas_abi.apps.nexus.apps.api.app.models import GraphTermReadModel
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.adapters.secondary.memory import (
    InMemoryGraphCatalog,
    InMemoryGraphStats,
    InMemoryGraphTermIndex,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.adapters.secondary.sql import (
    SqlGraphCatalog,
    SqlGraphStats,
    SqlGraphTermIndex,
    _upsert_many,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    CLASS,
    INDIVIDUAL,
    LABEL_SIZE,
    CatalogQuery,
    GraphRecord,
    GraphStats,
    GraphTerm,
    OntologyRecord,
    ReadModelQueryError,
    TermQuery,
)
from naas_abi_core.services.iam.action_types import permission_iri
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

MIGRATIONS = Path(__file__).parents[5] / "migrations"
MIGRATION = MIGRATIONS / "0077_graph_read_model.sql"
T0 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
G = "https://ontology.example.org/graph/"
KEYS = ["graph", "iri", "kind"]


def graph(slug: str, label: str, **fields) -> GraphRecord:
    return GraphRecord(iri=G + slug, label=label, **fields)


@pytest_asyncio.fixture(params=["memory", "sql"])
async def stores(request, tmp_path):
    if request.param == "memory":
        yield InMemoryGraphCatalog(), InMemoryGraphStats(), InMemoryGraphTermIndex()
        return
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}")
    for _ in range(2):
        await run_migration_statements(split_statements(MIGRATION.read_text()), "sqlite", engine)
    yield (
        SqlGraphCatalog(lambda: engine),
        SqlGraphStats(lambda: engine),
        SqlGraphTermIndex(lambda: engine),
    )
    await engine.dispose()


async def test_graph_rows_upsert_delete_and_read_back_as_written(stores) -> None:
    catalog, _, _ = stores
    sales = graph(
        "sales",
        "Sales",
        role="data",
        description="Pipeline",
        owner_workspace_id="ws-1",
        creator="alice",
        created_at=T0,
        updated_at=T0 + timedelta(hours=1),
    )
    await catalog.upsert_graph(sales)
    assert await catalog.get_graph(sales.iri) == sales
    renamed = GraphRecord(**{**sales.__dict__, "label": "Revenue"})
    await catalog.upsert_graph(renamed)
    assert await catalog.get_graph(sales.iri) == renamed
    await catalog.delete_graph(sales.iri)
    await catalog.delete_graph(sales.iri)  # no row is no error
    assert await catalog.get_graph(sales.iri) is None


async def test_graphs_list_sorted_filtered_searched_and_paged(stores) -> None:
    catalog, _, _ = stores
    await catalog.replace_graphs(
        [
            graph("b", "beta", updated_at=T0 + timedelta(days=2)),
            graph("a", "Alpha", updated_at=T0),
            graph("c", "Gamma", updated_at=T0 + timedelta(days=1)),
        ]
    )
    page = await catalog.list_graphs(CatalogQuery())
    assert [g.label for g in page.items] == ["Alpha", "beta", "Gamma"] and page.total == 3
    newest = await catalog.list_graphs(CatalogQuery(sort="updated_at", descending=True))
    assert [g.label for g in newest.items] == ["beta", "Gamma", "Alpha"]
    second = await catalog.list_graphs(CatalogQuery(offset=1, limit=1))
    assert [g.label for g in second.items] == ["beta"] and second.total == 3
    readable = await catalog.list_graphs(CatalogQuery(subjects=frozenset({G + "a", G + "c"})))
    assert [g.label for g in readable.items] == ["Alpha", "Gamma"]
    assert (await catalog.list_graphs(CatalogQuery(subjects=frozenset()))).total == 0
    found = await catalog.list_graphs(CatalogQuery(search="GAM"))
    assert [g.label for g in found.items] == ["Gamma"]
    with pytest.raises(ReadModelQueryError):
        await catalog.list_graphs(CatalogQuery(sort="password"))
    await catalog.replace_graphs([graph("z", "Zeta")])
    assert [g.label for g in (await catalog.list_graphs(CatalogQuery())).items] == ["Zeta"]


async def test_ontology_rows_keep_their_lists_and_sort_by_module_then_name(stores) -> None:
    catalog, _, _ = stores
    created = OntologyRecord(
        path="https://ontology.example.org/Sales",
        name="Sales",
        module_name="Workspace",
        source="workspace",
        iri="https://ontology.example.org/Sales",
        label="Sales",
        workspace_id="ws-1",
        creator="alice",
        contributors=("alice",),
        imports=("https://ontology.example.org/Core",),
        date="2026-12-02",
        created_at=T0,
    )
    module = OntologyRecord(
        path="/srv/acme/ontologies/CoreOntology.ttl",
        name="Core",
        module_name="acme",
        module_key="acme",
        file_path="/srv/acme/ontologies/CoreOntology.ttl",
    )
    await catalog.replace_ontologies([created, module])
    assert await catalog.get_ontology(created.path) == created
    page = await catalog.list_ontologies(CatalogQuery())
    assert [o.name for o in page.items] == ["Core", "Sales"]
    await catalog.upsert_ontology(OntologyRecord(**{**created.__dict__, "label": "Revenue"}))
    assert (await catalog.get_ontology(created.path)).label == "Revenue"  # type: ignore[union-attr]
    await catalog.delete_ontology(module.path)
    assert [o.path for o in (await catalog.list_ontologies(CatalogQuery())).items] == [created.path]


async def test_stats_are_written_whole_with_when_they_were_computed(stores) -> None:
    _, stats, _ = stores
    first = GraphStats(
        subject=G + "a",
        kind="graph",
        computed_at=T0,
        triples=10,
        instances=3,
        classes=2,
        predicates=4,
        labeled=1,
        data={"classes": {"urn:c": 3}, "unavailable": []},
    )
    await stats.write(first)
    await stats.write(GraphStats(subject="/x.ttl", kind="ontology", computed_at=T0, classes=5))
    assert (await stats.read([G + "a", G + "missing"])) == {G + "a": first}
    assert await stats.computed_at(G + "a") == T0
    assert await stats.computed_at(G + "missing") is None
    assert await stats.subjects("graph") == {G + "a"}
    assert await stats.subjects("ontology") == {"/x.ttl"}
    later = GraphStats(subject=G + "a", kind="graph", computed_at=T0 + timedelta(minutes=5))
    await stats.write(later)
    assert (await stats.read([G + "a"]))[G + "a"] == later
    await stats.delete(G + "a")
    assert await stats.read([G + "a"]) == {}


async def test_terms_search_in_the_given_graphs_only_classes_first(stores) -> None:
    _, _, terms = stores
    person = "https://ontology.example.org/Person"
    await terms.index(
        G + "a",
        [
            GraphTerm(G + "a", person, CLASS, "Person", instances=2),
            GraphTerm(G + "a", G + "a/ada", INDIVIDUAL, "Ada Lovelace", person, "Person"),
            GraphTerm(G + "a", G + "a/alan", INDIVIDUAL, "Alan Turing", person, "Person"),
        ],
    )
    await terms.index(G + "b", [GraphTerm(G + "b", G + "b/ada", INDIVIDUAL, "Ada", "urn:x")])
    both = frozenset({G + "a", G + "b"})
    found = await terms.search(TermQuery("a", both))
    assert [(t.kind, t.label) for t in found][0] == (CLASS, "Person")
    assert [t.label for t in found[1:]] == ["Ada", "Ada Lovelace", "Alan Turing"]
    only_a = await terms.search(TermQuery("ada", frozenset({G + "a"})))
    assert [(t.graph, t.label, t.type_label) for t in only_a] == [
        (G + "a", "Ada Lovelace", "Person")
    ]
    assert await terms.search(TermQuery("ada", frozenset())) == []
    individuals = await terms.search(TermQuery("a", both, kinds=frozenset({INDIVIDUAL}), limit=2))
    assert [t.label for t in individuals] == ["Ada", "Ada Lovelace"]
    typed = await terms.search(TermQuery("a", both, types=frozenset({person})))
    assert {t.iri for t in typed} == {person, G + "a/ada", G + "a/alan"}
    # A wildcard is a character, not a pattern.
    assert await terms.search(TermQuery("%", both)) == []
    assert await terms.graphs() == {G + "a", G + "b"}
    await terms.index(G + "a", [GraphTerm(G + "a", person, CLASS, "Human")])
    assert [t.label for t in await terms.search(TermQuery("", frozenset({G + "a"})))] == ["Human"]
    await terms.remove(G + "b")
    assert await terms.graphs() == {G + "a"}


async def test_the_names_that_are_dates_come_after_the_others(stores) -> None:
    _, _, terms = stores
    names = ["2026-12-23T21:21:29", "zoe", "3M", "Ada", "2025-01-01", "left-at-9 o'clock"]
    await terms.index(
        G + "a", [GraphTerm(G + "a", f"{G}a/{i}", INDIVIDUAL, n) for i, n in enumerate(names)]
    )
    found = await terms.search(TermQuery("", frozenset({G + "a"})))
    assert [t.label for t in found] == [
        "3M",
        "Ada",
        "left-at-9 o'clock",
        "zoe",
        "2025-01-01",
        "2026-12-23T21:21:29",
    ]


async def test_iams_permissions_come_after_the_names_and_before_the_dates(stores) -> None:
    """Hundreds of them in the graph of who may do what: the people come first (#2236)."""
    _, _, terms = stores
    graph, permission = G + "a", permission_iri("cache", "Get")
    await terms.index(
        graph,
        [
            GraphTerm(graph, permission, INDIVIDUAL, "cache:Get"),
            GraphTerm(graph, f"{G}a/when", INDIVIDUAL, "2026-12-23T21:21:29"),
            GraphTerm(graph, f"{G}a/zoe", INDIVIDUAL, "Zoe"),
        ],
    )
    found = await terms.search(TermQuery("", frozenset({graph})))
    assert [t.label for t in found] == ["Zoe", "cache:Get", "2026-12-23T21:21:29"]


async def test_a_term_too_long_for_its_columns_is_cut_or_left_out(stores) -> None:
    """A graph's data is anyone's: a label of kilobytes (a literal used as a label) is cut
    to its column; an IRI longer than its column cannot be keyed, so the term is left out."""
    _, _, terms = stores
    long_label = "x" * 5000
    long_iri = G + "a/" + "y" * 3000
    await terms.index(
        G + "a",
        [
            GraphTerm(G + "a", G + "a/long", INDIVIDUAL, long_label, "urn:" + "t" * 3000, "T"),
            GraphTerm(G + "a", long_iri, INDIVIDUAL, "Too long to key"),
            GraphTerm(G + "a", G + "a/ok", INDIVIDUAL, "Ok"),
        ],
    )
    found = {t.iri: t for t in await terms.search(TermQuery("", frozenset({G + "a"})))}
    assert set(found) == {G + "a/long", G + "a/ok"}
    kept = found[G + "a/long"]
    assert len(kept.label) == LABEL_SIZE and kept.label.endswith("…")
    assert kept.type == ""


async def test_overlapping_counts_of_a_graph_upsert_its_terms(tmp_path) -> None:
    """Two counts of one graph may overlap (a rebuild and a write): each deletes, then the
    other's rows are there when it inserts. Its rows replace them, without a key error."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}")
    await run_migration_statements(split_statements(MIGRATION.read_text()), "sqlite", engine)
    row = {
        "graph": G + "a",
        "iri": G + "a/ada",
        "kind": INDIVIDUAL,
        "label": "Ada",
        "type": "",
        "type_label": "",
        "instances": 0,
        "search": "ada",
    }
    async with engine.begin() as conn:
        await conn.execute(_upsert_many(conn, GraphTermReadModel.__table__, [row], KEYS))
        await conn.execute(
            _upsert_many(conn, GraphTermReadModel.__table__, [{**row, "label": "Ada L."}], KEYS)
        )
    found = await SqlGraphTermIndex(lambda: engine).search(TermQuery("", frozenset({G + "a"})))
    assert [t.label for t in found] == ["Ada L."]
    await engine.dispose()


async def test_the_migration_drops_the_legacy_table_and_reruns_without_loss(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}")
    async with engine.begin() as conn:
        await conn.execute(
            text("CREATE TABLE ontologies (id VARCHAR(255) PRIMARY KEY, schema VARCHAR(255))")
        )
    statements = split_statements(MIGRATION.read_text())
    await run_migration_statements(statements, "sqlite", engine)
    catalog = SqlGraphCatalog(lambda: engine)
    await catalog.upsert_graph(graph("a", "Alpha"))
    await run_migration_statements(statements, "sqlite", engine)
    async with engine.connect() as conn:
        tables = await conn.run_sync(lambda sync: set(inspect(sync).get_table_names()))
    assert "ontologies" not in tables
    assert {"knowledge_graphs", "ontology_catalog", "graph_stats", "graph_terms"} <= tables
    assert (await catalog.get_graph(G + "a")) is not None
    await engine.dispose()
