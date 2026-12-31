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
            "profiles": [
                {
                    "id": "fake",
                    "program": "fake",
                    "model": "fake-model",
                    "effort": "low",
                }
            ],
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
    assert resolved.effort == "low"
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
    # No job host without NATS: the runner runs the sandbox policy reconcile.
    engine.services.agent_session.start_runner.assert_called_once_with(
        "engine-1", reconcile=True
    )


def test_with_nats_the_lease_decides():
    engine = _bare_engine(nats=MagicMock())
    engine.serve_agent_sessions()
    engine.services.agent_session.start_runner.assert_not_called()


def test_with_nats_the_job_host_runs_the_reconcile_and_not_the_runner():
    engine = _bare_engine(nats=MagicMock())
    engine._Engine__start_agent_sessions()  # type: ignore[attr-defined]
    engine.services.agent_session.start_runner.assert_called_once_with(
        "engine-1", reconcile=False
    )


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
        ("ANTHROPIC_API_KEY", "abi-opencode-anthropic", "ANTHROPIC_API_KEY"),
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


def test_session_keys_come_from_the_engines_iam_and_live_eight_hours_by_default():
    from naas_abi_core.services.agent_session.adapters.secondary.McpSessionKeyAdapters import (
        McpSessionKeyIAMAdapter,
        McpSessionKeyInMemoryAdapter,
    )

    base = {
        "store": "in_memory",
        "live": "in_memory",
        "transport": {"adapter": "in_memory"},
    }
    service = AgentSessionServiceConfiguration(**base).load()
    assert isinstance(service.mcp_keys, McpSessionKeyIAMAdapter)
    assert service.runner.settings.mcp_key_seconds == 8 * 3600
    service = AgentSessionServiceConfiguration(
        **base, mcp_keys="in_memory", mcp_key_seconds=3600
    ).load()
    assert isinstance(service.mcp_keys, McpSessionKeyInMemoryAdapter)
    assert service.runner.settings.mcp_key_seconds == 3600
    assert (
        AgentSessionServiceConfiguration(**base, mcp_keys="none").load().mcp_keys
        is None
    )
    # IAM allows a day at most; less than ten minutes would renew all the time.
    for seconds in (599, 86401):
        with pytest.raises(ValueError):
            AgentSessionServiceConfiguration(**base, mcp_key_seconds=seconds)


def test_a_configured_engine_gives_its_agents_the_mcp_server_with_a_session_key(
    tmp_path,
):
    """``load()`` wires the session keys: an agent whose profile has tools gets
    ABI's MCP server in ``session/new``, with the key its delivery gives."""
    import json

    from naas_abi_core.services.agent_session.AgentSessionPorts import EventKind
    from naas_abi_core.services.agent_session.tests.support import (
        of_kind,
        wait_state,
        wait_turn_end,
    )

    mcp_url = "https://api.example.com/api/agent-sessions/mcp"
    service = AgentSessionServiceConfiguration(
        store="in_memory",
        live="in_memory",
        transport={"adapter": "in_memory", "config": {"state_root": str(tmp_path)}},
        programs=[FAKE_PROGRAM],
        profiles=[
            {
                "id": "tooled",
                "program": "fake",
                "model": "fake-model",
                "tools": ["list_agents"],
            }
        ],
        credentials="in_memory",
        mcp_url=mcp_url,
        mcp_keys="in_memory",
        offer_check=False,
        single_user_development=True,
    ).load()
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="tooled")
        wait_state(service, session.id, "idle")
        stored = service.store.get_session(session.id)
        assert stored.mcp_key is not None
        assert service.mcp_keys.is_active(stored.mcp_key.key_id)
        turn = service.prompt(session.id, "servers")
        wait_turn_end(service, session.id, turn)
        said = json.loads(of_kind(service, session.id, EventKind.TEXT)[-1].data["text"])
        assert said["mcp_servers"] == [
            {"name": "abi", "url": mcp_url, "headers": ["Authorization"]}
        ]
        service.close(session.id)
        assert not service.mcp_keys.is_active(stored.mcp_key.key_id)
    finally:
        service.stop_runner()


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


