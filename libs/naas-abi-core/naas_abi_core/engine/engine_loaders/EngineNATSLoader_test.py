"""Tests for EngineNATSLoader -- config-gated exposure of loaded services
over NATS. Only reads ``configuration.nats``, so a bare namespace stands in
for a full ``EngineConfiguration`` here rather than constructing one.

Covers every service ``expose_services`` knows how to wire, generically
(see ``_WIRED_SERVICES`` below), plus a couple of object_storage-specific
assertions kept from the original single-service version of this loader
(it's still a fine representative case: wraps the domain service, not the
raw adapter).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    NATSConfiguration,
)
from naas_abi_core.engine.engine_loaders.EngineNATSLoader import EngineNATSLoader
from naas_abi_core.engine.nats_test_tokens import TEST_SERVICE_KEY
from naas_abi_core.services.activity_log.adapters.primary.activity_log__primary_adapter__NATS import (
    ActivityLogPrimaryAdapterNATS,
)
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSecondaryAdapterNATSClient import (
    ActivityLogSecondaryAdapterNATSClient,
)
from naas_abi_core.services.agent_session.adapters.primary.agent_session__primary_adapter__NATS import (
    AgentSessionPrimaryAdapterNATS,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient import (
    AgentSessionSecondaryAdapterNATSClient,
)
from naas_abi_core.services.coding_environment.adapters.primary.coding_environment__primary_adapter__NATS import (
    CodingEnvironmentPrimaryAdapterNATS,
)
from naas_abi_core.services.coding_environment.adapters.secondary.CodingEnvironmentSecondaryAdapterNATSClient import (
    CodingEnvironmentSecondaryAdapterNATSClient,
)
from naas_abi_core.services.dataset.adapters.primary.dataset__primary_adapter__NATS import (
    DatasetPrimaryAdapterNATS,
)
from naas_abi_core.services.dataset.adapters.secondary.DatasetSecondaryAdapterNATSClient import (
    DatasetSecondaryAdapterNATSClient,
)
from naas_abi_core.services.document.adapters.primary.document__primary_adapter__NATS import (
    DocumentPrimaryAdapterNATS,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterNATSClient import (
    DocumentSecondaryAdapterNATSClient,
)
from naas_abi_core.services.email.adapters.primary.email__primary_adapter__NATS import (
    EmailPrimaryAdapterNATS,
)
from naas_abi_core.services.email.adapters.secondary.EmailSecondaryAdapterNATSClient import (
    EmailSecondaryAdapterNATSClient,
)
from naas_abi_core.services.event.adapters.primary.event__primary_adapter__NATS import (
    EventPrimaryAdapterNATS,
)
from naas_abi_core.services.event.adapters.secondary.EventSecondaryAdapterNATSClient import (
    EventSecondaryAdapterNATSClient,
)
from naas_abi_core.services.event.EventService import EventService
from naas_abi_core.services.keyvalue.adapters.primary.keyvalue__primary_adapter__NATS import (
    KeyValuePrimaryAdapterNATS,
)
from naas_abi_core.services.keyvalue.adapters.secondary.KeyValueSecondaryAdapterNATSClient import (
    KeyValueSecondaryAdapterNATSClient,
)
from naas_abi_core.services.notification.adapters.primary.notification__primary_adapter__NATS import (
    NotificationPrimaryAdapterNATS,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationSecondaryAdapterNATSClient import (
    NotificationSecondaryAdapterNATSClient,
)
from naas_abi_core.services.object_storage.adapters.primary.object_storage__primary_adapter__NATS import (
    ObjectStoragePrimaryAdapterNATS,
)
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterNATSClient import (
    ObjectStorageSecondaryAdapterNATSClient,
)
from naas_abi_core.services.secret.adaptors.primary.secret__primary_adapter__NATS import (
    SecretPrimaryAdapterNATS,
)
from naas_abi_core.services.secret.adaptors.secondary.SecretSecondaryAdapterNATSClient import (
    SecretSecondaryAdapterNATSClient,
)
from naas_abi_core.services.source_control.adapters.primary.source_control__primary_adapter__NATS import (
    SourceControlPrimaryAdapterNATS,
)
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
    SourceControlSecondaryAdapterNATSClient,
)
from naas_abi_core.services.triple_store.adapters.primary.triple_store__primary_adapter__NATS import (
    TripleStorePrimaryAdapterNATS,
)
from naas_abi_core.services.triple_store.adapters.secondary.TripleStoreSecondaryAdapterNATSClient import (
    TripleStoreSecondaryAdapterNATSClient,
)
from naas_abi_core.services.vector_store.adapters.primary.vector_store__primary_adapter__NATS import (
    VectorStorePrimaryAdapterNATS,
)
from naas_abi_core.services.vector_store.adapters.secondary.VectorStoreSecondaryAdapterNATSClient import (
    VectorStoreSecondaryAdapterNATSClient,
)
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService
from naas_abi_core.services.work.adapters.primary.work__primary_adapter__NATS import (
    WorkPrimaryAdapterNATS,
)
from naas_abi_core.services.work.adapters.secondary.WorkSecondaryAdapterNATSClient import (
    WorkSecondaryAdapterNATSClient,
)

# (available_flag, primary_class, client_class, wraps_raw_adapter)
# wraps_raw_adapter=True would mean the primary is constructed from
# services.<x>.adapter; every primary is now constructed from services.<x>
# itself, the domain service, so every call reaches it (and whatever it
# checks) and its event publishing holds for remote callers.
_WIRED_SERVICES = [
    ("document", DocumentPrimaryAdapterNATS, DocumentSecondaryAdapterNATSClient, False),
    (
        "object_storage",
        ObjectStoragePrimaryAdapterNATS,
        ObjectStorageSecondaryAdapterNATSClient,
        False,
    ),
    ("dataset", DatasetPrimaryAdapterNATS, DatasetSecondaryAdapterNATSClient, False),
    ("kv", KeyValuePrimaryAdapterNATS, KeyValueSecondaryAdapterNATSClient, False),
    ("email", EmailPrimaryAdapterNATS, EmailSecondaryAdapterNATSClient, False),
    (
        "activity_log",
        ActivityLogPrimaryAdapterNATS,
        ActivityLogSecondaryAdapterNATSClient,
        False,
    ),
    (
        "coding_environment",
        CodingEnvironmentPrimaryAdapterNATS,
        CodingEnvironmentSecondaryAdapterNATSClient,
        False,
    ),
    ("events", EventPrimaryAdapterNATS, EventSecondaryAdapterNATSClient, False),
    (
        "source_control",
        SourceControlPrimaryAdapterNATS,
        SourceControlSecondaryAdapterNATSClient,
        False,
    ),
    (
        "vector_store",
        VectorStorePrimaryAdapterNATS,
        VectorStoreSecondaryAdapterNATSClient,
        False,
    ),
    (
        "triple_store",
        TripleStorePrimaryAdapterNATS,
        TripleStoreSecondaryAdapterNATSClient,
        False,
    ),
]

_ALL_FLAGS = [name for name, *_ in _WIRED_SERVICES] + ["secret", "notification"]


def _services(available: dict[str, object] | None = None) -> MagicMock:
    """A MagicMock IEngine.Services with every ``<x>_available()`` defaulted
    to False. Pass e.g. ``{"object_storage": True}`` or
    ``{"object_storage": some_client_instance}`` to mark a service loaded --
    a bool just gets a fresh MagicMock adapter, anything else is used as
    the adapter directly (e.g. a real client instance, to test the
    re-exposure guard).

    ``secret`` is special-cased: it fans out over a *list* of adapters, not
    one, so ``True`` gives it a single-entry list of one fresh real
    (non-client) MagicMock adapter, and anything else is used as the list
    directly -- see the dedicated ``test_expose_services_*_secret_*`` tests
    below rather than the generic parametrized ones for its guard shape.
    """
    available = available or {}
    services = MagicMock()
    # Primaries that also accept a bare port tell the service by its type.
    services.events = MagicMock(spec=EventService)
    services.vector_store = MagicMock(spec=VectorStoreService)
    for flag in _ALL_FLAGS:
        getattr(services, f"{flag}_available").return_value = flag in available
        value = available.get(flag)
        if flag == "notification":
            if value is not None and value is not True:
                services.notification = value
            continue
        if flag == "secret":
            if value is True:
                services.secret.adapters = [MagicMock()]
            elif value is not None:
                services.secret.adapters = value
            continue
        adapter = MagicMock() if value is True else value
        if adapter is not None:
            getattr(services, flag).adapter = adapter
    services.model_registry_available.return_value = "model_registry" in available
    services.cache_available.return_value = False
    # Agent sessions: the service itself (or a client engine's NATS client).
    services.agent_session_available.return_value = "agent_session" in available
    if available.get("agent_session") not in (None, True):
        services.agent_session = available["agent_session"]
    # Work: the service itself (or a client engine's NATS client).
    services.work_available.return_value = "work" in available
    if available.get("work") not in (None, True):
        services.work = available["work"]
    return services


def test_expose_services_serves_agent_sessions_with_the_service_itself(monkeypatch):
    config = SimpleNamespace(nats=NATSConfiguration(nats_url="nats://example:4222"))
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    services = _services({"agent_session": True})
    (primary,) = loader.expose_services(services)

    assert isinstance(primary, AgentSessionPrimaryAdapterNATS)
    assert primary._sessions is services.agent_session


def test_expose_services_does_not_re_expose_the_agent_session_client(monkeypatch):
    config = SimpleNamespace(nats=NATSConfiguration())
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    client = MagicMock(spec=AgentSessionSecondaryAdapterNATSClient)
    assert loader.expose_services(_services({"agent_session": client})) == []
    run_coro.assert_not_called()


def test_expose_services_serves_work_with_the_service_itself(monkeypatch):
    config = SimpleNamespace(nats=NATSConfiguration(nats_url="nats://example:4222"))
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    services = _services({"work": True})
    (primary,) = loader.expose_services(services)

    assert isinstance(primary, WorkPrimaryAdapterNATS)
    assert primary._work is services.work


def test_expose_services_does_not_re_expose_the_work_client(monkeypatch):
    config = SimpleNamespace(nats=NATSConfiguration())
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    client = MagicMock(spec=WorkSecondaryAdapterNATSClient)
    assert loader.expose_services(_services({"work": client})) == []
    run_coro.assert_not_called()


def test_expose_services_is_a_noop_without_nats_config(monkeypatch):
    loader = EngineNATSLoader(SimpleNamespace(nats=None))
    connect = MagicMock()
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", connect)

    started = loader.expose_services(_services({"object_storage": True}))

    assert started == []
    connect.assert_not_called()


def test_expose_services_is_a_noop_when_nothing_was_loaded(monkeypatch):
    config = SimpleNamespace(nats=NATSConfiguration())
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    started = loader.expose_services(_services())

    assert started == []
    run_coro.assert_not_called()


@pytest.mark.parametrize(
    "flag,primary_cls,client_cls,wraps_raw_adapter", _WIRED_SERVICES
)
def test_expose_services_starts_a_primary_adapter_for_each_wired_service(
    monkeypatch, flag, primary_cls, client_cls, wraps_raw_adapter
):
    config = SimpleNamespace(nats=NATSConfiguration(nats_url="nats://example:4222"))
    loader = EngineNATSLoader(config)
    fake_nc = MagicMock()
    get_connection = MagicMock(return_value=fake_nc)
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr(
        "naas_abi_core.engine.nats_runtime.get_connection", get_connection
    )
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    services = _services({flag: True})
    started = loader.expose_services(services)

    get_connection.assert_called_once_with("nats://example:4222")
    assert len(started) == 1
    primary = started[0]
    assert isinstance(primary, primary_cls)
    expected_wrapped = (
        getattr(services, flag).adapter
        if wraps_raw_adapter
        else getattr(services, flag)
    )
    assert primary._adapter is expected_wrapped
    run_coro.assert_called_once()


@pytest.mark.parametrize(
    "flag,primary_cls,client_cls,wraps_raw_adapter", _WIRED_SERVICES
)
def test_expose_services_does_not_re_expose_a_remote_client(
    monkeypatch, flag, primary_cls, client_cls, wraps_raw_adapter
):
    config = SimpleNamespace(nats=NATSConfiguration())
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    remote_client = MagicMock(spec=client_cls)
    services = _services({flag: remote_client})

    started = loader.expose_services(services)

    assert started == []
    run_coro.assert_not_called()


def test_expose_services_starts_one_primary_per_available_service(monkeypatch):
    """Every wired service loaded at once -- the realistic boot scenario."""
    config = SimpleNamespace(nats=NATSConfiguration(nats_url="nats://example:4222"))
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    services = _services({flag: True for flag in _ALL_FLAGS})
    started = loader.expose_services(services)

    # +2 for secret and notification, which aren't in _WIRED_SERVICES
    # (different guard shapes).
    assert len(started) == len(_WIRED_SERVICES) + 2
    started_types = {type(p) for p in started}
    assert started_types == {
        primary_cls for _, primary_cls, _, _ in _WIRED_SERVICES
    } | {SecretPrimaryAdapterNATS, NotificationPrimaryAdapterNATS}


def test_expose_services_starts_the_notification_owner_only(monkeypatch):
    """The owner is served; a NATS facade (a client engine's) is not."""
    config = SimpleNamespace(nats=NATSConfiguration(nats_url="nats://example:4222"))
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    services = _services({"notification": True})
    [primary] = loader.expose_services(services)
    assert isinstance(primary, NotificationPrimaryAdapterNATS)
    assert primary._domain is services.notification

    facade = NotificationSecondaryAdapterNATSClient(
        "nats://example:4222", MagicMock(identity="engine")
    )
    assert loader.expose_services(_services({"notification": facade})) == []


# ---------------------------------------------------------------------------
# secret: exposed too (at Max's explicit direction, despite Stage 1's auth
# gap), but with a different re-exposure guard shape -- Secret fans out over
# a *list* of adapters: only its local ones are served, and it's skipped only
# when EVERY one of them is itself a NATS client.
# ---------------------------------------------------------------------------


def test_expose_services_starts_a_primary_adapter_for_secret(monkeypatch):
    config = SimpleNamespace(nats=NATSConfiguration(nats_url="nats://example:4222"))
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    services = _services({"secret": True})
    started = loader.expose_services(services)

    assert len(started) == 1
    assert isinstance(started[0], SecretPrimaryAdapterNATS)
    assert started[0]._adapter is services.secret
    run_coro.assert_called_once()


def test_expose_services_does_not_re_expose_secret_when_every_adapter_is_remote(
    monkeypatch,
):
    config = SimpleNamespace(nats=NATSConfiguration())
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    all_remote = [MagicMock(spec=SecretSecondaryAdapterNATSClient) for _ in range(2)]
    services = _services({"secret": all_remote})

    started = loader.expose_services(services)

    assert started == []
    run_coro.assert_not_called()


def test_expose_services_exposes_only_the_local_part_of_a_mixed_secret_fanout(
    monkeypatch,
):
    """A proxy is never served on the global subject (it could route into
    itself); the local adapters are, with the owner's event wiring."""
    from naas_abi_core.services.secret.Secret import Secret

    config = SimpleNamespace(nats=NATSConfiguration(nats_url="nats://example:4222"))
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    dotenv, naas = MagicMock(), MagicMock()
    upstream = MagicMock(spec=SecretSecondaryAdapterNATSClient)
    services = _services({"secret": [dotenv, upstream, naas]})

    started = loader.expose_services(services)

    assert len(started) == 1
    exposed = started[0]._adapter
    assert isinstance(exposed, Secret)
    assert exposed.adapters == [dotenv, naas]
    assert exposed.services is services.secret.services
    run_coro.assert_called_once()


@pytest.mark.parametrize("remote", [False, True])
def test_cache_exposes_cold_tier_and_skips_remote_proxy(monkeypatch, remote):
    from naas_abi_core.services.cache.adapters.primary.cache__primary_adapter__NATS import (
        CachePrimaryAdapterNATS,
    )
    from naas_abi_core.services.cache.adapters.secondary.CacheSecondaryAdapterNATSClient import (
        CacheSecondaryAdapterNATSClient,
    )
    from naas_abi_core.services.cache.CacheService import SingleTierCacheService

    loader = EngineNATSLoader(SimpleNamespace(nats=NATSConfiguration()))
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    monkeypatch.setattr(
        "naas_abi_core.engine.nats_runtime.run_coro", lambda coro: coro.close()
    )
    services = _services()
    services.cache_available.return_value = True
    services.cache.cold = MagicMock(spec=SingleTierCacheService)
    adapter = MagicMock(spec=CacheSecondaryAdapterNATSClient) if remote else MagicMock()
    services.cache.cold.adapter = adapter
    started = loader.expose_services(services)
    if remote:
        assert started == []
    else:
        assert len(started) == 1
        assert isinstance(started[0], CachePrimaryAdapterNATS)
        # The CacheService's view of its cold tier, not the bare adapter.
        assert started[0]._adapter is services.cache.cold


def test_each_cache_tier_subject_serves_its_own_adapter(monkeypatch):
    """Tiers may share a name (an entry's tier defaults to "cold"): tier.<i>
    serves the i-th configured adapter, through the CacheService's view."""
    from naas_abi_core.services.cache.CacheService import CacheService

    loader = EngineNATSLoader(SimpleNamespace(nats=NATSConfiguration()))
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    monkeypatch.setattr(
        "naas_abi_core.engine.nats_runtime.run_coro", lambda coro: coro.close()
    )
    services = _services()
    services.cache_available.return_value = True
    first, second = MagicMock(), MagicMock()
    services.cache = CacheService([("cold", first), ("cold", second)])

    _, tier_0, tier_1 = loader.expose_services(services)

    assert tier_0._adapter is services.cache.tier_at(0)
    assert tier_1._adapter is services.cache.tier_at(1)
    assert (tier_0._adapter.adapter, tier_1._adapter.adapter) == (first, second)


def test_expose_model_registry_owner(monkeypatch):
    from naas_abi_core.services.model_registry.adapters.primary.model_registry_nats import (
        ModelRegistryNATS,
    )

    config = SimpleNamespace(nats=NATSConfiguration())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    monkeypatch.setattr(
        "naas_abi_core.engine.nats_runtime.run_coro",
        MagicMock(side_effect=lambda coro: coro.close()),
    )
    services = _services({"model_registry": True})
    started = EngineNATSLoader(config).expose_services(services)
    assert len(started) == 1
    assert isinstance(started[0], ModelRegistryNATS)
    assert started[0].registry is services.model_registry


def test_streaming_configuration_is_optional_and_validated():
    from pydantic import ValidationError

    config = NATSConfiguration()
    assert config.models.generation_timeout_seconds is None
    assert config.models.streaming.max_upload_bytes == 16 * 1024 * 1024
    assert config.models.streaming.max_buffered_upload_bytes == 64 * 1024 * 1024
    with pytest.raises(ValidationError):
        NATSConfiguration(models={"streaming": {"max_upload_bytes": None}})
    assert config.object_storage_streaming.chunk_bytes == 65536
    for values in (
        {"idle_seconds": 0},
        {"idle_seconds": float("nan")},
        {"max_sessions": 0},
        {"max_upload_bytes": 0},
        {"chunk_bytes": 1},
    ):
        with pytest.raises(ValidationError):
            NATSConfiguration(object_storage_streaming=values)
    with pytest.raises(ValidationError):
        NATSConfiguration(models={"generation_timeout_seconds": -1})


def test_nats_configuration_rejects_conflicting_bus_and_cache_topologies():
    from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
        EngineConfiguration,
    )
    from pydantic import ValidationError

    base = {
        "api": {},
        "global_config": {"ai_mode": "local"},
        "modules": [],
        "nats": {},
    }
    assert EngineConfiguration(**base, services={}).nats is not None
    with pytest.raises(ValidationError, match="requires services.bus"):
        EngineConfiguration(
            **base,
            services={"bus": {"bus_adapter": {"adapter": "rabbitmq", "config": {}}}},
        )
    with pytest.raises(ValidationError, match="URLs must match"):
        EngineConfiguration(
            **base,
            services={
                "bus": {
                    "bus_adapter": {
                        "adapter": "nats_jetstream",
                        "config": {"nats_url": "nats://other:4222"},
                    }
                }
            },
        )
    with pytest.raises(ValidationError, match="cannot mix local and remote"):
        EngineConfiguration(
            **base,
            services={
                "cache": {
                    "adapters": [
                        {
                            "tier": "hot",
                            "adapter": "nats_rpc",
                            "config": {"service_key": TEST_SERVICE_KEY},
                        },
                        {"tier": "cold", "adapter": "fs", "config": {}},
                    ]
                }
            },
        )


