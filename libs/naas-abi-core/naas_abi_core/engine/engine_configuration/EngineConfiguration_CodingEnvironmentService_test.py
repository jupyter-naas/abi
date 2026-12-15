import pytest
from naas_abi_core.engine.engine_configuration.EngineConfiguration_CodingEnvironmentService import (
    CodingEnvironmentAdapterConfiguration,
    CodingEnvironmentServiceConfiguration,
)
from naas_abi_core.engine.nats_test_tokens import TEST_SERVICE_KEY
from naas_abi_core.services.coding_environment.adapters.secondary.CoderAdapter import (
    CoderAdapter,
)
from naas_abi_core.services.coding_environment.adapters.secondary.CodeServerComposeAdapter import (
    CodeServerComposeAdapter,
)
from naas_abi_core.services.coding_environment.adapters.secondary.CodingEnvironmentSecondaryAdapterNATSClient import (
    CodingEnvironmentSecondaryAdapterNATSClient,
)
from naas_abi_core.services.coding_environment.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.coding_environment.adapters.secondary.LocalDirectoryAdapter import (
    LocalDirectoryAdapter,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    ICodingEnvironmentAdapter,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
    CodingEnvironmentService,
)


def test_coding_environment_configuration_coder_adapter():
    configuration = CodingEnvironmentServiceConfiguration(
        coding_environment_adapter=CodingEnvironmentAdapterConfiguration(
            adapter="coder",
            config={
                "access_url": "https://coder.example.com",
                "wildcard_access_url": "*.coder.example.com",
                "admin_token": "admin-token",
                "workspace_autostop_ms": 1_800_000,
            },
        )
    )

    adapter = configuration.coding_environment_adapter.load()
    assert isinstance(adapter, CoderAdapter)
    assert isinstance(configuration.load(), CodingEnvironmentService)


def test_coding_environment_configuration_in_memory_adapter():
    configuration = CodingEnvironmentServiceConfiguration(
        coding_environment_adapter=CodingEnvironmentAdapterConfiguration(
            adapter="in_memory",
            config={},
        )
    )

    adapter = configuration.coding_environment_adapter.load()
    assert isinstance(adapter, InMemoryAdapter)
    assert isinstance(configuration.load(), CodingEnvironmentService)


def test_coding_environment_configuration_code_server_adapter():
    configuration = CodingEnvironmentServiceConfiguration(
        coding_environment_adapter=CodingEnvironmentAdapterConfiguration(
            adapter="code_server",
            config={"url": "https://code-server.example.com"},
        )
    )

    adapter = configuration.coding_environment_adapter.load()
    assert isinstance(adapter, CodeServerComposeAdapter)
    assert isinstance(configuration.load(), CodingEnvironmentService)


def test_the_local_directory_adapter_keeps_to_single_user_development(tmp_path):
    """Workspaces on the engine host are turned on explicitly, never by default."""
    for config in (
        {"workspaces_root": str(tmp_path / "workspaces")},
        {
            "workspaces_root": str(tmp_path / "workspaces"),
            "single_user_development": False,
        },
    ):
        with pytest.raises(ValueError, match="single-user development"):
            CodingEnvironmentAdapterConfiguration(
                adapter="local_directory", config=config
            )
    with pytest.raises(ValueError, match="single-user development"):
        LocalDirectoryAdapter(workspaces_root=str(tmp_path / "workspaces"))


def test_coding_environment_configuration_local_directory_adapter(tmp_path):
    configuration = CodingEnvironmentServiceConfiguration(
        coding_environment_adapter=CodingEnvironmentAdapterConfiguration(
            adapter="local_directory",
            config={
                "workspaces_root": str(tmp_path / "workspaces"),
                "single_user_development": True,
            },
        )
    )

    adapter = configuration.coding_environment_adapter.load()
    assert isinstance(adapter, LocalDirectoryAdapter)
    assert isinstance(configuration.load(), CodingEnvironmentService)


def test_the_local_directory_adapter_accepts_and_ignores_the_retired_harness_keys(
    tmp_path,
):
    """Deployments still set the harness's keys: they parse, reach no adapter,
    and each is named in one warning per process."""
    from naas_abi_core import logger
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_CodingEnvironmentService import (
        RETIRED_LOCAL_DIRECTORY_KEYS,
    )
    from naas_abi_core.engine.engine_configuration.utils.RetiredKeys import (
        reset_retired_key_warnings,
    )

    retired = {
        "harness": "opencode",
        "harness_port_start": 18200,
        "harness_port_end": 18300,
        "opencode_bin": "opencode",
        "opencode_model": "openai/gpt-5.4",
        "opencode_startup_timeout": 30,
    }
    assert set(retired) == set(RETIRED_LOCAL_DIRECTORY_KEYS)
    reset_retired_key_warnings()
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    try:
        loaded = []
        for _ in range(2):
            configuration = CodingEnvironmentAdapterConfiguration(
                adapter="local_directory",
                config={
                    "workspaces_root": str(tmp_path / "workspaces"),
                    "single_user_development": True,
                    **retired,
                },
            )
            assert not set(retired) & set(configuration.config or {})
            loaded.append(configuration.load())
    finally:
        logger.remove(sink)
        reset_retired_key_warnings()

    assert all(isinstance(adapter, LocalDirectoryAdapter) for adapter in loaded)
    for key in retired:
        named = [m for m in messages if f".config.{key} " in m]
        assert len(named) == 1, key
        assert "does nothing" in named[0]
    # The adapter itself takes none of them.
    with pytest.raises(TypeError):
        LocalDirectoryAdapter(
            workspaces_root=str(tmp_path / "workspaces"),
            single_user_development=True,
            harness="opencode",
        )