def test_in_a_sandbox_a_slots_provider_has_one_credential_the_slots_own():
    """A slot's secret reaches only its provider's hosts: a provider with
    several vendors' keys and hosts (``abi-opencode``), or whose credential is
    another variable, is refused at load."""
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
        OPENCODE,
    )

    sandboxed = {
        "transport": {"adapter": "openshell", "config": {"template": "agents"}},
        "credentials": "openshell",
    }
    assert OPENCODE["secrets"][0]["provider"] == "abi-opencode-anthropic"
    for env, provider in (
        ("ANTHROPIC_API_KEY", "abi-opencode"),  # three vendors' hosts
        ("OPENAI_API_KEY", "abi-claude-code"),  # its credential is another variable
    ):
        slot = {"name": "model_key", "env": env, "provider": provider}
        with pytest.raises(ValueError, match="must have one credential"):
            AgentSessionServiceConfiguration(
                **sandboxed, programs=[{**OPENCODE, "secrets": [slot]}]
            )


def test_a_slot_may_take_its_owners_login_and_its_provider_is_checked_too():
    """Claude Code's slot takes a Claude subscription login, whose provider
    (``abi-claude-code-subscription``) holds that one variable and reaches
    only the vendor's host. A login's provider is checked as a slot's."""
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
        CLAUDE_CODE,
    )
    from naas_abi_core.services.agent_session.LoginPorts import CLAUDE_CODE_TOKEN

    sandboxed = {
        "transport": {"adapter": "openshell", "config": {"template": "agents"}},
        "credentials": "openshell",
    }
    configuration = AgentSessionServiceConfiguration(
        **sandboxed,
        programs=[CLAUDE_CODE],
        profiles=[
            {
                "id": "claude-code",
                "program": "claude-code",
                "model": "claude-sonnet-5",
                "secrets": {"model_key": "ANTHROPIC_API_KEY"},
            }
        ],
    )
    profile = configuration.catalog().resolve("claude-code", None)
    assert profile.logins == (
        (
            CLAUDE_CODE_TOKEN,
            "CLAUDE_CODE_OAUTH_TOKEN",
            "abi-claude-code-subscription",
            "ANTHROPIC_API_KEY",
        ),
    )
    [slot] = CLAUDE_CODE["secrets"]
    for env, provider, match in (
        ("CLAUDE_CODE_OAUTH_TOKEN", "abi-mcp", "not an OpenShell provider profile"),
        ("CLAUDE_CODE_OAUTH_TOKEN", "abi-claude-code", "must have one credential"),
        ("OTHER_TOKEN", "abi-claude-code-subscription", "must have one credential"),
    ):
        source = {"kind": CLAUDE_CODE_TOKEN, "env": env, "provider": provider}
        program = {**CLAUDE_CODE, "secrets": [{**slot, "logins": [source]}]}
        with pytest.raises(ValueError, match=match):
            AgentSessionServiceConfiguration(**sandboxed, programs=[program])


def test_a_login_source_names_a_known_kind_once_and_its_own_variable():
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
        CLAUDE_CODE,
    )

    [slot] = CLAUDE_CODE["secrets"]
    [source] = slot["logins"]
    for logins in (
        [{**source, "kind": "no_such_kind"}],
        [source, source],
        [{**source, "env": "ANTHROPIC_API_KEY"}],  # the slot's own variable
    ):
        program = {**CLAUDE_CODE, "secrets": [{**slot, "logins": logins}]}
        with pytest.raises(ValueError):
            AgentSessionServiceConfiguration(
                transport={"adapter": "in_memory"}, programs=[program]
            )


