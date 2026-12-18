"""Tests for the per-graph people datasets (the workspace_dataset read model).

Against a real DuckLake warehouse in a temporary directory, as in datasets_test:
the namespaces, the writes and the snapshot versions are what is under test.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from naas_abi_core.services.dataset.DatasetFactory import DatasetFactory
from naas_abi_core.services.dataset.DatasetPort import ColumnSpec, DatasetSpec
from naas_abi_core.services.dataset.DatasetService import DatasetService
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.config_loader import (
    load_config,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    datasets as ds,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    graph_datasets as gd,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    search_payload,
)
from naas_abi_marketplace.domains.intelligence.modules.people.utils.paths import (
    DEMO_GRAPH_FILE,
)
from rdflib import Graph

WS_PEOPLE = "http://ontology.naas.ai/graph/ws-1fe2cd925ef1/people"
OTHER_PEOPLE = "http://ontology.naas.ai/graph/ws-other/people"


@pytest.fixture
def warehouse(tmp_path: Path) -> DatasetService:
    return DatasetFactory.DatasetServiceDuckLake(
        f"sqlite:{tmp_path / 'datasets.sqlite'}", str(tmp_path / "data")
    )


@pytest.fixture
def config() -> dict[str, Any]:
    return load_config()


@pytest.fixture(scope="module")
def demo_graph() -> Graph:
    graph = Graph()
    graph.parse(DEMO_GRAPH_FILE, format="turtle")
    return graph


def test_namespace_is_named_after_the_graph(config: dict[str, Any]) -> None:
    assert gd.graph_namespace(config, WS_PEOPLE) == "people__ws_1fe2cd925ef1_people"


def test_namespace_of_an_iri_without_graph_segment(config: dict[str, Any]) -> None:
    assert gd.graph_namespace(config, "urn:x:People") == "people__urn_x_people"


def test_materialize_then_load_serves_search(
    warehouse: DatasetService, config: dict[str, Any], demo_graph: Graph
) -> None:
    result = gd.materialize_graph(warehouse, config, WS_PEOPLE, demo_graph)

    assert result["people"] > 0
    store = gd.load_store(warehouse, config, [result["namespace"]])
    payload = search_payload.search(store, config, query="", facet="", page=1)
    assert payload["total"] == result["people"]


def test_empty_graph_is_an_empty_directory_not_a_missing_one(
    warehouse: DatasetService, config: dict[str, Any]
) -> None:
    result = gd.materialize_graph(warehouse, config, WS_PEOPLE, Graph())

    assert result["people"] == 0
    assert gd.dataset_version(warehouse, config, result["namespace"]) is not None
    store = gd.load_store(warehouse, config, [result["namespace"]])
    assert (
        search_payload.search(store, config, query="", facet="", page=1)["total"] == 0
    )


def test_never_materialized_names_the_sync_job(
    warehouse: DatasetService, config: dict[str, Any]
) -> None:
    with pytest.raises(ds.DatasetsMissingError) as raised:
        gd.load_store(warehouse, config, [gd.graph_namespace(config, WS_PEOPLE)])
    assert "people_intelligence_sync_workspace_people_job" in raised.value.command


def test_unsynced_graphs_are_skipped_when_another_is_there(
    warehouse: DatasetService, config: dict[str, Any], demo_graph: Graph
) -> None:
    written = gd.materialize_graph(warehouse, config, WS_PEOPLE, demo_graph)
    missing = gd.graph_namespace(config, OTHER_PEOPLE)

    store = gd.load_store(warehouse, config, [missing, written["namespace"]])

    payload = search_payload.search(store, config, query="", facet="", page=1)
    assert payload["total"] == written["people"]


def test_a_person_in_two_graphs_is_listed_once(
    warehouse: DatasetService, config: dict[str, Any], demo_graph: Graph
) -> None:
    first = gd.materialize_graph(warehouse, config, WS_PEOPLE, demo_graph)
    second = gd.materialize_graph(warehouse, config, OTHER_PEOPLE, demo_graph)

    store = gd.load_store(warehouse, config, [first["namespace"], second["namespace"]])

    payload = search_payload.search(store, config, query="", facet="", page=1)
    assert payload["total"] == first["people"]


def test_rematerializing_moves_the_snapshot(
    warehouse: DatasetService, config: dict[str, Any], demo_graph: Graph
) -> None:
    namespace = gd.materialize_graph(warehouse, config, WS_PEOPLE, Graph())["namespace"]
    before = gd.dataset_version(warehouse, config, namespace)

    gd.materialize_graph(warehouse, config, WS_PEOPLE, demo_graph)

    assert gd.dataset_version(warehouse, config, namespace) != before


def test_writing_another_graph_leaves_the_version_alone(
    warehouse: DatasetService, config: dict[str, Any], demo_graph: Graph
) -> None:
    namespace = gd.materialize_graph(warehouse, config, WS_PEOPLE, demo_graph)[
        "namespace"
    ]
    before = gd.dataset_version(warehouse, config, namespace)

    gd.materialize_graph(warehouse, config, OTHER_PEOPLE, Graph())

    assert gd.dataset_version(warehouse, config, namespace) == before


def test_a_section_table_a_sync_left_unwritten_reads_as_empty(
    warehouse: DatasetService, config: dict[str, Any], demo_graph: Graph
) -> None:
    written = gd.materialize_graph(warehouse, config, WS_PEOPLE, demo_graph)
    warehouse.drop(
        config["data"]["tables"]["education"], namespace=written["namespace"]
    )

    tables = gd.read_namespace(warehouse, config, written["namespace"])

    assert tables is not None
    assert tables["education"] == []
    assert len(tables["people"]) == written["people"]


# --- Names an instance chooses: the registry ------------------------------------

REGISTRY = "people_registry"
ACME = gd.GraphNamespace(
    graph=WS_PEOPLE,
    namespace="people_acme",
    label="Acme",
    description="People of the Acme account",
)


@pytest.fixture
def registered(config: dict[str, Any]) -> dict[str, Any]:
    """The shipped config with a registry: names are the instance's to choose."""
    return {**config, "data": {**config["data"], "registry_namespace": REGISTRY}}


