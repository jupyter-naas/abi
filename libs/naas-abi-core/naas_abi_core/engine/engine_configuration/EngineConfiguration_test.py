import pytest
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    EngineConfiguration,
)


@pytest.fixture(autouse=True)
def _fresh_configuration():
    # load_configuration caches the parsed file per process: each test reads its own.
    EngineConfiguration.reset_configuration_cache()
    yield
    EngineConfiguration.reset_configuration_cache()


def _configuration_yaml(
    title: str,
    dotenv_path: str,
    reload: bool | None = None,
    extra_top_level: str = "",
) -> str:
    reload_line = f"\n  reload: {str(reload).lower()}" if reload is not None else ""
    return f"""
api:
  title: "{title}"
  description: "API for ABI"
  logo_path: "assets/logo.png"
  favicon_path: "assets/favicon.ico"
  cors_origins:
    - "http://localhost:9879"{reload_line}

global_config:
  ai_mode: "cloud"

modules:
  - module: naas_abi
    enabled: true
    config: {{}}

services:
  secret:
    secret_adapters:
      - adapter: "dotenv"
        config:
          path: "{dotenv_path}"
  object_storage:
    object_storage_adapter:
      adapter: "fs"
      config:
        base_path: "storage/datastore"
  triple_store:
    triple_store_adapter:
      adapter: "fs"
      config:
        store_path: "storage/triplestore"
        triples_path: "triples"
  vector_store:
    vector_store_adapter:
      adapter: "qdrant_in_memory"
      config: {{}}
  bus:
    bus_adapter:
      adapter: "python_queue"
      config: {{}}
  kv:
    kv_adapter:
      adapter: "python"
      config: {{}}
{extra_top_level}
""".strip()