def test_sandbox_policies_take_the_coding_environment_writer_by_default(tmp_path):
    from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreDocumentAdapter import (
        SandboxPolicyStoreDocumentAdapter,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterCodingEnvironmentAdapter import (
        SandboxPolicyWriterCodingEnvironmentAdapter,
    )

    service = AgentSessionServiceConfiguration(
        transport={"adapter": "in_memory", "config": {"state_root": str(tmp_path)}},
    ).load()
    assert isinstance(service.policy_ops.store, SandboxPolicyStoreDocumentAdapter)
    assert isinstance(
        service.policy_ops.writer, SandboxPolicyWriterCodingEnvironmentAdapter
    )
    assert service.policy_ops.max_write_attempts == 3
    assert service.sandbox_policy_reconcile_seconds == 300
    assert service.policy_ops.write_workers == 8
    assert service.policy_ops.apply_seconds == 5.0
    from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestInboxAdapters import (
        AccessRequestInboxNotificationAdapter,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestStoreDocumentAdapter import (
        AccessRequestStoreDocumentAdapter,
    )

    assert isinstance(service.access_ops.store, AccessRequestStoreDocumentAdapter)
    assert isinstance(service.access_ops.inbox, AccessRequestInboxNotificationAdapter)
    assert service.access_watchers.scan_seconds == 30.0
    assert service.access_watchers.poll_seconds == 5.0
    assert service.access_request_watchers is True
    # Not wired to a coding environment: no sandbox to write.
    assert service.policy_ops.writer.live_sandboxes(None) == []


@pytest.mark.parametrize("backend", ["none", "no_writer", "raises"])
def test_an_unwired_writer_warns_once_and_has_no_reconcile_job(tmp_path, backend):
    from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterCodingEnvironmentAdapter import (
        SandboxPolicyWriterCodingEnvironmentAdapter,
    )

    service = AgentSessionServiceConfiguration(
        store="in_memory",
        transport={"adapter": "in_memory", "config": {"state_root": str(tmp_path)}},
    ).load()
    writer = service.policy_ops.writer
    assert isinstance(writer, SandboxPolicyWriterCodingEnvironmentAdapter)
    # Before the wiring, the job list is the configured one.
    assert service.sandbox_policy_reconcile_interval() == 300
    services = MagicMock()
    services.coding_environment_available.return_value = backend != "none"
    if backend == "no_writer":
        services.coding_environment.sandbox_policy_writer.return_value = None
    if backend == "raises":
        services.coding_environment.sandbox_policy_writer.side_effect = RuntimeError
    warnings: list[str] = []
    from naas_abi_core import logger

    sink = logger.add(lambda m: warnings.append(str(m)), level="WARNING")
    try:
        writer.wire_services(services)
    finally:
        logger.remove(sink)
    assert [w for w in warnings if "stored but not enforced" in w]
    assert len(warnings) == 1
    assert writer.wired is False
    assert service.sandbox_policy_reconcile_interval() is None


def test_a_wired_writer_keeps_its_reconcile_job(tmp_path):
    from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterInMemoryAdapter import (
        SandboxPolicyWriterInMemoryAdapter,
    )

    service = AgentSessionServiceConfiguration(
        store="in_memory",
        transport={"adapter": "in_memory", "config": {"state_root": str(tmp_path)}},
    ).load()
    backend = SandboxPolicyWriterInMemoryAdapter()
    services = MagicMock()
    services.coding_environment.sandbox_policy_writer.return_value = backend
    service.policy_ops.writer.wire_services(services)
    assert service.policy_ops.writer.wired is True
    assert backend.source is service.policy_ops
    assert service.sandbox_policy_reconcile_interval() == 300


def test_sandbox_policy_settings(tmp_path):
    from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreInMemoryAdapter import (
        SandboxPolicyStoreInMemoryAdapter,
    )

    loaded = AgentSessionServiceConfiguration(
        store="in_memory",
        transport={"adapter": "in_memory", "config": {"state_root": str(tmp_path)}},
        sandbox_policy={
            "writer": "none",
            "max_write_attempts": 5,
            "write_workers": 2,
            "apply_seconds": 3.5,
            "access_request_scan_seconds": 60,
            "access_request_poll_seconds": 2,
        },
    ).load()
    assert isinstance(loaded.policy_ops.store, SandboxPolicyStoreInMemoryAdapter)
    assert loaded.policy_ops.max_write_attempts == 5
    assert loaded.policy_ops.write_workers == 2
    assert loaded.policy_ops.apply_seconds == 3.5
    assert loaded.sandbox_policy_reconcile_seconds is None  # no job
    assert loaded.access_watchers.scan_seconds == 60.0
    assert loaded.access_watchers.poll_seconds == 2.0
    assert loaded.access_request_watchers is False  # no writer: nothing to follow
    with pytest.raises(ValueError):
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"},
            sandbox_policy={"access_request_scan_seconds": 1},
        )
    with pytest.raises(ValueError):
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"},
            sandbox_policy={"access_request_poll_seconds": 0.5},
        )
    with pytest.raises(ValueError):
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"},
            sandbox_policy={"reconcile_seconds": 1},
        )
    with pytest.raises(ValueError):
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"}, sandbox_policy={"writer": "openshell"}
        )
    with pytest.raises(ValueError):  # not below the NATS deadline of a save
        AgentSessionServiceConfiguration(
            transport={"adapter": "in_memory"}, sandbox_policy={"apply_seconds": 10}
        )