def test_without_a_registry_nothing_is_read_or_recorded(
    config: dict[str, Any],
) -> None:
    class Untouchable:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"the dataset service was asked for {name}")

    assert gd.read_registry(Untouchable(), config) == {}  # type: ignore[arg-type]


def test_an_empty_registry_keeps_the_rule(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    result = gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph)

    assert result["namespace"] == "people__ws_1fe2cd925ef1_people"
    assert gd.read_registry(warehouse, registered) == {}


def test_a_chosen_name_is_written_and_read_back(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    result = gd.materialize_graph(
        warehouse, registered, WS_PEOPLE, demo_graph, name=ACME
    )

    assert result["namespace"] == "people_acme"
    registry = gd.read_registry(warehouse, registered)
    assert registry == {WS_PEOPLE: ACME}
    # The reader's side: the same function, given the registry.
    assert gd.graph_namespace(registered, WS_PEOPLE, registry) == "people_acme"
    assert gd.graph_namespace(registered, OTHER_PEOPLE, registry) == (
        "people__ws_other_people"
    )
    store = gd.load_store(warehouse, registered, ["people_acme"])
    payload = search_payload.search(store, registered, query="", facet="", page=1)
    assert payload["total"] == result["people"]


def test_a_writer_that_names_nothing_keeps_the_chosen_name(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, Graph(), name=ACME)

    again = gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph)

    assert again["namespace"] == "people_acme"
    assert gd.read_registry(warehouse, registered)[WS_PEOPLE] == ACME


def test_a_new_description_is_recorded(
    warehouse: DatasetService, registered: dict[str, Any]
) -> None:
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, Graph(), name=ACME)
    renamed = gd.GraphNamespace(
        WS_PEOPLE, "people_acme", "Acme Corp", "People of the Acme Corp account"
    )

    gd.materialize_graph(warehouse, registered, WS_PEOPLE, Graph(), name=renamed)

    assert gd.read_registry(warehouse, registered)[WS_PEOPLE] == renamed


def test_a_name_another_graph_holds_is_refused_before_any_write(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, Graph(), name=ACME)
    before = gd.dataset_version(warehouse, registered, "people_acme")
    thief = gd.GraphNamespace(OTHER_PEOPLE, "people_acme")

    with pytest.raises(gd.NamespaceTakenError, match=WS_PEOPLE):
        gd.materialize_graph(
            warehouse, registered, OTHER_PEOPLE, demo_graph, name=thief
        )

    assert gd.dataset_version(warehouse, registered, "people_acme") == before
    assert OTHER_PEOPLE not in gd.read_registry(warehouse, registered)


