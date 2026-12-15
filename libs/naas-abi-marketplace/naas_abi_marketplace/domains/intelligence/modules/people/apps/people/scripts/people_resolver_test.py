"""Tests for in-memory people data built from graph export rows."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.config_loader import (
    load_config,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    datasets as ds,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    people_resolver as pr,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.memory_people_store import (
    MemoryPeopleStore,
)

CONFIG = load_config()


def _store(rows: list[dict]) -> MemoryPeopleStore:
    return MemoryPeopleStore({"people": rows}, CONFIG)


def test_fetch_people_by_slug() -> None:
    store = _store([{"slug": "ada", "full_name": "Ada", "search_text": "ada engineer"}])
    found = store.fetch_people(
        namespace="people",
        table="people",
        where="slug = 'ada'",
        limit=1,
    )
    assert found[0]["slug"] == "ada"


def test_search_text_like_via_fetch_people() -> None:
    store = _store(
        [
            {"slug": "a", "full_name": "A", "search_text": "audit partner france"},
            {"slug": "b", "full_name": "B", "search_text": "tax advisor"},
        ]
    )
    where = "(search_text LIKE 'audit%' OR search_text LIKE '% audit%')"
    hits = ds.fetch_people(
        store, namespace="people", table="people", where=where, limit=10
    )
    assert [row["slug"] for row in hits] == ["a"]


# --- Which graphs and which backend serve a workspace ---------------------

AXA_PEOPLE = "http://ontology.naas.ai/graph/ws-1fe2cd925ef1/people"
AXA_MARKET = "http://ontology.naas.ai/graph/ws-1fe2cd925ef1/market"
AXA_KG = "http://ontology.naas.ai/graph/axa"
FMZ_DIRECTORY = "http://ontology.naas.ai/graph/people/forvismazars"
PLATFORM_BOARDS = "http://ontology.naas.ai/graph/people/market_intelligence"


def _workspace_config(backend: str = "workspace_dataset") -> dict[str, Any]:
    return {
        **CONFIG,
        "data": {
            **CONFIG["data"],
            "backend": backend,
            "namespace": "people_fmz",
            "graph": {
                **CONFIG["data"]["graph"],
                "iri": FMZ_DIRECTORY,
                "include_prefixes": [],
                "include_suffixes": ["/people"],
            },
        },
    }


def test_client_workspace_reads_only_its_own_people_graph() -> None:
    readable = frozenset({AXA_PEOPLE, AXA_MARKET, AXA_KG})
    assert pr.filter_graph_iris(readable, _workspace_config()) == [AXA_PEOPLE]


def test_platform_people_graphs_need_a_nexus_grant() -> None:
    config = _workspace_config()
    assert pr.filter_graph_iris(frozenset({AXA_PEOPLE}), config) == [AXA_PEOPLE]
    granted = frozenset({AXA_PEOPLE, FMZ_DIRECTORY, PLATFORM_BOARDS})
    # The instance's own directory counts once Nexus grants it; another
    # platform people graph does not match the suffix and stays out.
    assert pr.filter_graph_iris(granted, config) == sorted([AXA_PEOPLE, FMZ_DIRECTORY])


@pytest.mark.parametrize("backend", ["workspace_graphs", "workspace_dataset"])
def test_no_people_graph_is_a_lookup_error_not_a_ttl_fallback(
    monkeypatch: pytest.MonkeyPatch, backend: str
) -> None:
    async def readable(_user: str, _ws: str) -> frozenset[str]:
        return frozenset({AXA_MARKET, AXA_KG})

    monkeypatch.setattr(pr, "workspace_readable_iris", readable)

    def no_files(_config: dict[str, Any]) -> Any:
        raise AssertionError("TTL files must not be read for a workspace")

    monkeypatch.setattr(pr, "graph_from_config_files", no_files)
    with pytest.raises(pr.NoPeopleGraphError, match="people_intelligence_sync"):
        asyncio.run(
            pr.resolve_people_store(
                _workspace_config(backend), workspace_id="ws-1fe2cd925ef1", user_id="u"
            )
        )


def test_workspace_dataset_reads_the_materialized_dataset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def readable(_user: str, _ws: str) -> frozenset[str]:
        return frozenset({AXA_PEOPLE, AXA_KG})

    loaded: list[str] = []

    def read_namespace(_service: Any, _config: dict[str, Any], namespace: str) -> Any:
        loaded.append(namespace)
        return {"people": []}

    def merge(*_args: Any) -> Any:
        raise AssertionError("search must not merge graphs in workspace_dataset")

    monkeypatch.setattr(pr, "workspace_readable_iris", readable)
    monkeypatch.setattr(pr, "_dataset_service", lambda: object())
    monkeypatch.setattr(pr.graph_datasets, "dataset_version", lambda *_a: 7)
    monkeypatch.setattr(pr.graph_datasets, "read_namespace", read_namespace)
    monkeypatch.setattr(pr.tg, "merge_named_graphs", merge)
    pr._dataset_cache.clear()
    pr._namespace_cache.clear()

    config = _workspace_config()
    for _ in range(2):
        asyncio.run(
            pr.resolve_people_store(config, workspace_id="ws-1fe2cd925ef1", user_id="u")
        )

    # Built once, then served from the cache while the snapshot is unchanged.
    assert loaded == ["people_fmz__ws_1fe2cd925ef1_people"]


def test_a_new_snapshot_invalidates_the_cached_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def readable(_user: str, _ws: str) -> frozenset[str]:
        return frozenset({AXA_PEOPLE})

    version = {"n": 1}
    builds: list[int] = []

    def read_namespace(_service: Any, _config: dict[str, Any], _ns: str) -> Any:
        builds.append(version["n"])
        return {"people": []}

    monkeypatch.setattr(pr, "workspace_readable_iris", readable)
    monkeypatch.setattr(pr, "_dataset_service", lambda: object())
    monkeypatch.setattr(pr.graph_datasets, "dataset_version", lambda *_a: version["n"])
    monkeypatch.setattr(pr.graph_datasets, "read_namespace", read_namespace)
    pr._dataset_cache.clear()
    pr._namespace_cache.clear()

    config = _workspace_config()
    for n in (1, 2):
        version["n"] = n
        asyncio.run(
            pr.resolve_people_store(config, workspace_id="ws-1fe2cd925ef1", user_id="u")
        )

    assert builds == [1, 2]


def test_a_graph_two_workspaces_read_is_loaded_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    grants = {
        "ws-france": frozenset(
            {FMZ_DIRECTORY, "http://ontology.naas.ai/graph/ws-france/people"}
        ),
        "ws-group": frozenset(
            {FMZ_DIRECTORY, "http://ontology.naas.ai/graph/ws-group/people"}
        ),
    }

    async def readable(_user: str, ws: str) -> frozenset[str]:
        return grants[ws]

    loaded: list[str] = []

    def read_namespace(_service: Any, _config: dict[str, Any], namespace: str) -> Any:
        loaded.append(namespace)
        return {"people": []}

    monkeypatch.setattr(pr, "workspace_readable_iris", readable)
    monkeypatch.setattr(pr, "_dataset_service", lambda: object())
    monkeypatch.setattr(pr.graph_datasets, "dataset_version", lambda *_a: 3)
    monkeypatch.setattr(pr.graph_datasets, "read_namespace", read_namespace)
    pr._dataset_cache.clear()
    pr._namespace_cache.clear()

    config = _workspace_config()
    for ws in grants:
        asyncio.run(pr.resolve_people_store(config, workspace_id=ws, user_id="u"))

    assert loaded.count("people_fmz__people_forvismazars") == 1
    assert len(loaded) == 3


def test_the_refresher_reads_only_what_a_sync_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    namespaces = [
        "people_fmz__people_forvismazars",
        "people_fmz__ws_1fe2cd925ef1_people",
    ]
    versions = dict.fromkeys(namespaces, 1)
    loaded: list[str] = []

    class Service:
        def list(self) -> list[Any]:
            return [
                SimpleNamespace(namespace=ns)
                for ns in [*namespaces, "market_intelligence"]
            ]

    def read_namespace(_service: Any, _config: dict[str, Any], namespace: str) -> Any:
        loaded.append(namespace)
        return {"people": []}

    async def readable(_user: str, _ws: str) -> frozenset[str]:
        return frozenset({AXA_PEOPLE})

    monkeypatch.setattr(pr, "_dataset_service", Service)
    monkeypatch.setattr(pr, "workspace_readable_iris", readable)
    monkeypatch.setattr(
        pr.graph_datasets, "dataset_version", lambda _s, _c, ns: versions[ns]
    )
    monkeypatch.setattr(pr.graph_datasets, "read_namespace", read_namespace)
    pr._dataset_cache.clear()
    pr._namespace_cache.clear()
    config = _workspace_config()

    assert pr.refresh_workspace_datasets(config) == 2
    assert pr.refresh_workspace_datasets(config) == 0
    versions["people_fmz__ws_1fe2cd925ef1_people"] = 2
    assert pr.refresh_workspace_datasets(config) == 1
    assert loaded == [*namespaces, "people_fmz__ws_1fe2cd925ef1_people"]

    # The first search after the refresh reads nothing.
    asyncio.run(
        pr.resolve_people_store(config, workspace_id="ws-1fe2cd925ef1", user_id="u")
    )
    assert len(loaded) == 3
    # Only the current version of each dataset stays cached.
    assert sorted(pr._namespace_cache) == [
        "people_fmz__people_forvismazars@1",
        "people_fmz__ws_1fe2cd925ef1_people@2",
    ]


# --- Names the instance chose (graph_datasets registry) -----------------------

ACME_PEOPLE = "http://ontology.naas.ai/graph/ws-acme/people"
OTHER_PEOPLE = "http://ontology.naas.ai/graph/ws-other/people"
ACME = pr.graph_datasets.GraphNamespace(ACME_PEOPLE, "people_acme")


def _registered_config() -> dict[str, Any]:
    config = _workspace_config()
    data = {**config["data"], "namespace": "people_x", "registry_namespace": "registry"}
    return {**config, "data": data}


def test_the_reader_reads_the_name_the_registry_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def readable(_user: str, _ws: str) -> frozenset[str]:
        return frozenset({ACME_PEOPLE, OTHER_PEOPLE})

    loaded: list[str] = []
    registry_reads: list[int] = []

    def read_namespace(_service: Any, _config: dict[str, Any], namespace: str) -> Any:
        loaded.append(namespace)
        return {"people": []}

    def read_registry(_service: Any, _config: dict[str, Any]) -> Any:
        registry_reads.append(1)
        return {ACME_PEOPLE: ACME}

    monkeypatch.setattr(pr, "workspace_readable_iris", readable)
    monkeypatch.setattr(pr, "_dataset_service", lambda: object())
    monkeypatch.setattr(pr.graph_datasets, "dataset_version", lambda *_a: 4)
    monkeypatch.setattr(pr.graph_datasets, "read_namespace", read_namespace)
    monkeypatch.setattr(pr.graph_datasets, "read_registry", read_registry)
    for cache in (pr._dataset_cache, pr._namespace_cache, pr._registry_cache):
        cache.clear()

    config = _registered_config()
    for _ in range(2):
        asyncio.run(
            pr.resolve_people_store(config, workspace_id="ws-acme", user_id="u")
        )

    # The chosen name for the graph that has one, the rule for the other.
    assert sorted(loaded) == ["people_acme", "people_x__ws_other_people"]
    # Read once while the registry's version is unchanged.
    assert registry_reads == [1]


def test_without_a_registry_it_is_never_read(monkeypatch: pytest.MonkeyPatch) -> None:
    def read_registry(*_a: Any) -> Any:
        raise AssertionError("no registry is configured")

    monkeypatch.setattr(pr.graph_datasets, "read_registry", read_registry)

    assert pr.dataset_registry(object(), _workspace_config()) == {}


def test_the_refresher_reads_the_chosen_names_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Service:
        def list(self) -> list[Any]:
            return [
                SimpleNamespace(namespace=ns)
                for ns in [
                    "people_acme",
                    "registry",
                    "people_x__ws_b_people",
                    "unrelated",
                ]
            ]

    loaded: list[str] = []

    def read_namespace(_service: Any, _config: dict[str, Any], namespace: str) -> Any:
        loaded.append(namespace)
        return {"people": []}

    monkeypatch.setattr(pr, "_dataset_service", Service)
    monkeypatch.setattr(pr.graph_datasets, "dataset_version", lambda *_a: 1)
    monkeypatch.setattr(pr.graph_datasets, "read_namespace", read_namespace)
    monkeypatch.setattr(
        pr.graph_datasets, "read_registry", lambda *_a: {ACME_PEOPLE: ACME}
    )
    for cache in (pr._dataset_cache, pr._namespace_cache, pr._registry_cache):
        cache.clear()

    assert pr.refresh_workspace_datasets(_registered_config()) == 2
    assert loaded == ["people_acme", "people_x__ws_b_people"]


def test_a_moved_registry_is_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """A rename switches an entry: the next request reads the new name."""

    async def readable(_user: str, _ws: str) -> frozenset[str]:
        return frozenset({ACME_PEOPLE})

    loaded: list[str] = []
    registry_version = {"n": 1}
    entries = {
        1: ACME,
        2: pr.graph_datasets.GraphNamespace(ACME_PEOPLE, "people_acme_corp"),
    }

    def version(_service: Any, _config: dict[str, Any], namespace: str) -> int:
        return registry_version["n"] if namespace == "registry" else 1

    def read_namespace(_service: Any, _config: dict[str, Any], namespace: str) -> Any:
        loaded.append(namespace)
        return {"people": []}

    monkeypatch.setattr(pr, "workspace_readable_iris", readable)
    monkeypatch.setattr(pr, "_dataset_service", lambda: object())
    monkeypatch.setattr(pr.graph_datasets, "dataset_version", version)
    monkeypatch.setattr(pr.graph_datasets, "read_namespace", read_namespace)
    monkeypatch.setattr(
        pr.graph_datasets,
        "read_registry",
        lambda *_a: {ACME_PEOPLE: entries[registry_version["n"]]},
    )
    for cache in (pr._dataset_cache, pr._namespace_cache, pr._registry_cache):
        cache.clear()

    config = _registered_config()
    asyncio.run(pr.resolve_people_store(config, workspace_id="ws-acme", user_id="u"))
    registry_version["n"] = 2
    asyncio.run(pr.resolve_people_store(config, workspace_id="ws-acme", user_id="u"))

    assert loaded == ["people_acme", "people_acme_corp"]
