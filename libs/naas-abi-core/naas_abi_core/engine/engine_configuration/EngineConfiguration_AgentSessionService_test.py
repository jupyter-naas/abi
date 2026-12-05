"""``services.agent_session``: off unless configured, and its adapters."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock

import pytest
from naas_abi_core.engine.Engine import Engine
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ServicesConfiguration,
)
from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
    AgentSessionServiceConfiguration,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportLocalProcessAdapter import (
    AgentTransportLocalProcessAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherBusAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    SessionStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.WaitNotifierNotificationAdapter import (
    WaitNotifierNotificationAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
)


def test_the_service_is_off_unless_configured():
    assert ServicesConfiguration().agent_session is None
    assert ServicesConfiguration().local_backends(["agent_session"]) == {}


def test_a_configured_service_and_its_adapters(tmp_path):
    configuration = ServicesConfiguration(
        agent_session={
            "transport": {
                "adapter": "local_process",
                "config": {"root": str(tmp_path), "single_user_development": True},
            },
            "profiles": [{"id": "fake", "command": "python", "mode": "default"}],
            "max_live_agents": 3,
            "text_merge_ms": 100,
        }
    )
    service = configuration.agent_session.load()
    assert isinstance(service, AgentSessionService)
    assert isinstance(service.store, SessionStoreDocumentAdapter)
    assert isinstance(service.publisher, LivePublisherBusAdapter)
    assert isinstance(service.transport, AgentTransportLocalProcessAdapter)
    assert service.runner.settings.max_live_agents == 3
    assert service.runner.settings.text_merge_seconds == pytest.approx(0.1)
    assert service.profiles.resolve("fake", "ws-1").mode == "default"
    # Waits go to the inbox when the engine has a notification service.
    assert isinstance(service.waits, WaitNotifierNotificationAdapter)
    found = configuration.local_backends(["agent_session"])
    assert str(tmp_path) in found["agent_session"]


def test_the_local_process_transport_needs_single_user_development(tmp_path):
    with pytest.raises(ValueError, match="single_user_development"):
        AgentSessionServiceConfiguration(
            transport={"adapter": "local_process", "config": {"root": str(tmp_path)}}
        )


def test_in_memory_adapters_and_unique_profiles(tmp_path):
    configuration = AgentSessionServiceConfiguration(
        store="in_memory",
        live="in_memory",
        transport={"adapter": "in_memory", "config": {"state_root": str(tmp_path)}},
    )
    assert isinstance(configuration.load().transport, AgentTransportInMemoryAdapter)
    assert "this process" in configuration.local_storage()
    with pytest.raises(ValueError, match="each id once"):
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"},
            profiles=[{"id": "a", "command": "x"}, {"id": "a", "command": "y"}],
        )


def test_shutdown_interrupts_agent_turns_before_the_lease_goes():
    calls: list[str] = []
    engine = Engine.__new__(Engine)
    engine._Engine__nats_dependencies = None  # type: ignore[attr-defined]
    engine._Engine__nats_primary_adapters = []  # type: ignore[attr-defined]
    engine._Engine__nats_runtime_started = False  # type: ignore[attr-defined]
    engine._Engine__job_loader = None  # type: ignore[attr-defined]
    engine._Engine__job_loader_lock = threading.Lock()  # type: ignore[attr-defined]
    engine._Engine__serving_lock = threading.RLock()  # type: ignore[attr-defined]
    ownership = MagicMock()
    ownership.release.side_effect = lambda: calls.append("release")
    engine._Engine__ownership = ownership  # type: ignore[attr-defined]
    services = MagicMock()
    services.agent_session_available.return_value = True
    services.agent_session.stop_runner.side_effect = lambda: calls.append("stop_runner")
    engine._Engine__services = services  # type: ignore[attr-defined]

    engine.shutdown()

    assert calls == ["stop_runner", "release"]


def _bare_engine(nats: object) -> Engine:
    engine = Engine.__new__(Engine)
    engine._Engine__configuration = MagicMock(nats=nats)  # type: ignore[attr-defined]
    engine._Engine__instance_id = "engine-1"  # type: ignore[attr-defined]
    engine._Engine__nats_dependencies = None  # type: ignore[attr-defined]
    services = MagicMock()
    services.agent_session_available.return_value = True
    engine._Engine__services = services  # type: ignore[attr-defined]
    return engine


def test_without_nats_only_the_serving_process_runs_agents():
    # Engine.load starts no runner without NATS (no lease says who serves): the
    # API asks for it, and a CLI command or a script that loads the engine
    # with the same configuration never does.
    engine = _bare_engine(nats=None)
    engine.serve_agent_sessions()
    engine.services.agent_session.start_runner.assert_called_once_with("engine-1")


def test_with_nats_the_lease_decides():
    engine = _bare_engine(nats=MagicMock())
    engine.serve_agent_sessions()
    engine.services.agent_session.start_runner.assert_not_called()


def test_the_api_process_serves_agent_sessions(monkeypatch):
    from naas_abi_core.apps.api import api

    calls: list[str] = []

    class FakeEngine:
        def load(self) -> None:
            calls.append("load")

        def serve_agent_sessions(self) -> None:
            calls.append("serve_agent_sessions")

    monkeypatch.setattr(api, "Engine", FakeEngine)
    api.LazyEngine().get()
    assert calls == ["load", "serve_agent_sessions"]