def test_a_name_for_another_graph_is_refused(
    warehouse: DatasetService, registered: dict[str, Any]
) -> None:
    with pytest.raises(ValueError, match="names graph"):
        gd.materialize_graph(warehouse, registered, OTHER_PEOPLE, Graph(), name=ACME)


def test_a_name_that_is_not_an_identifier_is_refused(
    warehouse: DatasetService, registered: dict[str, Any]
) -> None:
    bad = gd.GraphNamespace(WS_PEOPLE, "people acme")
    with pytest.raises(ValueError, match="SQL identifier"):
        gd.materialize_graph(warehouse, registered, WS_PEOPLE, Graph(), name=bad)


def test_a_chosen_name_needs_a_registry(
    warehouse: DatasetService, config: dict[str, Any]
) -> None:
    with pytest.raises(ValueError, match="registry_namespace"):
        gd.materialize_graph(warehouse, config, WS_PEOPLE, Graph(), name=ACME)


def test_writing_under_a_new_name_switches_the_entry(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph, name=ACME)
    moved = gd.GraphNamespace(WS_PEOPLE, "people_acme_corp")

    result = gd.materialize_graph(
        warehouse, registered, WS_PEOPLE, demo_graph, name=moved
    )

    assert result["namespace"] == "people_acme_corp"
    assert result["previous"] == "people_acme"
    assert gd.read_registry(warehouse, registered)[WS_PEOPLE] == moved
    # The old dataset is left for an explicit drop.
    assert gd.read_namespace(warehouse, registered, "people_acme") is not None


def test_renaming_copies_switches_then_drops(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    """Rename an existing graph's dataset: write the new one, switch the entry,
    drop the old one, without reading the graph again."""
    old = gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph)
    before = gd.read_namespace(warehouse, registered, old["namespace"])
    assert before is not None

    renamed = gd.rename_graph_namespace(warehouse, registered, ACME)

    assert renamed["from"] == old["namespace"]
    assert renamed["to"] == "people_acme"
    assert renamed["rows"] == {logical: len(rows) for logical, rows in before.items()}
    assert renamed["dropped"] == []
    registry = gd.read_registry(warehouse, registered)
    assert gd.graph_namespace(registered, WS_PEOPLE, registry) == "people_acme"
    after = gd.read_namespace(warehouse, registered, "people_acme")
    assert after is not None
    assert sorted(r["slug"] for r in after["people"]) == sorted(
        r["slug"] for r in before["people"]
    )
    # Both are there until the old one is dropped.
    assert gd.read_namespace(warehouse, registered, old["namespace"]) is not None

    dropped = gd.drop_namespace(warehouse, registered, old["namespace"])

    assert set(dropped) == set(registered["data"]["tables"].values())
    assert warehouse.list(namespace=old["namespace"]) == []
    store = gd.load_store(warehouse, registered, ["people_acme"])
    payload = search_payload.search(store, registered, query="", facet="", page=1)
    assert payload["total"] == old["people"]


def test_renaming_twice_is_a_no_op(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph)
    gd.rename_graph_namespace(warehouse, registered, ACME)
    version = gd.dataset_version(warehouse, registered, "people_acme")

    again = gd.rename_graph_namespace(warehouse, registered, ACME)

    assert again["from"] == again["to"] == "people_acme"
    assert again["rows"] == {}
    assert gd.dataset_version(warehouse, registered, "people_acme") == version


def test_renaming_can_drop_the_old_dataset_at_once(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    old = gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph)

    renamed = gd.rename_graph_namespace(warehouse, registered, ACME, drop_previous=True)

    assert renamed["dropped"]
    assert warehouse.list(namespace=old["namespace"]) == []


def test_renaming_a_graph_never_written_says_so(
    warehouse: DatasetService, registered: dict[str, Any]
) -> None:
    with pytest.raises(ds.DatasetsMissingError):
        gd.rename_graph_namespace(warehouse, registered, ACME)
    assert gd.read_registry(warehouse, registered) == {}


