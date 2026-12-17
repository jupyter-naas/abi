from unittest.mock import MagicMock

from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    EngineConfiguration,
)
from naas_abi_core.engine.engine_loaders.EngineNATSDependencies import (
    EngineNATSDependencies,
)
from naas_abi_core.engine.engine_loaders.EngineServiceLoader import EngineServiceLoader
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.module.Module import ModuleDependencies
from naas_abi_core.services.bus.BusService import BusService
from naas_abi_core.services.document.DocumentService import DocumentService

# IEngine.Services accessor -> services configuration field, for every service
# loaded on demand (model_registry/coding_environment/source_control always load).
ON_DEMAND = {
    "document": "document",
    "object_storage": "object_storage",
    "dataset": "dataset",
    "triple_store": "triple_store",
    "vector_store": "vector_store",
    "secret": "secret",
    "kv": "kv",
    "email": "email",
    "cache": "cache",
    "activity_log": "activity_log",
    "events": "event",
}


def _loader(monkeypatch, nats, services=None):
    """A loader whose service owners are stubs, so no backend is touched."""
    config = EngineConfiguration(
        api={},
        global_config={"ai_mode": "local"},
        modules=[],
        nats=nats,
        services=services or {},
    )
    for field in ON_DEMAND.values():
        owner_config = getattr(config.services, field)
        monkeypatch.setattr(type(owner_config), "load", lambda self: MagicMock())
    monkeypatch.setattr(EngineServiceLoader, "_load_bus", lambda self: MagicMock())
    return EngineServiceLoader(config)


def _available(services: IEngine.Services) -> set[str]:
    return {
        name for name in [*ON_DEMAND, "bus"] if getattr(services, f"{name}_available")()
    }


def test_nats_mode_loads_every_service_without_module_dependencies(monkeypatch):
    # In NATS mode the engine is the service host for remote modules too, which
    # declare their dependencies at runtime, not in this engine's module list.
    services = _loader(monkeypatch, {}).load_services({})

    assert _available(services) == {*ON_DEMAND, "bus"}


def test_the_snapshot_service_is_built_over_the_triple_store_and_object_storage(
    monkeypatch,
):
    services = _loader(monkeypatch, {}).load_services({})

    snapshots = services.triple_store_snapshot
    assert snapshots.triple_store is services.triple_store
    assert snapshots.object_storage is services.object_storage


def test_no_snapshot_service_without_object_storage_or_when_disabled(monkeypatch):
    from naas_abi_core.services.triple_store.TripleStoreService import (
        TripleStoreService,
    )

    services = _loader(monkeypatch, None).load_services(
        {"m": ModuleDependencies(modules=[], services=[TripleStoreService])}
    )
    assert not services.triple_store_snapshot_available()

    disabled = {
        "triple_store": {
            "triple_store_adapter": {
                "adapter": "oxigraph_embedded",
                "config": {"store_path": "storage/triplestore/oxigraph"},
            },
            "snapshots": {"enabled": False},
        }
    }
    services = _loader(monkeypatch, {}, disabled).load_services({})
    assert not services.triple_store_snapshot_available()


def test_without_nats_only_declared_services_load(monkeypatch):
    services = _loader(monkeypatch, None).load_services(
        {"m": ModuleDependencies(modules=[], services=[DocumentService])}
    )

    assert _available(services) == {"document"}


def test_bus_telemetry_setting_survives_owner_and_dependency_wiring(monkeypatch):
    config = EngineConfiguration(
        api={},
        global_config={"ai_mode": "local"},
        modules=[],
        nats={},
        services={
            "bus": {
                "emit_message_events": True,
                "bus_adapter": {"adapter": "nats_jetstream", "config": {}},
            }
        },
    )
    adapter = MagicMock()
    monkeypatch.setattr(
        "naas_abi_core.services.bus.adapters.secondary.NATSJetStreamAdapter.NATSJetStreamAdapter",
        lambda *args: adapter,
    )
    bus = EngineServiceLoader(config)._load_bus()
    assert bus.emit_message_events
    wiring = EngineNATSDependencies(config.nats, TEST_TOKENS.source("engine"))
    try:
        dependencies = wiring.build(
            IEngine.Services(bus=BusService(MagicMock(), emit_message_events=True))
        )
        assert dependencies.bus.emit_message_events
        assert dependencies.bus.services_wired
    finally:
        wiring.close()


def _config(nats, services=None):
    return EngineConfiguration(
        api={},
        global_config={"ai_mode": "local"},
        modules=[],
        nats=nats,
        services=services or {},
    )


def test_local_backends_cover_every_service_a_nats_engine_owns():
    loader = EngineServiceLoader(_config({}))

    found = loader.local_backends({})

    # Defaults keep data on this host; the bus is the broker's JetStream.
    assert {
        "activity_log",
        "cache",
        "coding_environment",
        "dataset",
        "document",
        "event",
        "iam",
        "kv",
        "notification",
        "object_storage",
        "source_control",
        "triple_store",
        "vector_store",
    } == set(found)


def test_local_backends_skip_services_this_engine_does_not_load():
    loader = EngineServiceLoader(_config(None))

    found = loader.local_backends(
        {"m": ModuleDependencies(modules=[], services=[DocumentService])}
    )

    # IAM, coding environment and source control always load.
    assert set(found) == {"document", "iam", "coding_environment", "source_control"}


def test_an_activity_log_in_documents_loads_the_document_service(monkeypatch):
    from naas_abi_core.services.activity_log.ActivityLogService import (
        ActivityLogService,
    )

    services = _loader(
        monkeypatch,
        None,
        {"activity_log": {"activity_log_adapter": {"adapter": "document"}}},
    ).load_services(
        {"m": ModuleDependencies(modules=[], services=[ActivityLogService])}
    )

    assert services.document_available()
    assert services.activity_log_available()


def test_without_nats_the_default_activity_log_leaves_documents_unloaded(
    monkeypatch,
):
    # The 2.x default (SQLite): loading documents would move agent memory too.
    from naas_abi_core.services.activity_log.ActivityLogService import (
        ActivityLogService,
    )

    services = _loader(monkeypatch, None).load_services(
        {"m": ModuleDependencies(modules=[], services=[ActivityLogService])}
    )

    assert not services.document_available()
    assert services.activity_log_available()