def test_load_configuration_uses_dotenv_configured_in_secret_service(
    tmp_path, monkeypatch
):
    (tmp_path / ".env.bootstrap").write_text("ENV=dev\n", encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        _configuration_yaml(title="BASE", dotenv_path=".env.bootstrap"),
        encoding="utf-8",
    )
    (tmp_path / "config.dev.yaml").write_text(
        _configuration_yaml(title="DEV", dotenv_path=".env.bootstrap"),
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ENV", raising=False)

    configuration = EngineConfiguration.load_configuration()

    assert configuration.api.title == "DEV"
    # No auto-reload unless the configuration asks for it.
    assert configuration.api.reload is False


def test_load_configuration_allows_enabling_api_reload(tmp_path, monkeypatch):
    (tmp_path / ".env.bootstrap").write_text("ENV=local\n", encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        _configuration_yaml(title="BASE", dotenv_path=".env.bootstrap", reload=True),
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ENV", raising=False)

    configuration = EngineConfiguration.load_configuration()

    assert configuration.api.reload is True


def test_load_configuration_fails_if_configured_dotenv_file_is_missing(
    tmp_path, monkeypatch
):
    (tmp_path / "config.yaml").write_text(
        _configuration_yaml(title="BASE", dotenv_path=".env.missing"),
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ENV", raising=False)

    with pytest.raises(FileNotFoundError, match=".env.missing"):
        EngineConfiguration.load_configuration()


def test_from_yaml_content_fails_if_configured_dotenv_file_is_missing():
    with pytest.raises(FileNotFoundError, match=".env.missing"):
        EngineConfiguration.from_yaml_content(
            _configuration_yaml(title="BASE", dotenv_path=".env.missing")
        )


def test_from_yaml_content_loads_opencode_provider_configuration(tmp_path):
    dotenv = tmp_path / ".env.bootstrap"
    auth_file_path = tmp_path / "opencode-auth.json"
    dotenv.write_text("ENV=local\nOPENCODE_API_KEY=test-opencode\n", encoding="utf-8")

    configuration = EngineConfiguration.from_yaml_content(
        _configuration_yaml(
            title="BASE",
            dotenv_path=str(dotenv),
            extra_top_level=f"""
opencode:
  auth_file_path: {auth_file_path}
  providers:
    - id: openrouter
      key: "{{{{ secret.OPENCODE_API_KEY }}}}"
""".strip(),
        )
    )

    assert configuration.opencode.auth_file_path == "/tmp/opencode-auth.json"  # nosec B108
    assert len(configuration.opencode.providers) == 1
    assert configuration.opencode.providers[0].id == "openrouter"
    assert configuration.opencode.providers[0].key == "test-opencode"


def test_from_yaml_content_does_not_render_jinja_on_yaml_comment_lines(tmp_path):
    """Commented-out `{{ secret.X }}` must not be resolved (or hard-fail)."""
    dotenv = tmp_path / ".env.bootstrap"
    dotenv.write_text("ENV=local\n", encoding="utf-8")

    configuration = EngineConfiguration.from_yaml_content(
        _configuration_yaml(
            title="BASE",
            dotenv_path=str(dotenv),
            extra_top_level="""
# default_agent: "{{ secret.THIS_SECRET_MUST_NOT_BE_RESOLVED }}"
#   api_key: "{{ secret.ALSO_MUST_NOT_BE_RESOLVED }}"
""".strip(),
        )
    )

    assert configuration.default_agent == "naas_abi AbiAgent"


def test_from_yaml_content_still_renders_uncommented_jinja_secrets(tmp_path):
    dotenv = tmp_path / ".env.bootstrap"
    dotenv.write_text("ENV=local\n", encoding="utf-8")

    with pytest.raises(ValueError, match="THIS_SECRET_MUST_BE_RESOLVED"):
        EngineConfiguration.from_yaml_content(
            _configuration_yaml(
                title="BASE",
                dotenv_path=str(dotenv),
                extra_top_level='default_agent: "{{ secret.THIS_SECRET_MUST_BE_RESOLVED }}"',
            )
        )


def test_leave_yaml_comments_unrendered_preserves_comment_text():
    source = (
        "key: value\n"
        '  # api_key: "{{ secret.MISSING }}"\n'
        "other: '{{ secret.PRESENT }}'\n"
    )
    masked = EngineConfiguration._leave_yaml_comments_unrendered(source)

    assert '{% raw %}  # api_key: "{{ secret.MISSING }}"{% endraw %}\n' in masked
    assert "other: '{{ secret.PRESENT }}'" in masked
    assert not masked.split("other:", 1)[1].startswith("{% raw %}")


# =============================================================================
# ABI_SKIP_ONTOLOGY_LOADING
#
# Processes sharing one triple store (`abi dev up` runs the api and dagster
# against the same oxigraph) must not each replay the ontology bootstrap.
# `config.yaml` is per-project and cannot express a per-process decision, so
# the launcher nominates an owner via the environment.
# =============================================================================


def _global_config(dotenv_path: str):
    return EngineConfiguration.from_yaml_content(
        _configuration_yaml(title="BASE", dotenv_path=dotenv_path)
    ).global_config


def _dotenv(tmp_path):
    path = tmp_path / ".env.bootstrap"
    path.write_text("ENV=local\n", encoding="utf-8")
    return str(path)


def test_skip_ontology_loading_defaults_to_false(tmp_path, monkeypatch):
    monkeypatch.delenv("ABI_SKIP_ONTOLOGY_LOADING", raising=False)

    assert _global_config(_dotenv(tmp_path)).skip_ontology_loading is False


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", " true "])
def test_env_override_forces_the_skip_on(tmp_path, monkeypatch, value):
    monkeypatch.setenv("ABI_SKIP_ONTOLOGY_LOADING", value)

    assert _global_config(_dotenv(tmp_path)).skip_ontology_loading is True


@pytest.mark.parametrize("value", ["0", "false", "no", "", "nonsense"])
def test_non_truthy_env_leaves_the_configured_value_alone(tmp_path, monkeypatch, value):
    """Opt-in only: this must never re-enable loading a project turned off."""
    monkeypatch.setenv("ABI_SKIP_ONTOLOGY_LOADING", value)

    assert _global_config(_dotenv(tmp_path)).skip_ontology_loading is False


def test_nats_client_calls_wait_ten_seconds_unless_configured():
    from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
        NATSConfiguration,
    )

    assert NATSConfiguration().client_timeout_seconds == 10.0
    assert NATSConfiguration(client_timeout_seconds=120).client_timeout_seconds == 120.0


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf")])
def test_nats_client_timeout_must_be_a_positive_finite_number(value):
    from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
        NATSConfiguration,
    )
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        NATSConfiguration(client_timeout_seconds=value)


def test_from_yaml_content_never_logs_a_rendered_secret(tmp_path):
    """Container logs are not a secret store: only the unrendered template may be logged."""
    from naas_abi_core import logger

    dotenv = tmp_path / ".env.bootstrap"
    secret = "s3cr3t-rendered-value-0123456789"
    dotenv.write_text(f"ENV=local\nOPENCODE_API_KEY={secret}\n", encoding="utf-8")
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="DEBUG")
    try:
        configuration = EngineConfiguration.from_yaml_content(
            _configuration_yaml(
                title="BASE",
                dotenv_path=str(dotenv),
                extra_top_level="""
opencode:
  providers:
    - id: openrouter
      key: "{{ secret.OPENCODE_API_KEY }}"
""".strip(),
            )
        )
    finally:
        logger.remove(sink)

    assert configuration.opencode.providers[0].key == secret
    assert messages
    assert not [message for message in messages if secret in message]