# --- RPC overflow host


def _overflow_loader(monkeypatch, run_coro, **overflow):
    from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
        NATSRPCOverflowConfiguration,
    )

    config = SimpleNamespace(
        nats=NATSConfiguration(
            rpc_overflow=NATSRPCOverflowConfiguration(**overflow),
        )
    )
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)
    return EngineNATSLoader(config)


def test_expose_overflow_starts_and_installs_one_host_next_to_the_primaries(
    monkeypatch,
):
    from naas_abi_core.engine import nats_overflow
    from naas_abi_core.engine.nats_overflow import OverflowHost

    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    loader = _overflow_loader(monkeypatch, run_coro, max_value_bytes=1024 * 1024)

    started = loader.expose_overflow([object()])
    try:
        (host,) = started
        assert isinstance(host, OverflowHost)
        assert host.max_value_bytes == 1024 * 1024
        assert nats_overflow.current() is host
        run_coro.assert_called_once()
    finally:
        nats_overflow.uninstall(started[0])


@pytest.mark.parametrize(
    "primaries,enabled",
    [([], True), ([object()], False)],
    ids=["no-primary", "disabled"],
)
def test_expose_overflow_is_a_noop_without_primaries_or_when_disabled(
    monkeypatch, primaries, enabled
):
    from naas_abi_core.engine import nats_overflow

    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    loader = _overflow_loader(monkeypatch, run_coro, enabled=enabled)

    assert loader.expose_overflow(primaries) == []
    assert nats_overflow.current() is None
    run_coro.assert_not_called()


def test_expose_overflow_keeps_the_old_limit_when_the_broker_is_too_small(monkeypatch):
    from naas_abi_core.engine import nats_overflow

    def refuse(coro, *args, **kwargs):
        coro.close()
        raise ValueError("Broker payload is too small for transfers")

    loader = _overflow_loader(monkeypatch, MagicMock(side_effect=refuse))

    assert loader.expose_overflow([object()]) == []
    assert nats_overflow.current() is None


def test_expose_services_sizes_the_services_it_starts_from_the_configuration(
    monkeypatch,
):
    from naas_abi_core.engine import nats_dispatch

    # Restored after the test, like every monkeypatched attribute.
    monkeypatch.setattr(
        nats_dispatch,
        "_max_concurrent_requests",
        nats_dispatch.DEFAULT_MAX_CONCURRENT_REQUESTS,
    )
    config = SimpleNamespace(nats=NATSConfiguration(max_concurrent_requests=16))
    loader = EngineNATSLoader(config)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.get_connection", MagicMock())
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)

    (primary,) = loader.expose_services(_services({"document": True}))

    assert nats_dispatch.max_concurrent_requests() == 16
    assert primary._dispatch.max_workers == 16
