from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from naas_abi_core.engine.engine_configuration.EngineConfiguration import GlobalConfig
from naas_abi_core.module.Module import BaseModule
from naas_abi_core.services.model_registry.ModelRegistryPort import (
    DefaultModelNotResolvedError,
)
from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)
from pydantic import ValidationError

from naas_abi import ABIModule, NexusConfig


def test_nexus_config_rejects_legacy_cors_origins_str() -> None:
    with pytest.raises(ValidationError):
        NexusConfig(cors_origins_str="https://nexus.example.com")


def test_nexus_config_rejects_legacy_cors_origins() -> None:
    with pytest.raises(ValidationError):
        NexusConfig(cors_origins='["https://nexus.example.com"]')


def test_a_slides_template_source_survives_the_trip_into_nexus_settings() -> None:
    """The stanza in config.yaml has to arrive at the slides resolver.

    NexusConfig is model_dump'd into the Nexus Settings, and both forbid extra
    keys, so a field declared on one side and not the other fails the boot on
    a config file that reads as correct. Walking the actual route is the only
    way to catch that; asserting the field exists on either model would not.
    """
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    dumped = NexusConfig(
        slides_template_sources=[{"namespace": "acme", "path": "src/acme/templates"}]
    ).model_dump(exclude_none=True)

    settings = Settings(**dumped)

    (source,) = settings.slides_template_sources
    assert source.namespace == "acme"
    assert source.path == "src/acme/templates"


def test_the_level_features_survive_the_trip_into_nexus_settings() -> None:
    """feature_flags.level_features in config.yaml reaches the level policies
    (services/iam/levels.py), through NexusConfig and the Nexus Settings; left
    unset, the Settings keep their default (every level its default features)."""
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    dumped = NexusConfig(
        feature_flags={
            "level_features": {"viewer": ["apps"], "member": ["apps", "chat"]}
        }
    ).model_dump(exclude_none=True)

    settings = Settings(**dumped)

    assert settings.feature_flags.level_features == {
        "viewer": ["apps"],
        "member": ["apps", "chat"],
    }
    assert (
        Settings(
            **NexusConfig().model_dump(exclude_none=True)
        ).feature_flags.level_features
        == {}
    )


def test_documents_picker_overrides_survive_the_trip_into_nexus_settings() -> None:
    """Default and hidden ids in config.yaml have to reach the Documents API.

    Same dump-into-Settings path as the extra sources. A field on only one
    of the two models would boot, then silently keep ABI's own seed as the
    New Document default.
    """
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    dumped = NexusConfig(
        documents_template_sources=[
            {"namespace": "acme", "path": "src/acme/templates"}
        ],
        documents_default_template_id="acme/house-v1",
        documents_hidden_template_ids=["abi/article-light-v1"],
    ).model_dump(exclude_none=True)

    settings = Settings(**dumped)

    (source,) = settings.documents_template_sources
    assert source.namespace == "acme"
    assert settings.documents_default_template_id == "acme/house-v1"
    assert settings.documents_hidden_template_ids == ["abi/article-light-v1"]


def test_a_seeded_users_profile_fields_survive_the_trip_into_nexus_settings() -> None:
    """A user in config.yaml can set a company and a job title.

    They were `company`/`role` here and `organization`/`job_title` in the
    Nexus Settings; each refused the other's names, so the API did not start.
    """
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    dumped = NexusConfig(
        users=[
            {
                "email": "demo@example.com",
                "name": "Demo",
                "organization": "Acme",
                "job_title": "Key Account Manager",
            }
        ]
    ).model_dump(exclude_none=True)

    (user,) = Settings(**dumped).users
    assert user.organization == "Acme"
    assert user.job_title == "Key Account Manager"


def test_a_slides_template_source_cannot_claim_the_abi_namespace() -> None:
    """Refused on the boot, before a picker can serve the wrong deck.

    The reserved name is checked once, in the Nexus Settings, rather than in
    both models. NexusConfig mirrors the shape of config.yaml and Settings
    owns what the values may be, so a second copy here would be a second
    place for the reserved name to drift out of step.
    """
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    dumped = NexusConfig(
        slides_template_sources=[{"namespace": "abi", "path": "src/x/templates"}]
    ).model_dump(exclude_none=True)

    with pytest.raises(ValidationError, match="reserved"):
        Settings(**dumped)