def test_a_rendered_secret_cannot_add_yaml_of_its_own(tmp_path, monkeypatch):
    """A secret is a value: its quotes and newlines are not YAML."""
    dotenv = tmp_path / ".env.bootstrap"
    dotenv.write_text("ENV=local\n", encoding="utf-8")
    payload = 'x"\ndefault_agent: "injected"\napi:\n  title: "PWNED'
    monkeypatch.setenv("OPENCODE_API_KEY", payload)

    configuration = EngineConfiguration.from_yaml_content(
        _configuration_yaml(
            title="BASE",
            dotenv_path=str(dotenv),
            extra_top_level="""
opencode:
  providers:
    - id: openrouter
      key: "{{ secret.OPENCODE_API_KEY }}"
    - id: plain
      key: {{ secret.OPENCODE_API_KEY }}
    - id: single
      key: 'prefix-{{ secret.OPENCODE_API_KEY }}'
""".strip(),
        )
    )

    assert configuration.api.title == "BASE"
    assert configuration.default_agent == "naas_abi AbiAgent"
    keys = [provider.key for provider in configuration.opencode.providers]
    assert keys == [payload, payload, "prefix-" + payload]


@pytest.mark.parametrize(
    ("line", "value", "expected"),
    [
        ("port: {{ secret.X }}", "5432", 5432),
        ("port: '{{ secret.X }}'", "5432", "5432"),
        ('port: "{{ secret.X }}"', "5432", "5432"),
        ("flag: {{ secret.X }}", "true", True),
        ("empty: {{ secret.X }}", "", None),
        ("tagged: !!str {{ secret.X }}", "5432", "5432"),
        (
            "url: postgres://u:{{ secret.X }}@db/x",
            "p'a\"ss: #",
            "postgres://u:p'a\"ss: #@db/x",
        ),
        ("block: |\n  {{ secret.X }}", "a\nb: c", "a\nb: c"),
    ],
)
def test_a_secret_is_typed_as_the_scalar_holding_it(line, value, expected):
    from jinja2 import Environment
    from naas_abi_core.engine.engine_configuration.rendered_secrets import (
        RenderedSecrets,
        finalize,
    )

    secrets = RenderedSecrets()
    # YAML, not HTML: as the configuration's own environment.
    env = Environment(finalize=finalize, autoescape=False)  # nosec B701
    text = env.from_string(line).render(secret={"X": secrets.value(value)})
    assert value not in text or value == ""
    (loaded,) = secrets.load(text).values()
    assert loaded == expected
    assert type(loaded) is type(expected)


def _render_with_secrets(template: str, values: dict[str, str]):
    from jinja2 import Environment
    from naas_abi_core.engine.engine_configuration.rendered_secrets import (
        RenderedSecrets,
        finalize,
    )

    secrets = RenderedSecrets()
    env = Environment(finalize=finalize, autoescape=False)  # nosec B701
    text = env.from_string(template).render(
        secret={name: secrets.value(value) for name, value in values.items()}
    )
    return secrets.load(text)


def test_a_digit_after_a_secret_stays_a_digit():
    loaded = _render_with_secrets("bucket: data-{{ secret.ENV }}1", {"ENV": "prod"})
    assert loaded == {"bucket": "data-prod1"}


def test_a_digit_after_a_secret_never_names_another_secret():
    # Eleven secrets: the second one, followed by 0, must not read as the eleventh.
    # S1 prints as token 1: followed by 0, it must not read as token 10 (S10).
    names = [f"S{n}" for n in range(11)]
    lines = [f"k{n}: '{{{{ secret.{name} }}}}'" for n, name in enumerate(names)]
    lines[1] = "k1: '{{ secret.S1 }}0'"
    values = {name: f"<{n}>" for n, name in enumerate(names)}
    loaded = _render_with_secrets("\n".join(lines), values)
    assert loaded["k1"] == "<1>0"
    assert loaded["k10"] == "<10>"