def test_the_ocsf_receiver_is_off_unless_configured(tmp_path):
    transport = {"adapter": "in_memory", "config": {"state_root": str(tmp_path)}}
    assert (
        AgentSessionServiceConfiguration(transport=transport).load().sandbox_audit
        is None
    )
    service = AgentSessionServiceConfiguration(
        store="in_memory",
        transport=transport,
        ocsf_receiver={
            "token_secret": "OPENSHELL_OTLP_TOKEN",
            "path": "/collector/openshell/",
            "max_body_bytes": 1024 * 1024,
            "abi_identities": ["abi-operator"],
        },
    ).load()
    receiver = service.sandbox_audit
    assert receiver is not None
    assert receiver.logs_path == "/collector/openshell/v1/logs"
    assert receiver.max_body_bytes == 1024 * 1024
    assert receiver.settings.token_secret == "OPENSHELL_OTLP_TOKEN"
    # The receiver's marks share the policies' store; its sandboxes, their writer.
    assert receiver.abi_identities() == ("abi-operator",)


def test_the_ocsf_receiver_names_its_token_secret_and_a_path_outside_the_api():
    transport = {"adapter": "in_memory"}
    for bad in (
        {"token_secret": "Bearer a token value"},  # a value, not a name
        {"token_secret": "T", "path": "/api/otlp"},
        {"token_secret": "T", "path": "/idp/otlp"},
        {"token_secret": "T", "path": "otlp"},
        {"token_secret": "T", "path": "/a/../b"},
        {"token_secret": "T", "max_body_bytes": 10},
        {"path": "/otlp"},  # no secret
    ):
        with pytest.raises(ValueError):
            AgentSessionServiceConfiguration(transport=transport, ocsf_receiver=bad)


def test_the_ocsf_receiver_reads_its_token_from_the_secret_service(tmp_path):
    service = AgentSessionServiceConfiguration(
        store="in_memory",
        transport={"adapter": "in_memory", "config": {"state_root": str(tmp_path)}},
        ocsf_receiver={"token_secret": "OPENSHELL_OTLP_TOKEN"},
    ).load()
    services = MagicMock()
    services.secret_available.return_value = True
    services.secret.get.side_effect = lambda name: (
        "made-for-this-test" if name == "OPENSHELL_OTLP_TOKEN" else None
    )
    service.set_services(services)
    assert service.sandbox_audit is not None
    assert service.sandbox_audit.authorized("Bearer made-for-this-test")
    assert not service.sandbox_audit.authorized("Bearer other")


def test_the_reconcile_job_runs_every_configured_interval(tmp_path):
    from naas_abi_core.services.agent_session.AgentSessionJobs import (
        RECONCILE_JOB,
        AgentSessionJobs,
    )

    service = AgentSessionServiceConfiguration(
        store="in_memory",
        transport={"adapter": "in_memory", "config": {"state_root": str(tmp_path)}},
        sandbox_policy={"writer": "in_memory", "reconcile_seconds": 120},
    ).load()
    jobs = AgentSessionJobs(service, service.sandbox_policy_reconcile_seconds)
    (descriptor,) = jobs.jobs
    assert descriptor.name == RECONCILE_JOB
    assert [t.spec for t in descriptor.triggers] == ["120s"]
    context = MagicMock()
    assert jobs.reconcile(context) == {
        "checked": 0,
        "repaired": 0,
        "failed": 0,
        "backend_failed": 0,
    }