@pytest.fixture
def _restore_module_instance() -> Iterator[None]:
    """Constructing a module registers it as the process-wide instance.

    ``configured_slides_model`` reads ``ABIModule.get_instance()``, so a test
    module left registered would hand its own throwaway configuration to every
    later test in the process.
    """
    previous = BaseModule._instances.get(ABIModule)
    try:
        yield
    finally:
        if previous is None:
            BaseModule._instances.pop(ABIModule, None)
        else:
            BaseModule._instances[ABIModule] = previous


def _default_module(registry: ModelRegistryService) -> ABIModule:
    engine = SimpleNamespace(
        services=SimpleNamespace(
            model_registry=registry,
            model_registry_available=lambda: True,
        )
    )
    return ABIModule(
        engine,  # type: ignore[arg-type]
        ABIModule.Configuration(global_config=GlobalConfig(ai_mode="cloud")),
    )


def _module(registry: ModelRegistryService, slides_model: str) -> ABIModule:
    engine = SimpleNamespace(
        services=SimpleNamespace(
            model_registry=registry,
            model_registry_available=lambda: True,
        )
    )
    return ABIModule(
        engine,  # type: ignore[arg-type]
        ABIModule.Configuration(
            global_config=GlobalConfig(ai_mode="cloud"),
            abi_slides_agent_model=slides_model,
        ),
    )


def test_boot_refuses_an_unregistered_slides_model(
    _restore_module_instance: None,
) -> None:
    """A slides model that does not resolve must stop the API starting.

    Slides no longer honour the model the client selected, so this one id is
    the only model any slides turn can run on. Left to fail at request time it
    fails on the twentieth deck, in front of a user, with the same absence of a
    log line that made the previous model bug cost a session.
    """
    module = _module(ModelRegistryService(), "anthropic/claude-sonnet-5-typo")

    with pytest.raises(DefaultModelNotResolvedError, match="claude-sonnet-5-typo"):
        module.on_initialized()


def test_boot_ships_no_slides_model_of_its_own(
    _restore_module_instance: None,
) -> None:
    """A bare ABI must not fail the check on ABI's own default.

    The default was anthropic/claude-sonnet-5, and the only module that
    registers that canonical id ships with a downstream application, not with
    ABI. So the shipped configuration could not satisfy the shipped check:
    every ABI boot without that application on the path raised against an
    empty registry, naming a setting nobody had edited. The registry here is
    empty on purpose, which is exactly the state an ABI checkout with no model
    modules enabled boots in.
    """
    _default_module(ModelRegistryService()).on_initialized()


def test_boot_keeps_a_configured_and_registered_slides_model(
    _restore_module_instance: None,
) -> None:
    """Naming a slides model still routes slides onto it.

    The optional default is only safe if the configured path is untouched.
    The install that found this sets abi_slides_agent_model while its general
    agent model is a free Gemma, so a fallback silently winning there would
    put every deck back on the model that produced template filler.
    """
    from langchain_openai import ChatOpenAI
    from naas_abi_core.models.Model import ChatModel

    from naas_abi.agents.slides import resolve_slides_llm_model

    registry = ModelRegistryService()
    registry.register(
        "anthropic/claude-sonnet-5",
        ChatModel(
            model_id="anthropic/claude-sonnet-5",
            provider="openrouter",
            model=ChatOpenAI(model="anthropic/claude-sonnet-5", api_key="sk-or-test"),  # type: ignore[arg-type]
        ),
    )
    module = _module(registry, "anthropic/claude-sonnet-5")
    module.on_initialized()

    assert resolve_slides_llm_model("gpt-4.1-mini") == "anthropic/claude-sonnet-5"


