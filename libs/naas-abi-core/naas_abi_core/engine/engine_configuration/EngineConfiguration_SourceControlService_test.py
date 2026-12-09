import pytest
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ServicesConfiguration,
)
from naas_abi_core.engine.engine_configuration.EngineConfiguration_SourceControlService import (
    SourceControlAdapterConfiguration,
    SourceControlAdapterGitHubConfiguration,
    SourceControlAdapterNATSConfiguration,
    SourceControlConfigurationError,
    SourceControlServiceConfiguration,
)
from naas_abi_core.engine.nats_test_tokens import TEST_SERVICE_KEY
from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    ForgejoAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.GitHubAdapter import (
    GitHubAdapter,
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


# Fake values only: never a real token or key.
_FAKE_TOKEN = "test-token-not-real-0123456789"
# The PEM armor is put together at run time, so no scanner takes this fake
# value for a key.
_ARMOR = "PRIVATE " + "KEY-----"
_FAKE_KEY = (
    f"-----BEGIN {_ARMOR}\n"
    "fake-private-key-line-one-0123456789\n"
    "fake-private-key-line-two-0123456789\n"
    f"-----END {_ARMOR}\n"
)
# A secret that YAML reads as a number when it is not quoted.
_FAKE_NUMBER = 12345678901234


def test_source_control_configuration_github_adapter_with_a_token():
    configuration = SourceControlServiceConfiguration(
        source_control_adapter=SourceControlAdapterConfiguration(
            adapter="github",
            config={"auth": "token", "token": _FAKE_TOKEN, "organization": "acme"},
        )
    )

    adapter = configuration.source_control_adapter.load()
    assert isinstance(adapter, GitHubAdapter)
    assert isinstance(configuration.load(), SourceControlService)
    assert _FAKE_TOKEN not in repr(adapter)


def test_source_control_configuration_github_adapter_as_an_app():
    configuration = SourceControlAdapterConfiguration(
        adapter="github",
        config={
            "api_url": "https://ghe.example.com/api/v3",
            "auth": "app",
            "app_id": 12345,
            "private_key": _FAKE_KEY,
            "installation_id": 678,
        },
    )

    adapter = configuration.load()
    assert isinstance(adapter, GitHubAdapter)
    assert "fake-private-key" not in repr(adapter)
    assert "fake-private-key" not in repr(
        SourceControlAdapterGitHubConfiguration.model_validate(configuration.config)
    )


@pytest.mark.parametrize(
    ("config", "reason"),
    [
        ({"auth": "app", "private_key": _FAKE_KEY}, "auth 'app' needs app_id"),
        ({"auth": "app", "app_id": "1"}, "auth 'app' needs private_key"),
        ({"auth": "token", "private_key": _FAKE_KEY}, "auth 'token' needs token"),
        ({"auth": "oauth", "token": _FAKE_TOKEN}, "Input should be 'app' or 'token'"),
        (
            {
                "auth": "token",
                "token": _FAKE_TOKEN,
                "api_url": "http://ghe.example.com",
            },
            "api_url must be an https URL",
        ),
        ({"auth": "token", "token": _FAKE_TOKEN, "unknown": "x"}, "Extra inputs"),
        ({"auth": "token", "token": _FAKE_NUMBER}, "token: Input should be a valid"),
        (
            {"auth": "app", "app_id": "1", "private_key": _FAKE_NUMBER},
            "private_key: Input should be a valid",
        ),
    ],
)
def test_source_control_configuration_github_refuses_a_wrong_config(config, reason):
    """Refused with a clear reason, and no error text holds the key or the
    token, however deep the config sits in the engine's."""
    with pytest.raises(Exception) as caught:
        ServicesConfiguration.model_validate(
            {
                "source_control": {
                    "source_control_adapter": {"adapter": "github", "config": config}
                }
            }
        )
    assert isinstance(caught.value, SourceControlConfigurationError)
    text = str(caught.value)
    assert reason in text
    assert _FAKE_TOKEN not in text
    assert str(_FAKE_NUMBER)[:10] not in text
    assert all(line not in text for line in _FAKE_KEY.splitlines() if "fake" in line)
    # pydantic cuts a long input in the middle: no part of a secret either.
    for secret in (_FAKE_TOKEN, "fake-private-key-line-two-0123456789"):
        assert not any(secret[i : i + 10] in text for i in range(len(secret) - 10))


@pytest.mark.parametrize(
    "config",
    [
        {"auth": "token", "token": _FAKE_TOKEN},
        {"auth": "app", "app_id": "1", "private_key": _FAKE_KEY},
    ],
)
def test_source_control_configuration_github_secrets_never_in_a_repr(config):
    adapter_configuration = SourceControlAdapterConfiguration(
        adapter="github", config=config
    )
    service_configuration = SourceControlServiceConfiguration(
        source_control_adapter=adapter_configuration
    )

    for text in (repr(adapter_configuration), repr(service_configuration)):
        assert "github" in text
        assert _FAKE_TOKEN not in text
        assert "fake-private-key" not in text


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
        (
            {"token": _GITLAB_TOKEN, "api_url": "http://gitlab.example.com/api/v4"},
            "api_url: Value error, api_url must be an https URL",
        ),
        ({"token": _GITLAB_TOKEN, "bogus": 1}, "bogus: Extra inputs are not permitted"),
        ({"token": "   "}, "token"),
        ({"token": _GITLAB_TOKEN, "timeout": 0}, "timeout"),
    ],
)
def test_source_control_configuration_gitlab_refuses_a_wrong_config_without_its_token(
    config, problem
):
    with pytest.raises(SourceControlConfigurationError) as caught:
        SourceControlServiceConfiguration.model_validate(
            {"source_control_adapter": {"adapter": "gitlab", "config": config}}
        )
    assert "'gitlab' adapter" in str(caught.value)
    assert problem in str(caught.value)
    assert _GITLAB_TOKEN not in str(caught.value)