def test_a_copy_that_lost_rows_is_not_switched_to(
    warehouse: DatasetService,
    registered: dict[str, Any],
    demo_graph: Graph,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph)
    publish = gd.export.publish

    def lossy(service: Any, config: dict[str, Any], tables: Any) -> None:
        publish(service, config, {**tables, "people": tables["people"][:1]})

    monkeypatch.setattr(gd.export, "publish", lossy)

    with pytest.raises(gd.NamespaceCopyError, match="people"):
        gd.rename_graph_namespace(warehouse, registered, ACME)
    assert gd.read_registry(warehouse, registered) == {}


def test_a_registered_dataset_is_never_dropped(
    warehouse: DatasetService, registered: dict[str, Any]
) -> None:
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, Graph(), name=ACME)

    with pytest.raises(ValueError, match="still the dataset of"):
        gd.drop_namespace(warehouse, registered, "people_acme")
    with pytest.raises(ValueError, match="registry"):
        gd.drop_namespace(warehouse, registered, REGISTRY)


def test_copy_namespace_copies_a_dataset_that_is_no_graphs(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    """A whole-directory export is a namespace of its own, not a graph's."""
    tables = gd.export.build_rows(demo_graph, registered)
    gd.export.publish(warehouse, registered, tables)

    rows = gd.copy_namespace(warehouse, registered, "people", "people_all")

    assert rows["people"] == len(tables["people"])
    assert gd.read_registry(warehouse, registered) == {}


# --- What a chosen name may not take, and what may be dropped (review of #1944) ---


def test_a_chosen_name_in_the_rules_space_is_refused(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    """Graph B's default dataset is never another graph's chosen name."""
    gd.materialize_graph(warehouse, registered, OTHER_PEOPLE, Graph())
    others = gd.graph_namespace(registered, OTHER_PEOPLE)
    base = registered["data"]["namespace"]

    for taken in (others, base, f"{base}__anything"):
        with pytest.raises(ValueError, match="rule"):
            gd.materialize_graph(
                warehouse,
                registered,
                WS_PEOPLE,
                demo_graph,
                name=gd.GraphNamespace(WS_PEOPLE, taken),
            )

    assert gd.read_registry(warehouse, registered) == {}
    tables = gd.read_namespace(warehouse, registered, others)
    assert tables is not None and tables["people"] == []


def test_a_chosen_name_in_upper_case_is_refused(
    warehouse: DatasetService, registered: dict[str, Any]
) -> None:
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, Graph(), name=ACME)
    shouting = gd.GraphNamespace(OTHER_PEOPLE, "People_Acme")

    with pytest.raises(ValueError, match="lower-case"):
        gd.materialize_graph(
            warehouse, registered, OTHER_PEOPLE, Graph(), name=shouting
        )


def test_a_chosen_name_that_already_holds_tables_is_refused(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    """Tables no registry entry explains are someone's: never written over."""
    tables = gd.export.build_rows(demo_graph, registered)
    gd.export.publish(warehouse, gd._for_namespace(registered, "people_acme"), tables)
    before = gd.dataset_version(warehouse, registered, "people_acme")

    with pytest.raises(gd.NamespaceTakenError, match="already holds tables"):
        gd.materialize_graph(warehouse, registered, WS_PEOPLE, Graph(), name=ACME)
    with pytest.raises(gd.NamespaceTakenError, match="already holds tables"):
        gd.rename_graph_namespace(warehouse, registered, ACME)

    assert gd.dataset_version(warehouse, registered, "people_acme") == before
    assert gd.read_registry(warehouse, registered) == {}


def test_the_rule_never_writes_into_a_namespace_another_graph_holds(
    warehouse: DatasetService, registered: dict[str, Any]
) -> None:
    """An entry recorded before names were checked, giving OTHER's default name
    to WS_PEOPLE: OTHER's default-rule writer must not write over it."""
    others = gd.graph_namespace(registered, OTHER_PEOPLE)
    spec = gd._registry_spec(REGISTRY)
    ds.ensure_dataset(warehouse, spec)
    warehouse.write(
        spec.name,
        [
            {
                "graph": WS_PEOPLE,
                "namespace": others,
                "label": None,
                "description": None,
                "previous": None,
                "pending": None,
            }
        ],
        namespace=REGISTRY,
        mode="upsert",
    )

    with pytest.raises(gd.NamespaceTakenError, match=WS_PEOPLE):
        gd.materialize_graph(warehouse, registered, OTHER_PEOPLE, Graph())


def test_a_live_default_dataset_is_not_dropped_without_force(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    live = gd.materialize_graph(warehouse, registered, OTHER_PEOPLE, demo_graph)

    with pytest.raises(ValueError, match="force"):
        gd.drop_namespace(warehouse, registered, live["namespace"])
    assert gd.read_namespace(warehouse, registered, live["namespace"]) is not None

    assert gd.drop_namespace(warehouse, registered, live["namespace"], force=True)
    assert warehouse.list(namespace=live["namespace"]) == []


def test_the_whole_directory_is_not_dropped_without_force(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    base = registered["data"]["namespace"]
    gd.export.publish(
        warehouse, registered, gd.export.build_rows(demo_graph, registered)
    )

    with pytest.raises(ValueError, match="force"):
        gd.drop_namespace(warehouse, registered, base)
    assert gd.drop_namespace(warehouse, registered, base, force=True)


def test_without_a_registry_nothing_is_dropped_without_force(
    warehouse: DatasetService, config: dict[str, Any], demo_graph: Graph
) -> None:
    written = gd.materialize_graph(warehouse, config, WS_PEOPLE, demo_graph)

    with pytest.raises(ValueError, match="force"):
        gd.drop_namespace(warehouse, config, written["namespace"])


def test_an_earlier_chosen_name_may_be_dropped(
    warehouse: DatasetService, registered: dict[str, Any], demo_graph: Graph
) -> None:
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph, name=ACME)
    moved = gd.GraphNamespace(WS_PEOPLE, "people_acme_corp")
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph, name=moved)

    assert gd.drop_namespace(warehouse, registered, "people_acme")
    assert warehouse.list(namespace="people_acme") == []


def test_a_write_to_the_source_during_the_copy_aborts_the_switch(
    warehouse: DatasetService,
    registered: dict[str, Any],
    demo_graph: Graph,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sync that lands while the rows are copied would be lost by the switch."""
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph)
    copy = gd.copy_namespace

    def copy_then_sync(*args: Any, **kwargs: Any) -> Any:
        copied = copy(*args, **kwargs)
        gd.materialize_graph(warehouse, registered, WS_PEOPLE, Graph())
        return copied

    monkeypatch.setattr(gd, "copy_namespace", copy_then_sync)

    with pytest.raises(gd.NamespaceChangedError, match="during the copy"):
        gd.rename_graph_namespace(warehouse, registered, ACME)

    assert gd.read_registry(warehouse, registered) == {}
    # The partial copy is gone, so the next run can make it again.
    assert warehouse.list(namespace="people_acme") == []


def test_a_rename_runs_again_after_a_failed_copy(
    warehouse: DatasetService,
    registered: dict[str, Any],
    demo_graph: Graph,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph)
    publish = gd.export.publish

    def lossy(service: Any, config: dict[str, Any], tables: Any) -> None:
        publish(service, config, {**tables, "people": tables["people"][:1]})

    monkeypatch.setattr(gd.export, "publish", lossy)
    with pytest.raises(gd.NamespaceCopyError):
        gd.rename_graph_namespace(warehouse, registered, ACME)
    monkeypatch.undo()

    renamed = gd.rename_graph_namespace(warehouse, registered, ACME)

    assert renamed["rows"]["people"] == old["people"]
    assert gd.read_registry(warehouse, registered)[WS_PEOPLE] == ACME


# --- Registry upgrades, re-runs after a failed record, case (second review) ---


def test_a_registry_with_older_columns_keeps_its_rows(
    warehouse: DatasetService, registered: dict[str, Any]
) -> None:
    older = DatasetSpec(
        name=gd.REGISTRY_TABLE,
        namespace=REGISTRY,
        columns=tuple(
            ColumnSpec(name=column, type="string")
            for column in ("graph", "namespace", "label", "description")
        ),
        primary_key=("graph",),
    )
    warehouse.create(older)
    warehouse.write(
        older.name,
        [
            {
                "graph": OTHER_PEOPLE,
                "namespace": "people_other",
                "label": "Other",
                "description": "People of the other account",
            }
        ],
        namespace=REGISTRY,
        mode="upsert",
    )
    warehouse.flush(older.name, namespace=REGISTRY)

    gd.materialize_graph(warehouse, registered, WS_PEOPLE, Graph(), name=ACME)

    registry = gd.read_registry(warehouse, registered)
    assert registry[WS_PEOPLE] == ACME
    assert registry[OTHER_PEOPLE] == gd.GraphNamespace(
        OTHER_PEOPLE, "people_other", "Other", "People of the other account"
    )


def _record_fails_once(monkeypatch: pytest.MonkeyPatch) -> None:
    record = gd.record_namespace
    calls = {"n": 0}

    def flaky(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("catalog hiccup")
        return record(*args, **kwargs)

    monkeypatch.setattr(gd, "record_namespace", flaky)


def test_a_write_whose_record_failed_runs_again(
    warehouse: DatasetService,
    registered: dict[str, Any],
    demo_graph: Graph,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _record_fails_once(monkeypatch)
    with pytest.raises(RuntimeError, match="hiccup"):
        gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph, name=ACME)
    assert ACME.graph not in gd.read_registry(warehouse, registered)

    # The name is promised to this graph meanwhile: no other graph takes it,
    # and it is not dropped.
    with pytest.raises(gd.NamespaceTakenError, match=WS_PEOPLE):
        gd.materialize_graph(
            warehouse,
            registered,
            OTHER_PEOPLE,
            Graph(),
            name=gd.GraphNamespace(OTHER_PEOPLE, "people_acme"),
        )
    with pytest.raises(ValueError, match="being written"):
        gd.drop_namespace(warehouse, registered, "people_acme", force=True)

    written = gd.materialize_graph(
        warehouse, registered, WS_PEOPLE, demo_graph, name=ACME
    )

    assert written["namespace"] == "people_acme"
    assert gd.read_registry(warehouse, registered)[WS_PEOPLE] == ACME


def test_a_rename_whose_record_failed_runs_again(
    warehouse: DatasetService,
    registered: dict[str, Any],
    demo_graph: Graph,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = gd.materialize_graph(warehouse, registered, WS_PEOPLE, demo_graph)
    _record_fails_once(monkeypatch)
    with pytest.raises(RuntimeError, match="hiccup"):
        gd.rename_graph_namespace(warehouse, registered, ACME)
    # Readers still read the old name.
    assert (
        gd.graph_namespace(
            registered, WS_PEOPLE, gd.read_registry(warehouse, registered)
        )
        == old["namespace"]
    )

    renamed = gd.rename_graph_namespace(warehouse, registered, ACME)

    assert renamed["rows"]["people"] == old["people"]
    assert gd.read_registry(warehouse, registered)[WS_PEOPLE] == ACME
    # The old name is a previous dataset again, droppable without force.
    assert gd.drop_namespace(warehouse, registered, old["namespace"])


def test_the_guards_ignore_case(
    warehouse: DatasetService, registered: dict[str, Any]
) -> None:
    gd.materialize_graph(warehouse, registered, WS_PEOPLE, Graph(), name=ACME)

    with pytest.raises(ValueError, match="still the dataset of"):
        gd.drop_namespace(warehouse, registered, "PEOPLE_ACME", force=True)
    with pytest.raises(ValueError, match="registry"):
        gd.drop_namespace(warehouse, registered, REGISTRY.upper(), force=True)
    shouting = {
        **registered,
        "data": {**registered["data"], "namespace": "People"},
    }
    with pytest.raises(ValueError, match="rule"):
        gd.check_chosen_name(shouting, "people__ws_other_people")


def test_a_linkedin_url_only_a_later_source_states_is_kept(
    config: dict[str, Any],
) -> None:
    def source(**person: Any) -> dict[str, list[dict[str, Any]]]:
        return {
            "people": [{"slug": "jane", "full_name": "Jane Doe", **person}],
            "experience": [{"slug": "jane", "seq": 0, "title": person.get("title")}],
        }

    store = gd.merge_tables(
        config,
        [
            source(linkedin_url=None, title="Partner"),
            source(linkedin_url="https://www.linkedin.com/in/jane", title="CEO"),
            source(linkedin_url="https://www.linkedin.com/in/other", title="CTO"),
        ],
    )
    tables = store._tables
    people = tables["people"]
    assert [row["linkedin_url"] for row in people] == [
        "https://www.linkedin.com/in/jane"
    ]
    # Everything else is the first source's.
    assert [row["title"] for row in tables["experience"]] == ["Partner"]