def test_nexus_settings_take_secret_key_and_environment_from_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unset yaml fields must not shadow SECRET_KEY / ENVIRONMENT from the env.

    Passing NexusConfig's defaults as init kwargs used to beat the env, so every
    deployment signed JWTs with the public default key.
    """
    from naas_abi import nexus_settings_kwargs
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    monkeypatch.setenv("SECRET_KEY", "k" * 64)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("NEXUS_ENV", "production")

    settings = Settings(**nexus_settings_kwargs(NexusConfig()))

    assert settings.secret_key == "k" * 64
    assert settings.environment == "production"
    assert settings.rate_limit_enabled is True


def test_nexus_settings_explicit_yaml_secret_key_wins_over_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from naas_abi import nexus_settings_kwargs
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    monkeypatch.setenv("SECRET_KEY", "k" * 64)

    settings = Settings(**nexus_settings_kwargs(NexusConfig(secret_key="y" * 64)))

    assert settings.secret_key == "y" * 64


def test_rate_limiting_stays_on_in_local_development() -> None:
    """Brute-force protection must not depend on setting ENVIRONMENT/NEXUS_ENV."""
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    settings = Settings(environment="development", nexus_env="local")

    assert settings.rate_limit_enabled is True


def test_usage_limits_set_in_nexus_config_reach_the_api_settings() -> None:
    """``nexus_config.usage_limits`` (#904, C10): what a deployment sets is what the
    API enforces, and a typo in a limit's name is refused, not ignored."""
    from naas_abi import nexus_settings_kwargs
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    config = NexusConfig.model_validate(
        {
            "usage_limits": {
                "model_turns_per_user": {"requests": 5, "window_seconds": 60},
                "speech_models": ["openai/gpt-4o-mini-tts"],
            }
        }
    )
    settings = Settings(**nexus_settings_kwargs(config))

    assert settings.usage_limits.model_turns_per_user.requests == 5
    assert settings.usage_limits.speech_models == ["openai/gpt-4o-mini-tts"]
    assert settings.usage_limits.model_turns_per_workspace.requests == 600
    with pytest.raises(ValueError):
        NexusConfig.model_validate({"usage_limits": {"model_turn_per_user": {}}})


def test_nexus_urls_follow_the_environment_unless_yaml_sets_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`abi dev up` binds each worktree's own ports and says so through
    API_URL / FRONTEND_URL; the sign-in redirect URI is built from api_url."""
    from naas_abi import nexus_settings_kwargs
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    monkeypatch.setenv("API_URL", "http://localhost:10088")
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:12209")

    settings = Settings(**nexus_settings_kwargs(NexusConfig()))
    assert settings.api_url == "http://localhost:10088"
    assert settings.frontend_url == "http://localhost:12209"

    configured = Settings(
        **nexus_settings_kwargs(NexusConfig(api_url="https://abi.example"))
    )
    assert configured.api_url == "https://abi.example"


def test_a_nexus_config_without_the_deployment_key_loads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nexus does not read or accept the old shared deployment key: its config
    has no field for it, and the variable left in the environment changes
    nothing. The name is spelled in two parts: nothing reads it now."""
    from naas_abi import nexus_settings_kwargs
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    monkeypatch.setenv("ABI_API" + "_KEY", "deployment-key")

    config = NexusConfig.model_validate({"abi_api_url": "http://localhost:9879"})
    settings = Settings(**nexus_settings_kwargs(config))

    field = "abi_api" + "_key"
    assert field not in NexusConfig.model_fields
    assert field not in Settings.model_fields
    assert field not in nexus_settings_kwargs(config)
    assert "deployment-key" not in settings.model_dump_json()


def test_a_nexus_config_that_still_sets_the_deployment_key_loads_and_ignores_it() -> (
    None
):
    """A project config written before the key was removed still loads: the
    setting is dropped with one warning that names it, never its value. An
    empty value (old templates) is dropped without a word."""
    from naas_abi_core import logger

    from naas_abi import nexus_settings_kwargs

    field = "abi_api" + "_key"
    said: list[str] = []
    sink = logger.add(lambda message: said.append(str(message)), level="WARNING")
    try:
        config = NexusConfig.model_validate({field: "old-deployment-key"})
        for empty in ("", "  ", None):
            quiet = NexusConfig.model_validate({field: empty})
            assert field not in nexus_settings_kwargs(quiet)
    finally:
        logger.remove(sink)
    assert field not in nexus_settings_kwargs(config)
    warnings = [line for line in said if field in line]
    assert len(warnings) == 1, said
    assert "ignored" in warnings[0]
    assert not any("old-deployment-key" in line for line in said)


def test_pages_sso_settings_follow_the_environment_unless_yaml_sets_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review of #911: NexusConfig's empty default list shadowed
    PAGES_SSO_PORTALS, so the portals could never come from the environment."""
    from naas_abi import nexus_settings_kwargs
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    monkeypatch.setenv(
        "PAGES_SSO_PORTALS",
        '[{"organization": "acme", "hostnames": ["portal.acme.example"]}]',
    )
    monkeypatch.setenv("PAGES_SSO_SIGNING_KEY", "pem-from-env")

    settings = Settings(**nexus_settings_kwargs(NexusConfig()))
    assert [p.hostnames for p in settings.pages_sso_portals] == [
        ["portal.acme.example"]
    ]
    assert settings.pages_sso_signing_key == "pem-from-env"

    configured = Settings(
        **nexus_settings_kwargs(
            NexusConfig(
                pages_sso_portals=[{"organization": "beta", "hostnames": ["b.example"]}]
            )
        )
    )
    assert [p.organization for p in configured.pages_sso_portals] == ["beta"]


def test_the_retired_pages_sso_secrets_load_and_are_ignored() -> None:
    """``pages_sso_secret`` (every portal's) and ``pages_sso_secrets`` (one per
    app) were HMAC secrets a portal held; Nexus signs with ES256 now. A project
    that still sets them loads (``NexusConfig`` forbids unknown keys), nothing
    signs with them, and the warning names no value."""
    from naas_abi_core import logger

    from naas_abi import nexus_settings_kwargs

    said: list[str] = []
    sink = logger.add(lambda message: said.append(str(message)), level="WARNING")
    try:
        config = NexusConfig.model_validate(
            {
                "pages_sso_secret": "old-shared",
                "pages_sso_secrets": {"acme.portal:site": "old-per-app"},
            }
        )
    finally:
        logger.remove(sink)
    kwargs = nexus_settings_kwargs(config)
    assert "pages_sso_secret" not in kwargs and "pages_sso_secrets" not in kwargs
    assert not hasattr(config, "pages_sso_secrets")
    assert any(
        "pages_sso_secret and pages_sso_secrets are ignored" in line
        and "pages_sso_signing_key" in line
        for line in said
    ), said
    assert not any("old-shared" in line or "old-per-app" in line for line in said)


def test_an_empty_retired_secret_left_by_an_old_template_loads_silently() -> None:
    from naas_abi_core import logger

    from naas_abi import nexus_settings_kwargs

    said: list[str] = []
    sink = logger.add(lambda message: said.append(str(message)), level="WARNING")
    try:
        for empty in (
            {"pages_sso_secret": ""},
            {"pages_sso_secret": "  "},
            {"pages_sso_secret": None},
            {"pages_sso_secrets": {}},
            {"pages_sso_secrets": {"acme.portal:x": " "}},
        ):
            config = NexusConfig.model_validate(empty)
            kwargs = nexus_settings_kwargs(config)
            assert (
                "pages_sso_secret" not in kwargs and "pages_sso_secrets" not in kwargs
            )
    finally:
        logger.remove(sink)
    assert not any("pages_sso_secret" in line for line in said), said


def test_the_old_pages_sso_secret_env_signs_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    monkeypatch.setenv("PAGES_SSO_SECRET", "old-shared")
    monkeypatch.setenv("PAGES_SSO_SECRETS", '{"acme.portal:site": "old-per-app"}')
    settings = Settings(_env_file=None)
    assert not hasattr(settings, "pages_sso_secret")
    assert not hasattr(settings, "pages_sso_secrets")


class TestOntologyNamespaceResolution:
    """``ontology_base_uri``: explicit wins, else ``https://ontology.<domain>/``, else
    the default; the Nexus settings carry the same namespace."""

    def test_a_domain_alone_gives_the_ontology_subdomain(self) -> None:
        config = NexusConfig.model_validate({"tenant": {"domain": "example.org"}})
        assert config.tenant.domain == "example.org"
        assert config.ontology_base_uri == "https://ontology.example.org/"

    def test_an_explicit_base_uri_wins_over_the_domain(self) -> None:
        config = NexusConfig.model_validate(
            {
                "ontology_base_uri": "https://kg.acme.example/",
                "tenant": {"domain": "example.org"},
            }
        )
        assert config.ontology_base_uri == "https://kg.acme.example/"

    def test_with_neither_the_default_stays(self) -> None:
        assert NexusConfig().ontology_base_uri == "http://ontology.naas.ai/"
        assert NexusConfig().tenant.domain is None

    def test_a_domain_that_is_not_a_host_name_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            NexusConfig.model_validate({"tenant": {"domain": "https://example.org"}})

    @pytest.mark.parametrize(
        ("nexus", "expected"),
        [
            ({"tenant": {"domain": "example.org"}}, "https://ontology.example.org/"),
            (
                {
                    "ontology_base_uri": "https://kg.acme.example",
                    "tenant": {"domain": "example.org"},
                },
                "https://kg.acme.example/",
            ),
            ({}, "http://ontology.naas.ai/"),
        ],
    )
    def test_the_nexus_settings_carry_the_same_namespace(
        self, nexus: dict, expected: str
    ) -> None:
        from naas_abi import nexus_settings_kwargs
        from naas_abi.apps.nexus.apps.api.app.core.config import Settings

        config = NexusConfig.model_validate(nexus)
        settings = Settings(_env_file=None, **nexus_settings_kwargs(config))
        assert config.ontology_base_uri == expected
        assert settings.ontology_namespace() == expected
        assert settings.tenant.domain == config.tenant.domain


# --- the engine apart from the API (#1796) ---------------------------------------


class _Recorder:
    """An ``ABIModule`` whose platform pipeline and secrets key are recorded."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def module(self) -> ABIModule:
        module = object.__new__(ABIModule)
        module._apply_platform_pipeline = lambda: self.calls.append("pipeline")  # type: ignore[method-assign]
        module._resolve_secrets_key = lambda may_generate=True: self.calls.append(  # type: ignore[method-assign]
            "secrets key" if may_generate else "secrets key read"
        )
        return module


@pytest.fixture
def nexus_app_built(monkeypatch) -> list[str]:
    """``api(app)`` up to ``create_app``, which is recorded instead of run."""
    from naas_abi.apps.nexus.apps.api.app import main

    built: list[str] = []
    monkeypatch.setattr(main, "create_app", lambda app: built.append("nexus"))
    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.core.secret_key.legacy_secret_keys",
        lambda *_: [],
    )
    monkeypatch.setattr(
        ABIModule,
        "engine",
        property(
            lambda self: SimpleNamespace(
                api_configuration=SimpleNamespace(cors_origins=[]),
                services=SimpleNamespace(
                    object_storage=None,
                    secret=None,
                    triple_store=None,
                    email=None,
                    activity_log_available=lambda: False,
                ),
            )
        ),
    )
    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.core.config.settings",
        SimpleNamespace(secret_key="", secrets_encryption_key=""),
    )
    return built


