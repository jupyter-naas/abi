"""Tests for the curation layer: edited display labels (#1402) and merges (#1403).

The people come from the LinkedIn import pipeline and the graph exporter, as
they do in a workspace, so a test reads what a directory would show.
"""

from __future__ import annotations

import copy
import threading
import time
from typing import Any

import pytest
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.config_loader import (
    load_config,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    curation as cur,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    export_people_from_graph as export,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    profile_payload,
    search_payload,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.backfill_profile_names import (
    missing_profile_names,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.memory_people_store import (
    MemoryPeopleStore,
)
from naas_abi_marketplace.domains.intelligence.modules.people.pipelines.ActOfConnectionsOnLinkedInExportPipeline import (
    LINKEDIN,
    ActOfConnectionsOnLinkedInExportPipeline,
    ActOfConnectionsOnLinkedInExportPipelineConfiguration,
    ActOfConnectionsOnLinkedInExportPipelineParameters,
    linkedin_person_uri,
)
from naas_abi_marketplace.domains.intelligence.modules.people.utils.linkedin_connections_csv import (
    read_connections_csv,
)
from rdflib import Dataset, Graph, Literal, URIRef
from rdflib.namespace import OWL, PROV, RDF, XSD

CONFIG = load_config()
GRAPH = "http://ontology.naas.ai/graph/ws-a/people_x/curation"
OWNER = "http://ontology.naas.ai/abi/Person/alice"

JANE = "https://www.linkedin.com/in/jane-doe"
JANE_AXA = "https://www.linkedin.com/in/jane-doe-axa"
JOHN = "https://www.linkedin.com/in/john-smith"

CSV = b"""First Name,Last Name,URL,Email Address,Company,Position,Connected On
Jane,Doe,https://www.linkedin.com/in/jane-doe,,AXA,Chief Risk Officer,23 Oct 2025
Jane,D.,https://www.linkedin.com/in/jane-doe-axa,,AXA,Chief Risk Officer,01 Jan 2024
John,Smith,https://www.linkedin.com/in/john-smith,,EDF,Engineer,01 Jan 2024
"""


def _import(csv: bytes = CSV, **kw: Any) -> Graph:
    pipeline = ActOfConnectionsOnLinkedInExportPipeline(
        ActOfConnectionsOnLinkedInExportPipelineConfiguration()
    )
    graph, _ = pipeline.build(
        ActOfConnectionsOnLinkedInExportPipelineParameters(
            owner_uri=OWNER,
            owner_name="Alice Owner",
            owner_slug="alice",
            rows=read_connections_csv(csv),
            source_path="uploads/linkedin/x/Connections.csv",
            **kw,
        )
    )
    return graph


def _tables(graph: Graph) -> dict[str, list[dict[str, Any]]]:
    return export.build_rows(graph, CONFIG)


def _store(tables: dict[str, list[dict[str, Any]]]) -> MemoryPeopleStore:
    return MemoryPeopleStore(tables, CONFIG)


def _people(tables: dict[str, list[dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    return {row["slug"]: row for row in tables["people"]}


def _ref(tables: dict[str, list[dict[str, Any]]], slug: str) -> cur.PersonRef:
    return cur.PersonRef(iri=_people(tables)[slug]["iri"], slug=slug)


@pytest.fixture
def repo() -> Any:
    repository = cur.MemoryCurationRepository()
    cur.set_repository(repository)
    yield repository
    cur.set_repository(None)


def _label(tables: dict, slug: str, label: str | None) -> cur.Curation:
    current = cur.repository().read(GRAPH)
    return cur.record(
        GRAPH, cur.label_change(current, GRAPH, _ref(tables, slug), label, user_id="u1")
    )


def _merge(tables: dict, keep: str, merge: str, **choices: Any) -> cur.Curation:
    current = cur.repository().read(GRAPH)
    return cur.record(
        GRAPH,
        cur.merge_change(
            current,
            GRAPH,
            keep=_ref(tables, keep),
            merge=_ref(tables, merge),
            label=choices.get("label"),
            profile_name=choices.get("profile_name"),
            user_id="u1",
        ),
    )


def _search(store: Any, query: str) -> list[str]:
    return [
        row["slug"]
        for row in search_payload.search(store, CONFIG, query=query)["results"]
    ]


# --- The import gives the source name; the exporter carries it -------------


def test_the_exporter_carries_the_source_name_and_the_iri():
    people = _people(_tables(_import()))
    jane = people["li_jane_doe_axa"]
    assert jane["full_name"] == "Jane D."
    assert jane["profile_name"] == "Jane D."
    assert jane["iri"] == linkedin_person_uri(JANE_AXA)


# --- #1402: the display label ----------------------------------------------


def test_an_edited_label_is_shown_and_leaves_the_source_alone(repo):
    tables = _tables(_import())
    curation = _label(tables, "li_john_smith", "Johnny Smith-Lee")
    store = cur.curated_store(_store(tables), CONFIG, curation)

    profile = profile_payload.profile(store, CONFIG, slug="li_john_smith")
    assert profile["full_name"] == "Johnny Smith-Lee"
    assert profile["label_edited"] is True
    # Identity, source name and LinkedIn URL are what the import said.
    row = _people(store.tables)["li_john_smith"]
    assert row["profile_name"] == "John Smith"
    assert row["iri"] == linkedin_person_uri(JOHN)
    assert row["slug"] == "li_john_smith"
    # The input tables are untouched.
    assert _people(tables)["li_john_smith"]["full_name"] == "John Smith"


def test_both_the_label_and_the_source_name_are_searchable(repo):
    tables = _tables(_import())
    store = cur.curated_store(
        _store(tables), CONFIG, _label(tables, "li_john_smith", "Johnny Lee")
    )
    assert _search(store, "johnny") == ["li_john_smith"]
    assert _search(store, "lee") == ["li_john_smith"]
    assert _search(store, "john smith") == ["li_john_smith"]
    suggestions = search_payload.suggest(store, CONFIG, query="smith")
    assert [row["full_name"] for row in suggestions] == ["Johnny Lee"]


def test_a_reimport_keeps_the_edited_label(repo):
    curation = _label(_tables(_import()), "li_john_smith", "Johnny Lee")
    newer = CSV.replace(b"EDF,Engineer", b"EDF,Lead Engineer")
    store = cur.curated_store(_store(_tables(_import(newer))), CONFIG, curation)
    profile = profile_payload.profile(store, CONFIG, slug="li_john_smith")
    assert profile["full_name"] == "Johnny Lee"
    assert profile["headline"] == "Lead Engineer"


def test_an_empty_label_goes_back_to_the_source_name(repo):
    tables = _tables(_import())
    _label(tables, "li_john_smith", "Johnny Lee")
    curation = _label(tables, "li_john_smith", None)
    assert curation.labels == {}
    store = cur.curated_store(_store(tables), CONFIG, curation)
    assert (
        profile_payload.profile(store, CONFIG, slug="li_john_smith")["full_name"]
        == "John Smith"
    )


def test_each_edit_is_recorded_with_who_and_when(repo):
    tables = _tables(_import())
    _label(tables, "li_john_smith", "Johnny Lee")
    graph = repo.graphs[GRAPH]
    activities = list(graph.subjects(RDF.type, PROV.Activity))
    assert len(activities) == 1
    assert (
        str(graph.value(activities[0], URIRef("http://purl.org/dc/terms/creator")))
        == "u1"
    )
    assert graph.value(activities[0], PROV.endedAtTime) is not None
    assert (activities[0], PROV.used, URIRef(linkedin_person_uri(JOHN))) in graph


# --- #1403: merging duplicates --------------------------------------------


def test_a_merge_leaves_one_person_with_both_records(repo):
    tables = _tables(_import())
    curation = _merge(tables, "li_jane_doe", "li_jane_doe_axa")
    store = cur.curated_store(_store(tables), CONFIG, curation)

    assert _search(store, "jane") == ["li_jane_doe"]
    profile = profile_payload.profile(store, CONFIG, slug="li_jane_doe")
    assert profile["merged_from"] == ["li_jane_doe_axa"]
    # The same job, stated by both records, is listed once.
    experience = next(s for s in profile["sections"] if s["id"] == "experience")
    assert [
        role["title"] for group in experience["items"] for role in group["roles"]
    ] == ["Chief Risk Officer"]


def test_a_merge_repoints_connections_without_duplicates_or_self_connections(repo):
    tables = _tables(_import())
    # The duplicate is connected to the person kept: that must not survive.
    tables["connections"].append(
        {"slug": "li_jane_doe", "peer_slug": "li_jane_doe_axa", "connected_on": None}
    )
    curation = _merge(tables, "li_jane_doe", "li_jane_doe_axa")
    curated = cur.apply_curation(tables, curation)
    pairs = [(row["slug"], row["peer_slug"]) for row in curated["connections"]]
    assert len(pairs) == len(set(pairs))
    assert all(slug != peer for slug, peer in pairs)
    assert not any("li_jane_doe_axa" in pair for pair in pairs)
    alice_jane = [
        row
        for row in curated["connections"]
        if (row["slug"], row["peer_slug"]) == ("alice", "li_jane_doe")
    ]
    # Connected twice, once per record: the earliest date is when they met.
    assert [row["connected_on"] for row in alice_jane] == ["2024-01-01"]


def test_conflicting_values_are_the_ones_chosen(repo):
    tables = _tables(_import())
    curation = _merge(
        tables,
        "li_jane_doe",
        "li_jane_doe_axa",
        label="Jane Doe-Martin",
        profile_name="Jane D.",
    )
    store = cur.curated_store(_store(tables), CONFIG, curation)
    profile = profile_payload.profile(store, CONFIG, slug="li_jane_doe")
    assert profile["full_name"] == "Jane Doe-Martin"
    assert profile["profile_name"] == "Jane D."
    assert _search(store, "martin") == ["li_jane_doe"]


def test_a_chosen_source_name_finds_the_person_kept_and_no_one_else(repo):
    # Several merges, so the duplicates are not the last people in the table.
    tables = _tables(_import())
    before = copy.deepcopy(tables)
    base = _store(tables)
    _merge(tables, "li_jane_doe", "li_jane_doe_axa", profile_name="Janet Doherty")
    curation = _label(tables, "li_john_smith", "Johnny")
    store = cur.curated_store(base, CONFIG, curation)
    assert _search(store, "doherty") == ["li_jane_doe"]
    # Curating a view never changes the tables it reads: another workspace
    # reading the same datasets does not see this one's decisions.
    assert tables == before
    assert _search(base, "doherty") == []


def test_the_merge_is_recorded_as_same_as_and_merged_into(repo):
    tables = _tables(_import())
    _merge(tables, "li_jane_doe", "li_jane_doe_axa")
    graph = repo.graphs[GRAPH]
    kept, merged = (
        URIRef(linkedin_person_uri(JANE)),
        URIRef(linkedin_person_uri(JANE_AXA)),
    )
    assert (merged, cur.ABI.mergedInto, kept) in graph
    assert (merged, OWL.sameAs, kept) in graph
    assert len(list(graph.subjects(RDF.type, PROV.Activity))) == 1


def test_a_merge_into_a_merged_person_follows_to_the_one_kept(repo):
    tables = _tables(_import())
    _merge(tables, "li_jane_doe", "li_jane_doe_axa")
    curation = _merge(tables, "li_john_smith", "li_jane_doe")
    assert curation.canonical_slug("li_jane_doe_axa") == "li_john_smith"
    store = cur.curated_store(_store(tables), CONFIG, curation)
    assert {row["slug"] for row in store.tables["people"]} == {"alice", "li_john_smith"}


def test_a_merge_that_would_make_a_cycle_is_refused(repo):
    tables = _tables(_import())
    _merge(tables, "li_jane_doe", "li_jane_doe_axa")
    with pytest.raises(cur.CurationError):
        _merge(tables, "li_jane_doe_axa", "li_jane_doe")


def test_canonical_slug_survives_a_hand_made_cycle():
    curation = cur.Curation(
        merges={
            "a": cur.MergeRecord("a", "b", "", ""),
            "b": cur.MergeRecord("b", "a", "", ""),
        }
    )
    assert curation.canonical_slug("a") in {"a", "b"}


def test_the_merge_preview_names_both_people_and_the_result(repo):
    tables = _tables(_import())
    preview = cur.merge_preview(
        _store(tables), CONFIG, cur.EMPTY, keep="li_jane_doe", merge="li_jane_doe_axa"
    )
    assert preview["keep"]["full_name"] == "Jane Doe"
    assert preview["merge"]["full_name"] == "Jane D."
    assert preview["choices"]["label"] == ["Jane Doe", "Jane D."]
    assert preview["keep"]["counts"]["connections"] == 1
    assert preview["after"]["counts"]["experience"] == 1
    assert preview["already_merged"] is False


def test_a_merged_person_absent_from_this_view_stands_in_for_the_one_kept(repo):
    tables = _tables(_import())
    curation = _merge(tables, "li_jane_doe", "li_jane_doe_axa")
    without_kept = {
        logical: [row for row in rows if row.get("slug") != "li_jane_doe"]
        for logical, rows in tables.items()
    }
    curated = cur.apply_curation(without_kept, curation)
    assert "li_jane_doe" in _people(curated)
    assert "li_jane_doe_axa" not in _people(curated)


# --- The next import reuses the person kept --------------------------------


def test_the_next_import_writes_the_person_kept(repo):
    tables = _tables(_import())
    curation = _merge(tables, "li_jane_doe", "li_jane_doe_axa")
    redirects = cur.import_redirects(curation)
    assert redirects[linkedin_person_uri(JANE_AXA)].uri == linkedin_person_uri(JANE)

    graph = _import(merged_people=redirects)
    assert (URIRef(linkedin_person_uri(JANE_AXA)), None, None) not in graph
    store = cur.curated_store(_store(_tables(graph)), CONFIG, curation)
    assert _search(store, "jane") == ["li_jane_doe"]


def test_read_import_redirects_reads_the_workspace_graph():
    class Store:
        def __init__(self, graph: Graph) -> None:
            self.graph = graph
            self.queries: list[str] = []

        def query(self, sparql: str) -> Any:
            self.queries.append(sparql)
            return iter(self.graph)

    repo = cur.MemoryCurationRepository()
    tables = _tables(_import())
    config = {**CONFIG, "data": {**CONFIG["data"], "namespace": "people_x"}}
    graph_iri = cur.curation_graph_iri(config, "ws-a")
    repo.change(
        graph_iri,
        remove=Graph(),
        add=cur.merge_change(
            Graph(),
            graph_iri,
            keep=_ref(tables, "li_jane_doe"),
            merge=_ref(tables, "li_jane_doe_axa"),
            label=None,
            profile_name=None,
            user_id="u1",
        )[1],
    )
    store = Store(repo.graphs[graph_iri])
    redirects = cur.read_import_redirects(store, config, "ws-a")
    assert set(redirects) == {linkedin_person_uri(JANE_AXA)}
    assert f"GRAPH <{graph_iri}>" in store.queries[0]


def test_the_curation_graph_is_per_workspace_and_instance():
    config = {**CONFIG, "data": {**CONFIG["data"], "namespace": "people_x"}}
    assert cur.curation_graph_iri(config, "ws-a") == GRAPH
    assert cur.curation_graph_iri(config, "ws/../b") == (
        "http://ontology.naas.ai/graph/ws____b/people_x/curation"
    )
    custom = {
        **config,
        "data": {**config["data"], "curation_graph": "urn:x:{workspace_id}"},
    }
    assert cur.curation_graph_iri(custom, "ws-a") == "urn:x:ws-a"


# --- Existing records ------------------------------------------------------


def test_the_backfill_adds_source_names_and_touches_nothing_else():
    graph = _import()
    before = {(s, p, o) for s, p, o in graph if p != LINKEDIN.profile_name}
    graph.remove((None, LINKEDIN.profile_name, None))

    added = missing_profile_names(graph)
    names = {str(o) for o in added.objects(None, LINKEDIN.profile_name)}
    assert names == {"Jane Doe", "Jane D.", "John Smith"}
    # The owner was not imported as a connection, and has no source name.
    assert (URIRef(OWNER), None, None) not in added
    graph += added
    assert {(s, p, o) for s, p, o in graph if p != LINKEDIN.profile_name} == before
    # Run again: nothing left to add.
    assert len(missing_profile_names(graph)) == 0


def test_a_dataset_written_before_profile_name_reads_as_before():
    tables = _tables(_import())
    for row in tables["people"]:
        row.pop("profile_name")
        row.pop("iri")
    store = _store(tables)
    assert set(_search(store, "jane")) == {"li_jane_doe", "li_jane_doe_axa"}
    assert (
        profile_payload.profile(store, CONFIG, slug="li_jane_doe")["profile_name"]
        is None
    )


def test_profile_name_literal_is_typed():
    graph = _import()
    assert (
        URIRef(linkedin_person_uri(JOHN)),
        LINKEDIN.profile_name,
        Literal("John Smith", datatype=XSD.string),
    ) in graph


# --- Fast paths: what a request reads --------------------------------------


class DatasetStore:
    """A triple store that runs SPARQL on named graphs, as the platform's does."""

    def __init__(self) -> None:
        self.dataset = Dataset()
        self.queries: list[str] = []

    def query(self, sparql: str) -> Any:
        self.queries.append(sparql)
        return self.dataset.query(sparql)

    def insert(self, graph: Graph, graph_name: URIRef) -> None:
        named = self.dataset.graph(graph_name)
        for triple in graph:
            named.add(triple)

    def remove(self, graph: Graph, graph_name: URIRef) -> None:
        named = self.dataset.graph(graph_name)
        for triple in graph:
            named.remove(triple)


def test_reading_a_curation_graph_leaves_its_history_out():
    store = DatasetStore()
    cur.set_repository(cur.TripleStoreCurationRepository(store))
    try:
        tables = _tables(_import())
        _label(tables, "li_john_smith", "Johnny Lee")
        curation = _merge(tables, "li_jane_doe", "li_jane_doe_axa")
        stored = store.dataset.graph(URIRef(GRAPH))
        assert len(list(stored.subjects(RDF.type, PROV.Activity))) == 2

        read = cur.repository().read(GRAPH)
        assert not list(read.subjects(RDF.type, PROV.Activity))
        assert len(read) < len(stored)
        assert curation.labels == {"li_john_smith": "Johnny Lee"}
        assert curation.canonical_slug("li_jane_doe_axa") == "li_jane_doe"
    finally:
        cur.set_repository(None)


def test_a_person_iri_is_one_lookup_in_the_graphs_named():
    store = DatasetStore()
    a, b, other = (URIRef(f"http://ontology.naas.ai/graph/{g}") for g in "abc")
    slug = cur.ABI.profile_slug
    store.dataset.graph(a).add(
        (URIRef("urn:p:typed"), slug, Literal("typed", datatype=XSD.string))
    )
    store.dataset.graph(b).add((URIRef("urn:p:plain"), slug, Literal("plain")))
    store.dataset.graph(other).add(
        (URIRef("urn:p:elsewhere"), slug, Literal("elsewhere"))
    )
    graphs = [str(a), str(b), "http://bad> } DROP ALL {"]

    assert cur.find_person_iri(store, graphs, "typed") == "urn:p:typed"
    assert cur.find_person_iri(store, graphs, "plain") == "urn:p:plain"
    # Only the graphs named are asked, and an IRI that is not plain is left out.
    assert cur.find_person_iri(store, graphs, "elsewhere") is None
    assert cur.find_person_iri(store, graphs, 'x" } } #') is None
    assert all("DROP" not in query for query in store.queries)
    assert cur.find_person_iri(store, [], "typed") is None


class GatedRepository(cur.MemoryCurationRepository):
    """Reads that a background refresh can be held in, after reading."""

    def __init__(self) -> None:
        super().__init__()
        self.reads = 0
        self.hold = threading.Event()
        self.held = threading.Event()
        self.holding = False

    def read(self, graph_iri: str) -> Graph:
        self.reads += 1
        copy = super().read(graph_iri)
        if (
            self.holding
            and threading.current_thread().name == "people-curation-refresh"
        ):
            self.held.set()
            self.hold.wait(5)
        return copy


def _settle() -> None:
    deadline = time.monotonic() + 5
    while cur._refreshing and time.monotonic() < deadline:
        time.sleep(0.01)


def test_a_stale_curation_is_answered_at_once_and_read_again_in_the_background(
    monkeypatch,
):
    repo = GatedRepository()
    cur.set_repository(repo)
    try:
        tables = _tables(_import())
        monkeypatch.setattr(cur, "CACHE_SECONDS", 0.0)
        assert cur.load_curation(GRAPH).is_empty
        # Another worker edits a label: this one's copy does not know yet.
        repo.change(
            GRAPH,
            remove=Graph(),
            add=cur.label_change(
                Graph(), GRAPH, _ref(tables, "li_john_smith"), "Johnny", user_id="u2"
            )[1],
        )
        repo.holding = True
        assert cur.load_curation(GRAPH).is_empty  # answered without waiting
        assert repo.held.wait(5)
        repo.hold.set()
        _settle()
        assert cur.load_curation(GRAPH).labels == {"li_john_smith": "Johnny"}
    finally:
        cur.set_repository(None)


def test_a_refresh_that_read_before_a_write_does_not_hide_the_write(monkeypatch):
    repo = GatedRepository()
    cur.set_repository(repo)
    try:
        tables = _tables(_import())
        monkeypatch.setattr(cur, "CACHE_SECONDS", 0.0)
        cur.load_curation(GRAPH)
        repo.holding = True
        cur.load_curation(GRAPH)  # starts a background read
        assert repo.held.wait(5)  # it read the graph before the write below
        _label(tables, "li_john_smith", "Johnny Lee")
        repo.hold.set()
        _settle()
        repo.holding = False
        assert cur.load_curation(GRAPH).labels == {"li_john_smith": "Johnny Lee"}
    finally:
        cur.set_repository(None)
