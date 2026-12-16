"""The ABI repository's own setup runs on NATS, like a generated project.

Its `config.yaml` (`abi dev up`) and `config.local.yaml` (`abi stack start`)
have a `nats:` block, and its docker-compose.yml keeps Dagster and RabbitMQ
behind the `legacy` profile.
"""

import importlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    EngineConfiguration,
)

from naas_abi_cli.cli.deploy.local import project_uses_nats
from naas_abi_cli.cli.dev_modules import configured_nats

# The modules, not the click groups naas_abi_cli.cli exports under these names.
dev = importlib.import_module("naas_abi_cli.cli.dev")
stack = importlib.import_module("naas_abi_cli.cli.stack")

REPO_ROOT = Path(__file__).resolve().parents[4]
LEGACY_SERVICES = {"dagster", "rabbitmq"}
NATS_SECRETS = {
    "NATS_ENGINE_PASSWORD": "nats-engine-password-for-the-test",
    "NATS_AUTH_PASSWORD": "nats-auth-password-for-the-test",
    "NATS_AUTH_CALLOUT_SEED": "SAAFAKESEEDFORTHETEST",
}


def _render(config: Path, monkeypatch, tmp_path: Path) -> EngineConfiguration:
    """The config as the engine loads it, every secret it names set."""
    text = config.read_text(encoding="utf-8")
    names = set(re.findall(r"secret\.([A-Za-z_][A-Za-z0-9_]*)", text))
    for name in names:
        monkeypatch.setenv(name, NATS_SECRETS.get(name, "x"))
    # The dotenv adapter reads .env from the working directory: an empty one.
    (tmp_path / ".env").write_text("")
    monkeypatch.chdir(tmp_path)
    return EngineConfiguration.from_yaml(str(config))


@pytest.mark.parametrize(
    ("name", "host"), [("config.yaml", "127.0.0.1"), ("config.local.yaml", "nats")]
)
def test_the_repository_config_runs_on_nats(
    name: str, host: str, monkeypatch, tmp_path: Path
) -> None:
    config = _render(REPO_ROOT / name, monkeypatch, tmp_path)

    assert config.nats is not None
    assert config.nats.nats_url == (
        f"nats://engine:{NATS_SECRETS['NATS_ENGINE_PASSWORD']}@{host}:4222"
    )
    # The engine answers the broker's auth callout; no shared signing secret.
    assert config.nats.auth_callout is not None
    assert config.nats.auth_callout.nats_url == (
        f"nats://auth:{NATS_SECRETS['NATS_AUTH_PASSWORD']}@{host}:4222"
    )
    assert config.nats.discovery is not None
    assert config.nats.discovery.project == "abi"
    # The bus is JetStream: an explicit bus block would have to name it.
    assert "bus" not in config.services.model_fields_set


def test_the_repository_names_its_nats_secrets_in_env_example() -> None:
    example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    for key in (
        "NATS_ENGINE_PASSWORD",
        "NATS_AUTH_PASSWORD",
        "NATS_AUTH_CALLOUT_SEED",
    ):
        assert re.search(rf"^#? ?{key}=", example, re.MULTILINE), key


def test_abi_dev_up_runs_the_repository_on_nats(monkeypatch, tmp_path: Path) -> None:
    """Also on a fresh clone, before `abi dev up` has written a .env."""
    for name in ("config.yaml", "config.local.yaml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ENV", raising=False)

    config = dev._project_config()
    assert config is not None and config.name == "config.yaml"
    assert configured_nats(config) is not None
    assert dev._project_declares_nats()
    assert dev._services_for((), with_nats=True) == [
        "oxigraph",
        "nats",
        "api",
        "nexus-web",
    ]


def test_abi_stack_start_seeds_the_repository_nats_secrets() -> None:
    assert project_uses_nats(str(REPO_ROOT)) is True