@pytest.mark.parametrize("mode", ["", "all"])
def test_one_process_runs_the_platform_pipeline_when_it_mounts_nexus(
    monkeypatch, nexus_app_built, mode
) -> None:
    from fastapi import FastAPI

    monkeypatch.setenv("ABI_PROCESS_MODE", mode)
    recorder = _Recorder()

    recorder.module().api(FastAPI())

    assert recorder.calls == ["pipeline", "secrets key"]
    assert nexus_app_built == ["nexus"]


def test_the_api_apart_from_the_engine_never_runs_the_platform_pipeline(
    monkeypatch, nexus_app_built
) -> None:
    from fastapi import FastAPI

    monkeypatch.setenv("ABI_PROCESS_MODE", "api")
    recorder = _Recorder()

    recorder.module().api(FastAPI())

    assert "pipeline" not in recorder.calls
    # It reads the key the engine process made, never makes one (#1797).
    assert recorder.calls == ["secrets key read"]
    assert nexus_app_built == ["nexus"]


def test_the_engine_process_runs_the_platform_pipeline_and_makes_the_key() -> None:
    recorder = _Recorder()

    recorder.module().on_engine_process()

    assert recorder.calls == ["pipeline", "secrets key"]


# --- several API workers (#1797) ---------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "workers", "may_generate"),
    [
        ("", "", True),
        ("all", "1", True),
        ("api", "", False),
        ("api", "1", False),
        ("api", "4", False),
        # Refused before any worker starts; never a key made by several.
        ("all", "2", False),
    ],
)
def test_only_the_one_process_of_all_may_make_the_key(
    monkeypatch, mode, workers, may_generate
) -> None:
    monkeypatch.setenv("ABI_PROCESS_MODE", mode)
    monkeypatch.setenv("ABI_API_WORKERS", workers)

    assert ABIModule._api_may_generate_secrets_key() is may_generate


