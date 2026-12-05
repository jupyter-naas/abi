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

FAKE_PROGRAM = {
    "id": "fake",
    "command": "python",
    "args": ["-m", "naas_abi_core.services.agent_session.testing.fake_acp_agent"],
    "model_env": "FAKE_MODEL",
    "mode": "default",
    "models": {"fake-model": "fake-own-model"},
}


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
            "programs": [FAKE_PROGRAM],
            "profiles": [{"id": "fake", "program": "fake", "model": "fake-model"}],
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
    resolved = service.profiles.resolve("fake", "ws-1")
    assert resolved.mode == "default"
    assert resolved.env["FAKE_MODEL"] == "fake-own-model"
    assert service.offers is None and service.offer_check  # refused until registered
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
            programs=[FAKE_PROGRAM],
            profiles=[
                {"id": "a", "program": "fake", "model": "fake-model"},
                {"id": "a", "program": "fake", "model": "fake-model"},
            ],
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

        def serve_work(self) -> None:
            calls.append("serve_work")

    monkeypatch.setattr(api, "Engine", FakeEngine)
    api.LazyEngine().get()
    assert calls == ["load", "serve_agent_sessions", "serve_work"]


def test_the_example_programs_are_valid_and_profiles_are_checked_at_load():
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
        CLAUDE_CODE,
        OPENCODE,
    )

    configuration = AgentSessionServiceConfiguration(
        transport={"adapter": "in_memory"},
        programs=[CLAUDE_CODE, OPENCODE],
        profiles=[
            {
                "id": "claude-code",
                "program": "claude-code",
                "model": "claude-sonnet-5",
                "tools": ["list_agents", "ask_agent", "ask"],
                "secrets": {"model_key": "ANTHROPIC_API_KEY"},
            },
            {
                "id": "opencode",
                "program": "opencode",
                "model": "claude-sonnet-5",
                "secrets": {"model_key": "ANTHROPIC_API_KEY"},
            },
        ],
    )
    catalog = configuration.catalog()
    claude = catalog.resolve("claude-code", None)
    assert claude.env["ANTHROPIC_MODEL"] == "claude-sonnet-5"
    assert claude.env["DISABLE_AUTOUPDATER"] == "1" and claude.mode == "default"
    assert claude.secrets == (
        ("ANTHROPIC_API_KEY", "abi-claude-code", "ANTHROPIC_API_KEY"),
    )
    assert claude.env["MCP_TOOL_TIMEOUT"] == "600000"
    assert claude.env["CLAUDE_CODE_EXECUTABLE"] == "/usr/local/bin/claude"
    assert "ANTHROPIC_API_KEY" not in claude.env  # a name, never a value in env
    opencode = catalog.resolve("opencode", None)
    assert (
        '"model":"anthropic/claude-sonnet-5"' in opencode.env["OPENCODE_CONFIG_CONTENT"]
    )
    assert '"mcp_timeout":600000' in opencode.env["OPENCODE_CONFIG_CONTENT"]
    assert opencode.secrets == (
        ("ANTHROPIC_API_KEY", "abi-opencode", "ANTHROPIC_API_KEY"),
    )
    # A profile whose model its program does not run: refused at load.
    with pytest.raises(ValueError, match="does not run the model"):
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"},
            programs=[CLAUDE_CODE],
            profiles=[
                {
                    "id": "x",
                    "program": "claude-code",
                    "model": "gpt-9",
                    "secrets": {"model_key": "K"},
                }
            ],
        )
    # A program cannot let a profile set the model, an endpoint or a secret.
    for key in ("ANTHROPIC_MODEL", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "MCP_X"):
        with pytest.raises(ValueError, match="cannot be set by a profile"):
            AgentSessionServiceConfiguration(
                transport={"adapter": "in_memory"},
                programs=[{**CLAUDE_CODE, "allowed_env": [key]}],
            )


def test_development_settings_need_single_user_development():
    with pytest.raises(ValueError, match="single_user_development"):
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"}, offer_check=False
        )
    with pytest.raises(ValueError, match="single_user_development"):
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"}, credentials="local"
        )
    service = AgentSessionServiceConfiguration(
        store="in_memory",
        live="in_memory",
        transport={"adapter": "in_memory"},
        single_user_development=True,
        offer_check=False,
        credentials="local",
        mcp_url="http://127.0.0.1:9879/api/agent-sessions/mcp",
    ).load()
    assert service.offer_refusal("abi:", "any-model") is None
    assert service.mcp_url.endswith("/api/agent-sessions/mcp")


def test_a_profile_runs_locally_only_in_single_user_development():
    local = {"id": "here", "program": "fake", "model": "fake-model", "runs": "local"}
    with pytest.raises(ValueError, match="single-user development"):
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"},
            programs=[FAKE_PROGRAM],
            profiles=[local],
        )
    configuration = AgentSessionServiceConfiguration(
        transport={"adapter": "in_memory"},
        programs=[FAKE_PROGRAM],
        profiles=[local],
        single_user_development=True,
    )
    assert configuration.catalog().resolve("here", None).id == "here"


def test_the_old_profile_shape_points_to_programs():
    for old in ({"command": "claude-agent-acp"}, {"placement": {"credentials": "x"}}):
        with pytest.raises(ValueError, match="belong to a program now") as raised:
            AgentSessionServiceConfiguration(
                transport={"adapter": "in_memory"},
                profiles=[{"id": "claude", "program": "x", "model": "m", **old}],
            )
        assert "services.agent_session.programs" in str(raised.value)


def test_a_program_names_its_machine_credentials():
    program = {**FAKE_PROGRAM, "machine_credentials": ["GH_TOKEN"]}
    configuration = AgentSessionServiceConfiguration(
        transport={"adapter": "in_memory"},
        programs=[program],
        profiles=[{"id": "fake", "program": "fake", "model": "fake-model"}],
    )
    profile = configuration.catalog().resolve("fake", None)
    assert profile.placement["credentials"] == "GH_TOKEN"
    with pytest.raises(ValueError, match="machine credential"):
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"},
            programs=[{**FAKE_PROGRAM, "machine_credentials": ["not a name"]}],
        )


def test_in_a_sandbox_each_slot_names_an_openshell_provider_profile_of_abi():
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
        CLAUDE_CODE,
        OPENCODE,
    )

    sandboxed = {
        "transport": {"adapter": "openshell", "config": {"template": "agents"}},
        "credentials": "openshell",
    }
    AgentSessionServiceConfiguration(**sandboxed, programs=[CLAUDE_CODE, OPENCODE])
    for provider in ("anthropic", "abi-mcp", "abi-forgejo-git"):
        slot = {"name": "model_key", "env": "ANTHROPIC_API_KEY", "provider": provider}
        program = {**CLAUDE_CODE, "secrets": [slot]}
        with pytest.raises(ValueError, match="not an OpenShell provider profile"):
            AgentSessionServiceConfiguration(**sandboxed, programs=[program])
        # Outside a sandbox the provider is not used: no check.
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"}, programs=[program]
        )
