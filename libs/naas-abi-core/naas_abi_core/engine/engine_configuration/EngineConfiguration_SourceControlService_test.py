import pytest
from naas_abi_core.engine.engine_configuration.EngineConfiguration_SourceControlService import (
    SourceControlAdapterConfiguration,
    SourceControlAdapterNATSConfiguration,
    SourceControlServiceConfiguration,
)
from naas_abi_core.engine.nats_test_tokens import TEST_SERVICE_KEY
from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    ForgejoAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
    LocalGitAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
    SourceControlSecondaryAdapterNATSClient,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    ISourceControlAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)


def test_source_control_configuration_forgejo_adapter():
    configuration = SourceControlServiceConfiguration(
        source_control_adapter=SourceControlAdapterConfiguration(
            adapter="forgejo",
            config={
                "base_url": "https://forge.example.com",
                "admin_token": "admin-token",
            },
        )
    )

    adapter = configuration.source_control_adapter.load()
    assert isinstance(adapter, ForgejoAdapter)
    assert isinstance(configuration.load(), SourceControlService)


def test_source_control_configuration_in_memory_adapter():
    configuration = SourceControlServiceConfiguration(
        source_control_adapter=SourceControlAdapterConfiguration(
            adapter="in_memory",
            config={},
        )
    )

    adapter = configuration.source_control_adapter.load()
    assert isinstance(adapter, InMemoryAdapter)
    assert isinstance(configuration.load(), SourceControlService)


def test_source_control_configuration_local_git_adapter(tmp_path):
    configuration = SourceControlServiceConfiguration(
        source_control_adapter=SourceControlAdapterConfiguration(
            adapter="local_git",
            config={"repos_root": str(tmp_path / "git")},
        )
    )

    adapter = configuration.source_control_adapter.load()
    assert isinstance(adapter, LocalGitAdapter)
    assert isinstance(configuration.load(), SourceControlService)


def test_source_control_configuration_forgejo_requires_admin_token():
    with pytest.raises(Exception):
        SourceControlAdapterConfiguration(
            adapter="forgejo",
            config={
                "base_url": "https://forge.example.com",
            },
        )


def test_source_control_configuration_nats_rpc_is_lazy():
    """Loading the "nats_rpc" adapter must construct the client without any
    network I/O -- SourceControlSecondaryAdapterNATSClient connects lazily on
    first use, so this must succeed with no live NATS server."""
    configuration = SourceControlServiceConfiguration(
        source_control_adapter=SourceControlAdapterConfiguration(
            adapter="nats_rpc",
            config={
                "nats_url": "nats://127.0.0.1:4222",
                "service_key": TEST_SERVICE_KEY,
            },
        )
    )

    adapter = configuration.source_control_adapter.load()
    assert isinstance(adapter, ISourceControlAdapter)
    assert isinstance(adapter, SourceControlSecondaryAdapterNATSClient)
    assert isinstance(configuration.load(), SourceControlService)


def test_source_control_configuration_nats_rpc_requires_a_service_key():
    with pytest.raises(Exception):
        SourceControlAdapterConfiguration(
            adapter="nats_rpc",
            config={"nats_url": "nats://127.0.0.1:4222"},
        )


def test_source_control_adapter_nats_configuration_rejects_unknown_fields():
    with pytest.raises(Exception):
        SourceControlAdapterNATSConfiguration(unknown_field="x")


# Fake values only.
_GITLAB_TOKEN = "fake-gitlab-token-0003"


def test_source_control_configuration_gitlab_adapter():
    from naas_abi_core.services.source_control.adapters.secondary.GitLabAdapter import (
        GitLabAdapter,
    )

    configuration = SourceControlServiceConfiguration(
        source_control_adapter=SourceControlAdapterConfiguration(
            adapter="gitlab",
            config={
                "api_url": "https://gitlab.example.com/api/v4",
                "token": _GITLAB_TOKEN,
                "group": "grp",
                "repo_tokens": True,
                "timeout": 10,
            },
        )
    )

    adapter = configuration.source_control_adapter.load()
    assert isinstance(adapter, GitLabAdapter)
    assert _GITLAB_TOKEN not in repr(adapter)
    assert _GITLAB_TOKEN not in repr(configuration)
    assert isinstance(configuration.load(), SourceControlService)
    assert configuration.source_control_adapter.local_storage() is None


def test_source_control_configuration_gitlab_defaults_to_gitlab_com():
    configuration = SourceControlAdapterConfiguration(
        adapter="gitlab", config={"token": _GITLAB_TOKEN}
    )
    adapter = configuration.load()
    assert "https://gitlab.com/api/v4" in repr(adapter)


@pytest.mark.parametrize(
    ("config", "problem"),
    [
        ({"api_url": "https://gitlab.example.com/api/v4"}, "token: Field required"),
        ({"token": _GITLAB_TOKEN, "api_url": "gitlab.example.com"}, "api_url"),
        ({"token": _GITLAB_TOKEN, "bogus": 1}, "bogus: Extra inputs are not permitted"),
        ({"token": "   "}, "token"),
        ({"token": _GITLAB_TOKEN, "timeout": 0}, "timeout"),
    ],
)
def test_source_control_configuration_gitlab_refuses_a_wrong_config_without_its_token(
    config, problem
):
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_SourceControlService import (
        SourceControlConfigurationError,
    )

    with pytest.raises(SourceControlConfigurationError) as caught:
        SourceControlServiceConfiguration.model_validate(
            {"source_control_adapter": {"adapter": "gitlab", "config": config}}
        )
    assert "'gitlab' adapter" in str(caught.value)
    assert problem in str(caught.value)
    assert _GITLAB_TOKEN not in str(caught.value)