class _SecretStore:
    def __init__(self, stored: str | None = None) -> None:
        self.stored = stored
        self.written: list[str] = []

    def get(self, key: str, default=None):
        return self.stored if key == "NEXUS_SECRETS_KEY" else default

    def set(self, key: str, value: str) -> None:
        self.written.append(key)
        self.stored = value


def _with_store(
    monkeypatch, store: _SecretStore, configured: str = ""
) -> SimpleNamespace:
    settings = SimpleNamespace(secret_key="", secrets_encryption_key=configured)
    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.core.config.settings", settings
    )
    monkeypatch.setattr(
        ABIModule,
        "engine",
        property(lambda self: SimpleNamespace(services=SimpleNamespace(secret=store))),
    )
    return settings


# Keys a start accepts (#904: twelve distinct characters at least); not secrets.
STORED_KEY = "stored-worker-key-abcdefghijklmnopqrstuv"
CONFIGURED_KEY = "configured-worker-key-abcdefghijklmnopqr"


def test_an_api_worker_reads_the_stored_key(monkeypatch) -> None:
    store = _SecretStore(stored=STORED_KEY)
    settings = _with_store(monkeypatch, store)

    object.__new__(ABIModule)._resolve_secrets_key(may_generate=False)

    assert settings.secrets_encryption_key == STORED_KEY
    assert store.written == []