def _services(profiles: tuple[str, ...] = ()) -> dict:
    """The repository's compose services that run with these profiles on."""
    services = yaml.safe_load(
        (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    )["services"]
    return {
        name: service
        for name, service in services.items()
        if not service.get("profiles") or set(service["profiles"]) & set(profiles)
    }


def test_the_repository_stack_runs_on_nats() -> None:
    services = _services()

    assert "nats" in services
    assert services["abi"]["depends_on"]["nats"] == {"condition": "service_healthy"}
    assert not LEGACY_SERVICES & set(services)
    for name, service in services.items():
        assert not LEGACY_SERVICES & set(service.get("depends_on", {})), name


def test_dagster_and_rabbitmq_are_behind_the_legacy_profile() -> None:
    assert LEGACY_SERVICES <= set(_services(("legacy",)))
    for name in LEGACY_SERVICES:
        assert _services(("legacy",))[name]["profiles"] == ["legacy"]
    # Next to an engine on NATS, Dagster's engine never serves.
    assert "ABI_ENGINE_ROLE=client" in _services(("legacy",))["dagster"]["environment"]


def test_the_legacy_overlay_reaches_the_engines() -> None:
    """`abi stack start --legacy` hands its overlay to abi and dagster."""
    passed = f"ABI_CONFIG_OVERLAY=${{{stack.STACK_OVERLAY_ENV}:-}}"
    services = _services(("legacy",))

    for name in ("abi", "dagster"):
        assert passed in services[name]["environment"], name


def _compose_services(tmp_path: Path, *profiles: str) -> set[str]:
    text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    variables = sorted(set(re.findall(r"\$\{([A-Z_][A-Z0-9_]*)", text)))
    env_file = tmp_path / "compose.env"
    # Placeholder values (ports included): only the service list is read.
    env_file.write_text("".join(f"{name}=1\n" for name in variables))
    command = ["docker", "compose", "--env-file", str(env_file)]
    for profile in profiles:
        command += ["--profile", profile]
    result = subprocess.run(
        [*command, "config", "--services"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return set(result.stdout.split())


@pytest.mark.skipif(
    shutil.which("docker") is None
    or subprocess.run(
        ["docker", "compose", "version"], capture_output=True, check=False
    ).returncode
    != 0,
    reason="needs docker compose",
)
def test_docker_compose_reads_the_legacy_profile(tmp_path: Path) -> None:
    default = _compose_services(tmp_path)
    legacy = _compose_services(tmp_path, "legacy")

    assert "nats" in default
    assert {"jaeger", "jaeger-init"} <= default
    assert not LEGACY_SERVICES & default
    assert legacy - default == LEGACY_SERVICES


# The retired shared deployment key, spelled in two parts so that
# `git grep -i` for its name finds only the decision text (libs/naas-abi-cli/AGENTS.md).
RETIRED_KEY = "ABI_API" + "_KEY"


@pytest.mark.skipif(
    not (REPO_ROOT / ".git").exists() or shutil.which("git") is None,
    reason="needs git and the repository's work tree",
)
def test_no_repository_file_names_the_retired_key() -> None:
    """The repository's stack, configs, CI, scripts and the CLI name no shared
    deployment key (#1354): each caller brings its own credential. Only the
    CLI's decision text and the CHANGELOGs keep its name."""
    result = subprocess.run(
        ["git", "grep", "-l", "-i", RETIRED_KEY, "--"]
        + [":(glob)*", ".github", "scripts", "docker"]
        + ["libs/naas-abi-cli", "docs/reference/naas_abi_cli", ":!*CHANGELOG.md"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    # 0: found, 1: nothing found; anything else is a grep that did not run.
    assert result.returncode in (0, 1), result.stderr
    found = result.stdout.split()
    assert set(found) <= {"libs/naas-abi-cli/AGENTS.md"}, found


def test_the_repository_mcp_server_keeps_off_by_default_and_holds_no_key() -> None:
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())
    service = compose["services"]["mcp-server"]

    assert service["profiles"] == ["mcp"]
    names = [str(item).split("=", 1)[0] for item in service["environment"]]
    assert RETIRED_KEY not in names
    assert "MCP_ALLOWED_HOSTS" in names


def test_abi_stack_start_traces_to_the_jaeger_service(
    monkeypatch, tmp_path: Path
) -> None:
    """The engine and the Nexus API send spans to the stack's Jaeger, and the
    Nexus System app reads them through the API at its query API."""
    telemetry = _render(
        REPO_ROOT / "config.local.yaml", monkeypatch, tmp_path
    ).telemetry

    assert telemetry.enabled is True
    assert telemetry.otlp_endpoint == "http://jaeger:4318"
    assert telemetry.query_url == "http://jaeger:16686"
    # The UI, published on this machine only.
    assert telemetry.ui_url == "http://localhost:16686"
