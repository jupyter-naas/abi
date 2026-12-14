"""The caches wired to ``INVALIDATION`` (#1795): what another API process changes is
dropped here, and what this process changes is told to the others.

``other`` is a second ``CacheInvalidation`` on the same broadcast, with an origin of
its own: the other process."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.local_broadcast import (  # noqa: E501
    LocalBroadcast,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.invalidation import (
    CacheInvalidation,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.runtime import use_coordination


@pytest.fixture
def other() -> Iterator[CacheInvalidation]:
    bus = LocalBroadcast()
    with use_coordination(broadcast=bus):
        yield CacheInvalidation(bus)


def _heard(other: CacheInvalidation, channel: str) -> list[str | None]:
    keys: list[str | None] = []
    other.on(channel, keys.append)
    return keys


def test_authz_drops_what_another_process_changed(other) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam import authz

    authz.AUTHZ._containers.update({"ws-1": ("p", 0.0), "ws-2": ("p", 0.0)})
    authz.AUTHZ._offers["ws-1"] = ("o", 0.0)

    other.invalidate(authz.CHANNEL_WORKSPACES, "ws-1")
    assert set(authz.AUTHZ._containers) == {"ws-2"}

    other.invalidate(authz.CHANNEL_OFFERS)
    assert authz.AUTHZ._offers == {}

    other.invalidate(authz.CHANNEL_WORKSPACES)
    assert authz.AUTHZ._containers == {}


def test_authz_tells_the_others(other) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam import authz

    workspaces = _heard(other, authz.CHANNEL_WORKSPACES)
    offers = _heard(other, authz.CHANNEL_OFFERS)

    authz.AUTHZ.forget_workspace("ws-1")
    authz.AUTHZ.forget_workspaces()
    authz.AUTHZ.forget_offers()

    assert workspaces == ["ws-1", None]
    assert offers == [None]


def test_the_platform_offer_is_read_again_everywhere(other) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam import platform_offer

    platform_offer._cache = (0.0, "policy", None)
    other.invalidate(platform_offer.CHANNEL)
    assert platform_offer._cache is None

    told = _heard(other, platform_offer.CHANNEL)
    platform_offer._cache = (0.0, "policy", None)
    platform_offer.forget()
    assert platform_offer._cache is None
    assert told == [None]


def test_container_defaults_follow_another_process(other) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
        CHANNEL,
        CONTAINER_DEFAULTS,
        DefaultsRecord,
    )

    defaults = CONTAINER_DEFAULTS
    for container in ("org-1", "org-1/ws-1", "org-2"):
        defaults.remember(DefaultsRecord(container, "p", "m", "a"))
        defaults._grouped[container] = True
    defaults._missing["org-3"] = 0.0
    try:
        other.invalidate(CHANNEL, "org-1")  # dropped there, with what is below it
        assert set(defaults._known) >= {"org-2"}
        assert "org-1" not in defaults._known and "org-1/ws-1" not in defaults._known
        assert "org-1/ws-1" not in defaults._grouped and "org-2" in defaults._grouped

        other.invalidate(CHANNEL, "org-3")  # made there: no longer missing here
        assert "org-3" not in defaults._missing

        other.invalidate(CHANNEL)  # regrouped everywhere
        assert defaults._grouped == {} and defaults._missing == {}
        assert "org-2" in defaults._known

        told = _heard(other, CHANNEL)
        defaults.forget_grouped("org-2")
        assert told == ["org-2"]
    finally:
        for container in ("org-1", "org-1/ws-1", "org-2"):
            defaults._known.pop(container, None)
            defaults._grouped.pop(container, None)


def _graph_service():  # noqa: ANN202
    # The module reads the ontology base IRI of the engine at import.
    from types import SimpleNamespace
    from unittest.mock import patch

    from naas_abi import ABIModule

    config = SimpleNamespace(
        configuration=SimpleNamespace(
            nexus_config=SimpleNamespace(ontology_base_uri="http://example.org/")
        )
    )
    with patch.object(ABIModule, "get_instance", return_value=config):
        from naas_abi.apps.nexus.apps.api.app.services.graph import service
    return service


def test_graph_generations_move_together(other, monkeypatch) -> None:
    service = _graph_service()
    monkeypatch.setattr(service, "_schedule_cache_prune", lambda: None)

    graph = "http://example.org/graph/g1"
    before = service._GRAPH_GENERATIONS.get(graph, 0)
    other.invalidate(service.CHANNEL_GRAPH, graph)
    assert service._GRAPH_GENERATIONS[graph] == before + 1

    scope = "test-scope"
    before = service._GRAPH_SCOPE_GENERATIONS.get(scope, 0)
    other.invalidate(service.CHANNEL_SCOPE, scope)
    assert service._GRAPH_SCOPE_GENERATIONS[scope] == before + 1

    wipe = service._GRAPH_CACHE_GENERATION
    other.invalidate(service.CHANNEL_WIPE)
    assert service._GRAPH_CACHE_GENERATION == wipe + 1
    assert service._GRAPH_SCOPE_GENERATIONS == {}

    told = _heard(other, service.CHANNEL_GRAPH)
    service._invalidate_graph_cache(graph)
    assert told == [graph]


def test_ontology_caches_are_dropped_everywhere(other) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.ontology import service

    service._dynamic_uri_to_path["http://example.org/o"] = "o.ttl"
    other.invalidate(service.CHANNEL, service.IMPORTS)
    assert "http://example.org/o" in service._dynamic_uri_to_path  # imports only

    other.invalidate(service.CHANNEL)
    assert service._dynamic_uri_to_path == {}