def test_an_api_worker_reads_the_configured_key(monkeypatch) -> None:
    store = _SecretStore()
    settings = _with_store(monkeypatch, store, configured=CONFIGURED_KEY)

    object.__new__(ABIModule)._resolve_secrets_key(may_generate=False)

    assert settings.secrets_encryption_key == CONFIGURED_KEY
    assert store.written == []


def test_an_api_worker_without_a_key_refuses_to_start(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.core.secret_key import SecretsKeyMissing

    store = _SecretStore()
    _with_store(monkeypatch, store)

    with pytest.raises(SecretsKeyMissing) as refused:
        object.__new__(ABIModule)._resolve_secrets_key(may_generate=False)

    assert store.written == []
    assert "NEXUS_SECRETS_KEY" in str(refused.value)
    assert "naas_abi_core.apps.engine" in str(refused.value)


def test_the_one_process_still_makes_the_key_on_a_first_start(monkeypatch) -> None:
    store = _SecretStore()
    settings = _with_store(monkeypatch, store)

    object.__new__(ABIModule)._resolve_secrets_key()

    assert store.written == ["NEXUS_SECRETS_KEY"]
    assert settings.secrets_encryption_key == store.stored


def test_the_api_apart_never_makes_the_key_when_it_mounts_nexus(
    monkeypatch, nexus_app_built
) -> None:
    from fastapi import FastAPI

    from naas_abi.apps.nexus.apps.api.app.core.secret_key import SecretsKeyMissing

    monkeypatch.setenv("ABI_PROCESS_MODE", "api")
    monkeypatch.setenv("ABI_API_WORKERS", "2")
    store = _SecretStore()
    monkeypatch.setattr(
        ABIModule,
        "engine",
        property(
            lambda self: SimpleNamespace(
                api_configuration=SimpleNamespace(cors_origins=[]),
                services=SimpleNamespace(
                    object_storage=None,
                    secret=store,
                    triple_store=None,
                    email=None,
                    activity_log_available=lambda: False,
                ),
            )
        ),
    )

    with pytest.raises(SecretsKeyMissing):
        object.__new__(ABIModule).api(FastAPI())

    assert store.written == []
    assert nexus_app_built == []


@pytest.mark.parametrize(
    ("database_url", "workers", "expected"),
    [
        ("postgresql+asyncpg://u:p@db/nexus", 1, [("Nexus database", 10, 20, 1)]),
        ("postgresql+asyncpg://u:p@db/nexus", 4, [("Nexus database", 5, 5, 4)]),
        ("sqlite+aiosqlite:///nexus.sqlite", 4, []),
    ],
)
def test_nexus_counts_its_pool_in_each_api_worker(
    monkeypatch, tmp_path, database_url, workers, expected
) -> None:
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    monkeypatch.chdir(tmp_path)
    for name in ("DATABASE_POOL_SIZE", "DATABASE_MAX_OVERFLOW"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.core.config.settings",
        Settings(database_url=database_url),
    )

    shares = object.__new__(ABIModule).database_pools(workers)

    assert [(s.name, s.size, s.overflow, s.processes) for s in shares] == expected