def test_coding_environment_configuration_nats_rpc_adapter_is_lazy():
    """Loading the "nats_rpc" adapter must construct the client without any
    network I/O -- CodingEnvironmentSecondaryAdapterNATSClient connects
    lazily on first use, so this must succeed with no live NATS server."""
    configuration = CodingEnvironmentServiceConfiguration(
        coding_environment_adapter=CodingEnvironmentAdapterConfiguration(
            adapter="nats_rpc",
            config={
                "nats_url": "nats://127.0.0.1:4222",
                "service_key": TEST_SERVICE_KEY,
            },
        )
    )

    adapter = configuration.coding_environment_adapter.load()
    assert isinstance(adapter, ICodingEnvironmentAdapter)
    assert isinstance(adapter, CodingEnvironmentSecondaryAdapterNATSClient)
    assert isinstance(configuration.load(), CodingEnvironmentService)


def test_coding_environment_configuration_coder_requires_admin_token():
    with pytest.raises(Exception):
        CodingEnvironmentAdapterConfiguration(
            adapter="coder",
            config={
                "access_url": "https://coder.example.com",
                "wildcard_access_url": "*.coder.example.com",
            },
        )


_OPENSHELL = {
    "gateway": "openshell-gateway:17670",
    "ca_cert_secret": "OPENSHELL_CA_CERT",
    "client_cert_secret": "OPENSHELL_CLIENT_CERT",
    "client_key_secret": "OPENSHELL_CLIENT_KEY",
    "templates": [
        {"id": "agents", "image": "registry.example.com/agents@sha256:" + "a" * 64}
    ],
    "git_url": "https://forge.example.com",
    "egress": [{"host": "pypi.org", "binaries": ["/usr/bin/python3"]}],
}


def test_coding_environment_configuration_openshell_adapter():
    from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
        OpenShellAdapter,
    )

    configuration = CodingEnvironmentServiceConfiguration(
        coding_environment_adapter=CodingEnvironmentAdapterConfiguration(
            adapter="openshell", config=dict(_OPENSHELL)
        )
    )
    adapter = configuration.coding_environment_adapter.load()
    assert isinstance(adapter, OpenShellAdapter)
    assert [t.id for t in adapter.list_templates()] == ["agents"]


@pytest.mark.parametrize(
    "change",
    [
        {
            "templates": [
                {"id": "agents", "image": "registry.example.com/agents:latest"}
            ]
        },
        {"ca_cert_secret": "-----BEGIN CERTIFICATE-----\nMIIB\n"},
        {
            "forges": {
                "gitlab": {"git_url": "https://gitlab.com", "token_secret": "a b"}
            }
        },
        {"forges": {"gitlab": {"token_secret": "GITLAB_BOT"}}},
    ],
    ids=[
        "image-without-digest",
        "pem-in-the-configuration",
        "forge-token-not-a-key",
        "forge-without-git-url",
    ],
)
def test_coding_environment_configuration_openshell_refuses(change):
    with pytest.raises(ValueError):
        CodingEnvironmentAdapterConfiguration(
            adapter="openshell", config={**_OPENSHELL, **change}
        )


def test_the_openshell_adapter_takes_the_platform_blocks():
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        HostPattern,
    )

    configuration = CodingEnvironmentServiceConfiguration(
        coding_environment_adapter=CodingEnvironmentAdapterConfiguration(
            adapter="openshell",
            config={
                **_OPENSHELL,
                "blocked": [
                    {"host": "host.openshell.internal"},
                    {"host": "localhost", "port": 5432},
                ],
            },
        )
    )
    adapter = configuration.coding_environment_adapter.load()
    assert adapter.policy_base().blocked == (
        HostPattern("host.openshell.internal"),
        HostPattern("localhost", 5432),
    )


def test_a_platform_block_takes_a_host_and_a_port_only():
    with pytest.raises(ValueError):
        CodingEnvironmentAdapterConfiguration(
            adapter="openshell",
            config={
                **_OPENSHELL,
                "blocked": [{"host": "localhost", "binaries": ["/usr/bin/curl"]}],
            },
        )


def test_the_openshell_adapter_takes_the_named_forges():
    configuration = CodingEnvironmentServiceConfiguration(
        coding_environment_adapter=CodingEnvironmentAdapterConfiguration(
            adapter="openshell",
            config={
                **_OPENSHELL,
                "forges": {
                    "github": {"git_url": "https://github.com"},
                    "gitlab": {
                        "git_url": "https://gitlab.com",
                        "token_secret": "GITLAB_BOT_TOKEN",
                    },
                },
            },
        )
    )
    adapter = configuration.coding_environment_adapter.load()
    assert adapter.git_forges() == ("github", "gitlab")
    assert adapter.forge_token_secret("gitlab") == "GITLAB_BOT_TOKEN"
    assert adapter.forge_token_secret("github") is None
