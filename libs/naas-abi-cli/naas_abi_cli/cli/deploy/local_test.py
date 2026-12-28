import asyncio
import contextlib
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

import click
import pytest
import yaml

from naas_abi_cli.cli.deploy import local
from naas_abi_cli.cli.deploy.local import (
    MIGRATE_TO_NATS_DOC,
    _build_nexus_api_url,
    ensure_legacy_extras,
    legacy_extras_requirement,
    project_uses_nats,
    setup_local_deploy,
)

# The templates `abi deploy local` renders into .deploy.
TEMPLATES = Path(local.__file__).parent / "templates" / "local"


def _services(compose: Path) -> dict:
    return yaml.safe_load(compose.read_text(encoding="utf-8"))["services"]


def _nexus_login_page(public_web_host: str) -> str:
    """The post_logout_redirect_uri Nexus sends after sign-out: the
    frontend_url of the project template's config.local.yaml, without a
    trailing slash, plus /auth/login; ``public_web_host`` as the compose
    file spells the secret."""
    import naas_abi_cli

    template = (
        Path(naas_abi_cli.__file__).parent
        / "cli/new/templates/project/config.local.yaml"
    ).read_text(encoding="utf-8")
    (frontend_url,) = re.findall(r'frontend_url: "([^"]+)"', template)
    assert "{{ secret.PUBLIC_WEB_HOST }}" in frontend_url
    rendered = frontend_url.replace("{{ secret.PUBLIC_WEB_HOST }}", public_web_host)
    return rendered.rstrip("/") + "/auth/login"


def _assert_nats_is_opt_in(services: dict) -> None:
    assert services["nats"]["profiles"] == ["nats"]
    for name, service in services.items():
        if name != "nats" and not service.get("profiles"):
            assert "nats" not in service.get("depends_on", {})


def test_a_generated_stack_runs_on_nats_by_default(tmp_path: Path) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost", nats=True)
    services = _services(tmp_path / "docker-compose.yml")

    assert "profiles" not in services["nats"]
    assert services["abi"]["depends_on"]["nats"] == {"condition": "service_healthy"}
    assert "rabbitmq" not in services["abi"]["depends_on"]
    # Nothing uses RabbitMQ in NATS mode; it stays available on request.
    assert services["rabbitmq"]["profiles"] == ["rabbitmq"]
    for name, service in services.items():
        if name != "nats" and not service.get("profiles"):
            assert service.get("image") or service.get("build"), name
    env = _env_values(tmp_path / ".env")
    assert env["NATS_AUTH_CALLOUT_SEED"].startswith("SA")
    assert "NATS_JWT_SECRET" not in env


def test_the_api_runs_with_the_seccomp_profile_the_stack_ships(tmp_path: Path) -> None:
    """Docker's default profile plus the user namespaces of the Slides render check's
    sandbox (#2281), read from the compose file's folder; no other service has it."""
    setup_local_deploy(str(tmp_path), base_domain="localhost")
    services = _services(tmp_path / "docker-compose.yml")
    profile = ".deploy/docker/chromium-seccomp.json"
    assert services["abi"]["security_opt"] == [f"seccomp=./{profile}"]
    assert [name for name, s in services.items() if "security_opt" in s] == ["abi"]
    template = TEMPLATES / "docker/chromium-seccomp.json"
    assert (tmp_path / profile).read_bytes() == template.read_bytes()


def test_a_generated_nats_stack_runs_the_idp_in_its_own_container(
    tmp_path: Path,
) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost", nats=True)
    compose = (tmp_path / "docker-compose.yml").read_text()
    idp = _services(tmp_path / "docker-compose.yml")["idp"]

    # SDK-only: built from the provider's folder with the proto and SDK contexts.
    assert idp["build"] == {
        "context": "./.abi/libs/naas-abi-idp",
        "additional_contexts": {
            "abi_proto": "./.abi/libs/naas-abi-proto",
            "abi_sdk": "./.abi/libs/naas-abi-sdk",
        },
    }
    # Nothing of the engine's is mounted: not the project, not .env, not storage.
    assert "volumes" not in idp and "env_file" not in idp
    assert idp["networks"] == ["abi-network"] and idp["restart"] == "unless-stopped"
    environment = dict(e.split("=", 1) for e in idp["environment"])
    assert environment["ABI_NATS_URL"] == "nats://nats:4222"  # no login in the URL
    assert environment["ABI_SERVICE_KEY"] == "${IDP_SERVICE_KEY:-}"
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", environment["ABI_DISCOVERY_PROJECT"])
    assert environment["ABI_IDP_ISSUER"] == "${NEXUS_API_URL}/idp"
    assert (
        environment["ABI_IDP_REDIRECT_URIS"]
        == "${NEXUS_API_URL}/api/auth/oidc/callback"
    )
    # Sign-out returns to the web login page, the exact string Nexus sends.
    assert (
        environment["ABI_IDP_POST_LOGOUT_REDIRECT_URIS"]
        == "https://${PUBLIC_WEB_HOST:-localhost}/auth/login"
        == _nexus_login_page("${PUBLIC_WEB_HOST:-localhost}")
    )
    assert environment["ABI_IDP_CLIENT_SECRET"].startswith("${ABI_IDP_CLIENT_SECRET")
    # No broker password or signing secret is handed to it.
    assert not any(
        "NATS_ENGINE_PASSWORD" in e or "NATS_AUTH" in e for e in idp["environment"]
    )
    assert idp["depends_on"] == {"abi": {"condition": "service_healthy"}}
    assert "module/" in compose  # the comment says which account to create
    env = _env_values(tmp_path / ".env")
    assert len(env["ABI_IDP_CLIENT_SECRET"]) >= 24
    # Generated like the client secret; the engine registers it at boot (#1643).
    assert env["IDP_SERVICE_KEY"].startswith("abi_sk_")


def test_the_engine_signs_in_through_the_redirect_uri_the_idp_registers(
    tmp_path: Path,
) -> None:
    # Without API_URL the Nexus API fell back to http://localhost:8000 and sent
    # that redirect URI, which the idp client refused (invalid_request, #1643).
    setup_local_deploy(str(tmp_path), base_domain="example.com", nats=True)
    services = _services(tmp_path / "docker-compose.yml")
    abi = dict(e.split("=", 1) for e in services["abi"]["environment"])
    idp = dict(e.split("=", 1) for e in services["idp"]["environment"])

    assert abi["API_URL"] == "${NEXUS_API_URL}"
    assert idp["ABI_IDP_REDIRECT_URIS"] == abi["API_URL"] + "/api/auth/oidc/callback"
    assert _env_values(tmp_path / ".env")["NEXUS_API_URL"].startswith("https://")


def test_deploy_local_moves_the_engine_keys_out_of_env(tmp_path: Path) -> None:
    # An engine before the sidecar wrote IAM's keys into .env, and docker
    # compose refused it ("unexpected character "/" in variable name").
    from dotenv import dotenv_values, set_key

    env = tmp_path / ".env"
    env.write_text("MY_OWN_KEY=kept\n")
    pem = "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n"
    set_key(str(env), "iam/signing-keys/k1", pem)

    setup_local_deploy(str(tmp_path), base_domain="localhost", nats=True)

    assert not any("/" in key for key in dotenv_values(env))
    assert dotenv_values(env)["MY_OWN_KEY"] == "kept"
    assert dotenv_values(tmp_path / ".env.sidecar") == {"iam/signing-keys/k1": pem}


def test_a_classic_stack_has_no_idp(tmp_path: Path) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost", nats=False)
    assert "idp" not in _services(tmp_path / "docker-compose.yml")


def _seconds(duration: str) -> int:
    value, unit = re.fullmatch(r"(\d+)([sm])", duration).groups()  # type: ignore[union-attr]
    return int(value) * (60 if unit == "m" else 1)


@pytest.mark.parametrize("nats", [True, False])
def test_the_engine_has_time_to_boot_before_it_is_unhealthy(
    tmp_path: Path, nats: bool
) -> None:
    # A first boot loads every module and ontology and runs the Nexus
    # migrations: about three minutes on a laptop. An engine reported unhealthy
    # before that makes `docker compose up` fail on a stack that is coming up.
    setup_local_deploy(str(tmp_path), base_domain="localhost", nats=nats)
    health = _services(tmp_path / "docker-compose.yml")["abi"]["healthcheck"]

    budget = _seconds(health["start_period"]) + health["retries"] * _seconds(
        health["interval"]
    )
    assert budget >= 300


def test_a_classic_stack_keeps_nats_opt_in(tmp_path: Path) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost", nats=False)
    services = _services(tmp_path / "docker-compose.yml")

    _assert_nats_is_opt_in(services)
    assert "dagster" not in services
    assert "profiles" not in services["rabbitmq"]
    assert services["abi"]["depends_on"]["rabbitmq"] == {"condition": "service_healthy"}
    assert "NATS_JWT_SECRET" not in _env_values(tmp_path / ".env")
    # The broker's users exist even with the nats profile off.
    assert _env_values(tmp_path / ".env")["NATS_ENGINE_PASSWORD"]


def _write_config(project: Path, *, nats: bool) -> None:
    block = 'nats:\n  nats_url: "nats://nats:4222"\n' if nats else ""
    (project / "config.local.yaml").write_text(
        "api:\n  title: demo\n" + block, encoding="utf-8"
    )


def test_regenerating_an_older_project_does_not_switch_it_to_nats(
    tmp_path: Path, capsys
) -> None:
    _write_config(tmp_path, nats=False)
    setup_local_deploy(str(tmp_path), base_domain="localhost")
    capsys.readouterr()

    setup_local_deploy(str(tmp_path), base_domain="localhost", regenerate=True)

    _assert_nats_is_opt_in(_services(tmp_path / "docker-compose.yml"))
    notice = capsys.readouterr().out
    assert MIGRATE_TO_NATS_DOC in notice
    # What Dagster scheduled no longer runs there: said, not silent.
    assert "no longer runs Dagster" in notice


def test_regenerating_a_nats_project_keeps_it_on_nats(tmp_path: Path, capsys) -> None:
    _write_config(tmp_path, nats=True)
    setup_local_deploy(str(tmp_path), base_domain="localhost", regenerate=True)

    assert "profiles" not in _services(tmp_path / "docker-compose.yml")["nats"]
    assert MIGRATE_TO_NATS_DOC not in capsys.readouterr().out


def _pyproject(project: Path, *dependencies: str) -> None:
    listed = "".join(f'    "{d}",\n' for d in dependencies)
    (project / "pyproject.toml").write_text(
        f'[project]\nname = "demo"\ndependencies = [\n{listed}]\n',
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    ("dependencies", "requirement"),
    [
        # A project made before 3.0: [all] used to pull pika.
        (["naas-abi-core[all]>=2.0"], "naas-abi-core[all,rabbitmq]>=2.0"),
        (["naas_abi_core [qdrant] >= 2"], "naas-abi-core[qdrant,rabbitmq]>= 2"),
        (["naas-abi-core"], "naas-abi-core[rabbitmq]"),
        (["naas-abi-core[all,rabbitmq]"], None),
        (["naas-abi", "naas-abi-cli"], "naas-abi-core[rabbitmq]"),
        # Dagster, which an older CLI added, is left as it is.
        (["naas-abi-core[all,dagster,rabbitmq]"], None),
        (["naas-abi-core[all,dagster]"], "naas-abi-core[all,dagster,rabbitmq]"),
        (["naas-abi-core[all]", "naas-abi-core[rabbitmq]"], None),
        # naas-abi-core-extras is another package.
        (["naas-abi-core-extras[rabbitmq]"], "naas-abi-core[rabbitmq]"),
    ],
)
def test_legacy_extras_requirement(tmp_path: Path, dependencies, requirement) -> None:
    _pyproject(tmp_path, *dependencies)

    assert legacy_extras_requirement(str(tmp_path)) == requirement


def test_no_legacy_extras_without_a_pyproject(tmp_path: Path) -> None:
    assert legacy_extras_requirement(str(tmp_path)) is None


def test_ensure_legacy_extras_adds_them_with_uv(tmp_path: Path, monkeypatch) -> None:
    _pyproject(tmp_path, "naas-abi-core[all]>=2.0")
    commands: list = []
    monkeypatch.setattr(local.shutil, "which", lambda _cmd: "/usr/bin/uv")

    def run(cmd, **kwargs):
        commands.append((cmd, kwargs["cwd"]))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(local.subprocess, "run", run)

    ensure_legacy_extras(str(tmp_path))

    assert commands == [
        (["uv", "add", "naas-abi-core[all,rabbitmq]>=2.0"], str(tmp_path))
    ]


def test_ensure_legacy_extras_leaves_a_project_that_has_them(
    tmp_path: Path, monkeypatch
) -> None:
    _pyproject(tmp_path, "naas-abi-core[all,rabbitmq]")
    monkeypatch.setattr(
        local.subprocess, "run", lambda *a, **k: pytest.fail("nothing to add")
    )

    ensure_legacy_extras(str(tmp_path))


def test_ensure_legacy_extras_without_uv_prints_the_command(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    _pyproject(tmp_path, "naas-abi-core[all]")
    monkeypatch.setattr(local.shutil, "which", lambda _cmd: None)

    ensure_legacy_extras(str(tmp_path))

    assert "run `uv add 'naas-abi-core[all,rabbitmq]'`" in capsys.readouterr().out


def test_project_mode_is_read_from_the_compose_config_first(tmp_path: Path) -> None:
    assert project_uses_nats(str(tmp_path)) is None
    (tmp_path / "config.yaml").write_text("nats:\n  nats_url: x\n")
    assert project_uses_nats(str(tmp_path)) is True
    # docker-compose runs config.local.yaml, so it decides.
    _write_config(tmp_path, nats=False)
    assert project_uses_nats(str(tmp_path)) is False


def test_a_commented_nats_block_is_not_nats_mode(tmp_path: Path) -> None:
    (tmp_path / "config.local.yaml").write_text("# nats:\n#   nats_url: x\n")
    assert project_uses_nats(str(tmp_path)) is False


def test_build_nexus_api_url_uses_abi_port_for_localhost() -> None:
    assert _build_nexus_api_url("localhost") == "http://localhost:9879"


def test_build_nexus_api_url_uses_abi_port_for_ip_address() -> None:
    assert _build_nexus_api_url("127.0.0.1") == "http://127.0.0.1:9879"


def test_build_nexus_api_url_keeps_explicit_port() -> None:
    assert _build_nexus_api_url("localhost:8080") == "http://localhost:8080"


def test_build_nexus_api_url_keeps_domain_without_port() -> None:
    assert _build_nexus_api_url("api.localhost") == "https://api.localhost"


def test_build_nexus_api_url_allows_scheme_override() -> None:
    assert _build_nexus_api_url("api.localhost", public_api_scheme="http") == (
        "http://api.localhost"
    )


def test_setup_local_deploy_does_not_include_headscale_by_default(
    tmp_path: Path,
) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost")

    compose_path = tmp_path / "docker-compose.yml"
    env_path = tmp_path / ".env"

    compose_content = compose_path.read_text(encoding="utf-8")
    env_content = env_path.read_text(encoding="utf-8")

    assert "  headscale:" not in compose_content
    assert "HEADSCALE_SERVER_PORT=" not in env_content


def test_setup_local_deploy_can_include_headscale(tmp_path: Path) -> None:
    setup_local_deploy(
        str(tmp_path),
        include_headscale=True,
        base_domain="localhost",
    )

    compose_path = tmp_path / "docker-compose.yml"
    env_path = tmp_path / ".env"
    headscale_config_path = tmp_path / ".deploy/docker/headscale/config.yaml"
    headscale_extra_records_path = (
        tmp_path / ".deploy/docker/headscale/extra-records.json"
    )

    compose_content = compose_path.read_text(encoding="utf-8")
    env_content = env_path.read_text(encoding="utf-8")
    headscale_config_content = headscale_config_path.read_text(encoding="utf-8")

    assert "  headscale:" in compose_content
    assert "headscale_data:" in compose_content
    assert "HEADSCALE_SERVER_PORT=" in env_content
    assert "# The URL clients will connect to." in headscale_config_content
    assert "server_url: https://headscale.localhost:443" in headscale_config_content
    assert headscale_config_path.exists()
    assert headscale_extra_records_path.exists()


def test_setup_local_deploy_does_not_include_coding_by_default(
    tmp_path: Path,
) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost")

    compose_content = (tmp_path / "docker-compose.yml").read_text(encoding="utf-8")
    caddy_content = (tmp_path / ".deploy/docker/Caddyfile").read_text(encoding="utf-8")
    initdb = tmp_path / ".deploy/docker/postgres/initdb"

    assert "\n  coder:" not in compose_content
    assert "\n  forgejo:" not in compose_content
    assert "\n  act-runner:" not in compose_content
    assert "forgejo:3000" not in caddy_content
    assert not (initdb / "003-create-coder-db.sql").exists()
    ducklake_init = initdb / "005-create-ducklake-db.sql"
    assert ducklake_init.exists()
    ducklake_sql = ducklake_init.read_text(encoding="utf-8")
    assert "CREATE DATABASE ducklake" in ducklake_sql
    assert "\\connect ducklake" in ducklake_sql
    assert "CREATE SCHEMA IF NOT EXISTS public" in ducklake_sql
    assert 'GRANT ALL PRIVILEGES ON DATABASE ducklake TO "abi"' in ducklake_sql
    assert 'GRANT ALL PRIVILEGES ON SCHEMA public TO "abi"' in ducklake_sql
    assert not (tmp_path / ".deploy/docker/act-runner-config.yaml").exists()


def test_setup_local_deploy_can_include_coding(tmp_path: Path) -> None:
    setup_local_deploy(
        str(tmp_path),
        include_coding=True,
        base_domain="localhost",
    )

    compose_content = (tmp_path / "docker-compose.yml").read_text(encoding="utf-8")
    caddy_content = (tmp_path / ".deploy/docker/Caddyfile").read_text(encoding="utf-8")
    env_content = (tmp_path / ".env").read_text(encoding="utf-8")
    initdb = tmp_path / ".deploy/docker/postgres/initdb"
    runner_cfg = tmp_path / ".deploy/docker/act-runner-config.yaml"

    # services + volumes are injected
    assert "\n  coder:" in compose_content
    assert "\n  forgejo:" in compose_content
    assert "\n  act-runner:" in compose_content
    assert "coder_data:" in compose_content
    assert "forgejo_data:" in compose_content
    assert "act_runner_data:" in compose_content
    # no unrendered jinja leaks into the generated files
    assert "{%" not in compose_content
    assert "{%" not in caddy_content
    # caddy routes
    assert "coder:7080" in caddy_content
    assert "forgejo:3000" in caddy_content
    # coding-only files copied from the sibling template tree
    assert (initdb / "003-create-coder-db.sql").exists()
    assert (initdb / "004-create-forgejo-db.sql").exists()
    assert runner_cfg.exists()
    runner_content = runner_cfg.read_text(encoding="utf-8")
    assert "{{" not in runner_content
    assert "_ci" in runner_content
    # one-shot bootstrap wiring: coding-init service + script, abi/act-runner wait
    assert "\n  coding-init:" in compose_content
    assert compose_content.count("condition: service_completed_successfully") >= 2
    assert (tmp_path / ".deploy/docker/bootstrap-coding.sh").exists()
    boot = (tmp_path / ".deploy/docker/bootstrap-coding.sh").read_text(encoding="utf-8")
    assert "forgejo-cli actions register --secret" in boot
    assert "{%" not in boot and "{{" not in boot  # rendered verbatim

    # .env scaffolding
    assert "CODER_ACCESS_URL=" in env_content
    assert "CODING_WORKSPACE_DOCKER_NETWORK=" in env_content
    assert "_coding" in env_content
    # admin passwords generated (complexity-safe); runner secret is 40-hex;
    # the two admin *tokens* start blank (minted by coding-init on first up)
    assert re.search(r"^CODER_ADMIN_PASSWORD=Abi1!\S+", env_content, re.MULTILINE)
    assert re.search(r"^FORGEJO_ADMIN_PASSWORD=Abi1!\S+", env_content, re.MULTILINE)
    assert re.search(
        r"^FORGEJO_RUNNER_REGISTRATION_TOKEN=[0-9a-f]{40}$", env_content, re.MULTILINE
    )
    assert re.search(r"^CODER_ADMIN_TOKEN=$", env_content, re.MULTILINE)
    assert re.search(r"^FORGEJO_ADMIN_TOKEN=$", env_content, re.MULTILINE)


def test_setup_local_deploy_uses_selected_hosts_for_generated_env(
    tmp_path: Path,
) -> None:
    setup_local_deploy(
        str(tmp_path),
        base_domain="example.com",
    )

    env_content = (tmp_path / ".env").read_text(encoding="utf-8")

    assert "PUBLIC_WEB_HOST=nexus.example.com" in env_content
    assert "PUBLIC_API_HOST=api.example.com" in env_content
    assert "NEXUS_API_URL=https://api.example.com" in env_content


def test_setup_local_deploy_generates_headscale_and_vpn_domains(tmp_path: Path) -> None:
    setup_local_deploy(
        str(tmp_path),
        include_headscale=True,
        base_domain="example.com",
    )

    env_content = (tmp_path / ".env").read_text(encoding="utf-8")

    assert "HEADSCALE_SERVER_URL=headscale.example.com" in env_content
    assert "HEADSCALE_INTERNAL_DOMAIN=vpn.example.com" in env_content


def test_setup_local_deploy_regenerate_creates_backup_and_refreshes_compose(
    tmp_path: Path,
) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost")

    compose_path = tmp_path / "docker-compose.yml"
    env_path = tmp_path / ".env"
    compose_path.write_text("custom compose content\n", encoding="utf-8")
    env_path.write_text(
        "PUBLIC_WEB_HOST=custom.local\nCUSTOM_VAR=kept\n",
        encoding="utf-8",
    )

    setup_local_deploy(
        str(tmp_path),
        base_domain="localhost",
        regenerate=True,
    )

    backup_base = tmp_path / ".abi-backups/deploy-local"
    backup_dirs = list(backup_base.iterdir())

    assert len(backup_dirs) == 1
    assert (backup_dirs[0] / "docker-compose.yml").read_text(encoding="utf-8") == (
        "custom compose content\n"
    )
    assert "services:" in compose_path.read_text(encoding="utf-8")

    refreshed_env_content = env_path.read_text(encoding="utf-8")
    assert "PUBLIC_WEB_HOST=custom.local" in refreshed_env_content
    assert "CUSTOM_VAR=kept" in refreshed_env_content


def test_setup_local_deploy_regenerate_without_backup(tmp_path: Path) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost")

    setup_local_deploy(
        str(tmp_path),
        base_domain="localhost",
        regenerate=True,
        backup=False,
    )

    assert not (tmp_path / ".abi-backups").exists()


def _service_block(compose_text: str, service: str, next_service: str) -> str:
    start = compose_text.index(f"\n  {service}:")
    end = compose_text.index(f"\n  {next_service}:", start)
    return compose_text[start:end]


def test_setup_local_deploy_hardens_fuseki_for_reliability(tmp_path: Path) -> None:
    # Guards that `abi deploy local` (and therefore `--regenerate`, which re-renders
    # this same template) carries the Fuseki reliability hardening into a
    # deployment's compose, so existing deployments can be patched by regenerating.
    setup_local_deploy(str(tmp_path), base_domain="localhost")

    compose_text = (tmp_path / "docker-compose.yml").read_text(encoding="utf-8")
    fuseki = _service_block(compose_text, "fuseki", "fuseki-compact")
    lines = [line.strip() for line in fuseki.splitlines()]

    # Built from .deploy/docker/fuseki, never pulled: stain/jena-fuseki is
    # Fuseki 5.1.0, which fails every request after 65535 queries.
    assert not any(line.startswith("image:") for line in lines)
    assert "context: ./.deploy/docker/fuseki" in lines

    # Heap + memory caps so an OOM can't Docker-kill the JVM mid-write (the
    # unclean kill that corrupts TDB2).
    assert "mem_limit: 4g" in fuseki
    assert "JVM_ARGS=-Xmx2g" in fuseki

    # Healthcheck probes the dataset, not just the web root, so a broken TDB2
    # dataset marks the container unhealthy instead of falsely reporting ready.
    assert "/ds/query?query=ASK" in fuseki
    assert "start_period: 20s" in fuseki

    # pull_policy: always removed (the explanatory comment mentions it, so assert
    # on real directive lines rather than a naive substring check).
    assert not any(line.startswith("pull_policy") for line in lines)

    # The TDB2 backup/compaction helper ships into the deployment's .deploy/.
    backup_script = tmp_path / ".deploy" / "docker" / "fuseki" / "backup.sh"
    assert backup_script.exists()
    assert "--compact" in backup_script.read_text(encoding="utf-8")


def test_setup_local_deploy_builds_a_fuseki_without_the_read_lock_leak(
    tmp_path: Path,
) -> None:
    # Fuseki 5.1.0 leaks one TDB2 read lock per query (apache/jena#2755, fixed
    # in 5.2.0); the deployment builds 5.6.0 from a checked download.
    setup_local_deploy(str(tmp_path), base_domain="localhost")
    fuseki_dir = tmp_path / ".deploy" / "docker" / "fuseki"

    dockerfile = (fuseki_dir / "Dockerfile").read_text(encoding="utf-8")
    version = re.search(
        r"^ARG FUSEKI_VERSION=(\d+)\.(\d+)\.(\d+)$", dockerfile, re.MULTILINE
    )
    assert version is not None
    assert tuple(int(part) for part in version.groups()) >= (5, 2, 0)
    assert re.search(r"^ARG FUSEKI_SHA512=[0-9a-f]{128}$", dockerfile, re.MULTILINE)
    assert "sha512sum -c -" in dockerfile
    assert "COPY --chmod=755 fuseki-server-launcher.sh /jena-fuseki/fuseki-server" in (
        dockerfile
    )

    # The launcher turns off Shiro session storage, which a 5.1-era shiro.ini
    # enables and Fuseki 5.6 (no session manager) answers with HTTP 500.
    launcher = (fuseki_dir / "fuseki-server-launcher.sh").read_text(encoding="utf-8")
    assert launcher.startswith("#!/bin/bash\n")
    assert (
        "securityManager.subjectDAO.sessionStorageEvaluator.sessionStorageEnabled = false"
        in launcher
    )
    assert 'exec /jena-fuseki/fuseki-server.dist "$@"' in launcher


def test_setup_local_deploy_ships_a_nats_config_raising_max_payload_to_8mb(
    tmp_path: Path,
) -> None:
    """nats-server's 1 MB default is the ceiling for one RPC reply; there is
    no CLI flag for it, so the compose service must mount a nats.conf and
    pass it with -c. Anything above 8 MB should stream or return a storage
    reference rather than grow this limit."""
    setup_local_deploy(str(tmp_path), base_domain="localhost")

    compose_content = (tmp_path / "docker-compose.yml").read_text(encoding="utf-8")
    nats_conf = tmp_path / ".deploy/docker/nats/nats.conf"

    assert nats_conf.exists()
    assert "max_payload: 8MB" in nats_conf.read_text(encoding="utf-8")
    nats_block = compose_content.split("\n  nats:", 1)[1].split("\n  redis:", 1)[0]
    assert "exec nats-server -c /etc/nats/nats.conf" in nats_block
    assert "./.deploy/docker/nats/nats.conf:/etc/nats/nats.conf:ro" in nats_block


def test_setup_local_deploy_ships_the_jaeger_config_of_the_repository(
    tmp_path: Path,
) -> None:
    """The local stack's Jaeger reads the same config as the repository's:
    Badger on the jaeger_data volume, spans kept 7 days."""
    setup_local_deploy(str(tmp_path), base_domain="localhost")
    repo_root = Path(__file__).resolve().parents[5]

    shipped = tmp_path / ".deploy/docker/jaeger/jaeger.yaml"
    assert shipped.read_text(encoding="utf-8") == (
        repo_root / ".deploy/docker/jaeger/jaeger.yaml"
    ).read_text(encoding="utf-8")
    compose = yaml.safe_load((tmp_path / "docker-compose.yml").read_text())
    jaeger = compose["services"]["jaeger"]
    assert (
        "./.deploy/docker/jaeger/jaeger.yaml:/etc/jaeger/jaeger.yaml:ro"
        in (jaeger["volumes"])
    )
    assert "jaeger_data" in compose["volumes"]


# The retired shared deployment key, spelled in two parts so that
# `git grep -i` for its name finds only the decision text (libs/naas-abi-cli/AGENTS.md).
RETIRED_KEY = "ABI_API" + "_KEY"


def _env_values(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key] = value
    return values


def test_setup_local_deploy_makes_no_admin_password(tmp_path: Path) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost")

    values = _env_values(tmp_path / ".env")
    # No config.local.yaml here to read the administrator from.
    assert values["NEXUS_USER_ADMIN_EMAIL"] == ""
    # The admin signs in at the identity provider with a mailed code.
    assert not [
        key for key in values if key.startswith("NEXUS_USER_") and "PASSWORD" in key
    ]
    for content in (
        (tmp_path / ".env").read_text(),
        (tmp_path / "docker-compose.yml").read_text(),
    ):
        assert "Admin1234!" not in content
        assert RETIRED_KEY not in content


@pytest.mark.parametrize("regenerate", [False, True])
def test_an_existing_line_of_the_retired_key_is_kept(
    tmp_path: Path, regenerate: bool
) -> None:
    """`abi deploy local` generates no shared deployment key, and does not
    delete the line a person wrote."""
    (tmp_path / ".env").write_text(f"{RETIRED_KEY}=keep-me\n", encoding="utf-8")

    setup_local_deploy(str(tmp_path), base_domain="localhost", regenerate=regenerate)

    text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert text.count(f"{RETIRED_KEY}=") == 1
    assert _env_values(tmp_path / ".env")[RETIRED_KEY] == "keep-me"


def test_regenerating_does_not_bring_a_password_back(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "NEXUS_USER_ADMIN_PASSWORD=Admin1234!\n"
        "NEXUS_USER_ADMIN_EXAMPLE_COM_PASSWORD=Admin1234!\n",
        encoding="utf-8",
    )

    setup_local_deploy(
        str(tmp_path), base_domain="localhost", regenerate=True, backup=False
    )

    values = _env_values(tmp_path / ".env")
    # No config.local.yaml here to read the administrator from.
    assert values["NEXUS_USER_ADMIN_EMAIL"] == ""
    assert "NEXUS_USER_ADMIN_PASSWORD" not in values
    assert "NEXUS_USER_ADMIN_EXAMPLE_COM_PASSWORD" not in values


NATS_USERS = {
    "engine": "NATS_ENGINE_PASSWORD",
    "auth": "NATS_AUTH_PASSWORD",
    "sys": "NATS_SYSTEM_PASSWORD",
}
# What the broker container needs from .env: the passwords and the callout's
# trusted key.
BROKER_ENV = (*NATS_USERS.values(), "NATS_AUTH_CALLOUT_ISSUER")
MONITORING_LINE = 'http: "nats-monitor:8222"\n'
WEBSOCKET_PORT_LINE = "  port: 8080\n"


def _nats_service(compose: Path) -> dict:
    return yaml.safe_load(compose.read_text(encoding="utf-8"))["services"]["nats"]


def _nats_guard(service: dict) -> str:
    entrypoint, flag, script = service["command"]
    assert (entrypoint, flag) == ("sh", "-c")
    # Compose turns $$ into $ before the shell sees it.
    return script.replace("$$", "$")


def test_setup_local_deploy_generates_the_broker_passwords(tmp_path: Path) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost")

    env = _env_values(tmp_path / ".env")

    for key in NATS_USERS.values():
        assert len(env[key]) >= 32
    assert env["NATS_AUTH_CALLOUT_ISSUER"].startswith("A")


def test_the_broker_requires_a_password_and_listens_on_localhost(
    tmp_path: Path,
) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost")
    repo_root = Path(__file__).resolve().parents[5]

    for root in (repo_root, tmp_path):
        service = _nats_service(root / "docker-compose.yml")
        conf = (root / ".deploy/docker/nats/nats.conf").read_text(encoding="utf-8")
        for user, key in NATS_USERS.items():
            assert f"{{ user: {user}, password: ${key}" in conf
        assert "issuer: $NATS_AUTH_CALLOUT_ISSUER" in conf
        # The warden's user is in the system account, exempt from the callout.
        assert "auth_users: [ engine, auth, sys ]" in conf
        assert "system_account: SYS" in conf
        for key in BROKER_ENV:
            assert f"{key}=${{{key}:-}}" in service["environment"]
        assert all(port.startswith("127.0.0.1:") for port in service["ports"])
        assert (
            _nats_guard(service)
            .rstrip()
            .endswith("exec nats-server -c /etc/nats/nats.conf -js -sd /data")
        )


@pytest.mark.parametrize("missing", BROKER_ENV)
def test_the_broker_does_not_start_without_a_password(tmp_path: Path, missing) -> None:
    """nats-server takes an empty $VAR as an empty password: anyone could log in."""
    setup_local_deploy(str(tmp_path), base_domain="localhost")
    env = {key: "p" * 32 for key in BROKER_ENV} | {missing: ""}

    result = subprocess.run(
        ["sh", "-c", _nats_guard(_nats_service(tmp_path / "docker-compose.yml"))],
        env={"PATH": os.environ["PATH"], **env},
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )

    assert result.returncode == 1
    assert missing in result.stderr


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def _generated_broker(tmp_path: Path):
    """nats-server on the generated nats.conf; yields (client port, WebSocket
    port, .env). The monitoring address is a compose network alias, which
    this host does not resolve, and the WebSocket port moves to a free one: the
    rest of the file runs as generated."""
    setup_local_deploy(str(tmp_path), base_domain="localhost")
    env = _env_values(tmp_path / ".env")
    port, ws_port = _free_port(), _free_port()
    generated = (tmp_path / ".deploy/docker/nats/nats.conf").read_text(encoding="utf-8")
    assert WEBSOCKET_PORT_LINE in generated
    conf = tmp_path / "nats.conf"
    conf.write_text(
        generated.replace(MONITORING_LINE, "").replace(
            WEBSOCKET_PORT_LINE, f"  port: {ws_port}\n"
        ),
        encoding="utf-8",
    )
    server = subprocess.Popen(
        [
            str(shutil.which("nats-server")),
            "-c",
            str(conf),
            "-a",
            "127.0.0.1",
            "-p",
            str(port),
            "-js",
            "-sd",
            str(tmp_path / "jetstream"),
        ],
        env={**os.environ, **{key: env[key] for key in BROKER_ENV}},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 5
        for ready in (port, ws_port):
            while True:
                try:
                    socket.create_connection(("127.0.0.1", ready), timeout=0.1).close()
                    break
                except OSError:
                    assert server.poll() is None, (
                        "nats-server refused the generated nats.conf"
                    )
                    assert time.monotonic() < deadline
                    time.sleep(0.05)
        yield port, ws_port, env
    finally:
        server.terminate()
        server.wait(timeout=5)


@pytest.mark.skipif(
    shutil.which("nats-server") is None, reason="nats-server not installed"
)
def test_the_generated_broker_admits_only_its_users(tmp_path: Path) -> None:
    import nats
    from nats.errors import Error as NATSError

    async def connect(port: int, credentials: str):
        return await nats.connect(
            f"nats://{credentials}127.0.0.1:{port}",
            allow_reconnect=False,
            connect_timeout=2,
        )

    async def scenario(port: int, env: dict[str, str]) -> None:
        # Nobody answers the callout here: only the static users get in.
        for credentials in (
            "",
            "engine:wrong@",
            f"intruder:{env['NATS_ENGINE_PASSWORD']}@",
        ):
            with pytest.raises((NATSError, TimeoutError)):
                await connect(port, credentials)
        for user, key in NATS_USERS.items():
            nc = await connect(port, f"{user}:{env[key]}@")
            if (
                user == "engine"
            ):  # the engine reaches JetStream; auth answers callouts only
                await nc.jetstream().account_info()
            await nc.close()

    with _generated_broker(tmp_path) as (port, _, env):
        asyncio.run(scenario(port, env))


def _upgrade(port: int, origin: str | None) -> str:
    """The status line nats-server answers a WebSocket upgrade with."""
    headers = [
        "GET /nats HTTP/1.1",
        f"Host: 127.0.0.1:{port}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==",
        "Sec-WebSocket-Version: 13",
    ]
    if origin is not None:
        headers.append(f"Origin: {origin}")
    with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
        sock.sendall(("\r\n".join(headers) + "\r\n\r\n").encode())
        return sock.recv(4096).decode(errors="replace").split("\r\n", 1)[0]


@pytest.mark.skipif(
    shutil.which("nats-server") is None, reason="nats-server not installed"
)
def test_the_generated_listener_refuses_a_cross_origin_upgrade(tmp_path: Path) -> None:
    """A machine's client sends no Origin: it gets the upgrade. A web page of
    another origin does not."""
    with _generated_broker(tmp_path) as (_, ws_port, _env):
        assert " 101 " in _upgrade(ws_port, None)
        assert " 101 " not in _upgrade(ws_port, "https://elsewhere.example")
        assert " 403 " in _upgrade(ws_port, "https://elsewhere.example")


def _site(caddyfile: str, address: str) -> str:
    """The body of the Caddyfile site block that starts with ``address``."""
    body = caddyfile.split(address + " {", 1)[1]
    depth, end = 1, 0
    for end, char in enumerate(body):
        depth += {"{": 1, "}": -1}.get(char, 0)
        if depth == 0:
            break
    return body[:end]


def test_the_websocket_listener_is_served_by_the_edge_and_on_no_host_port(
    tmp_path: Path,
) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost", nats=True)
    repo_root = Path(__file__).resolve().parents[5]

    for root in (repo_root, tmp_path):
        conf = (root / ".deploy/docker/nats/nats.conf").read_text(encoding="utf-8")
        listener = conf.split("\nwebsocket {\n", 1)[1].split("\n}", 1)[0]
        assert WEBSOCKET_PORT_LINE.strip() in listener
        # TLS ends at the edge; browsers of another origin get no upgrade.
        assert "no_tls: true" in listener
        assert "same_origin: true" in listener
        assert "handshake_timeout:" in listener
        # Published on no host port: the client port alone, on localhost.
        service = _nats_service(root / "docker-compose.yml")
        assert service["ports"] == ["127.0.0.1:4222:4222"]
        api = _site(
            (root / ".deploy/docker/Caddyfile").read_text(encoding="utf-8"),
            "{$PUBLIC_API_HOST:api.localhost}",
        )
        assert "@nats path /nats" in api
        assert "reverse_proxy @nats nats:8080" in api
        # The API's body limit matches its own routes only.
        assert "@api_routes path /api/*" in api


@pytest.mark.parametrize("nats", [True, False])
def test_the_static_users_log_in_on_the_client_port_only(
    tmp_path: Path, nats: bool
) -> None:
    """engine, auth and sys skip the auth callout, whose listener rule keeps
    every other key but a machine's off the WebSocket listener: nats.conf
    keeps them off it."""
    setup_local_deploy(str(tmp_path), base_domain="localhost", nats=nats)
    repo_root = Path(__file__).resolve().parents[5]

    for root in (repo_root, tmp_path):
        conf = (root / ".deploy/docker/nats/nats.conf").read_text(encoding="utf-8")
        users = re.findall(r"^\s*\{ user: (\w+), .*\}\s*$", conf, re.MULTILINE)
        assert sorted(users) == sorted(NATS_USERS)
        for user in NATS_USERS:
            (line,) = [
                found
                for found in conf.splitlines()
                if found.strip().startswith(f"{{ user: {user},")
            ]
            assert 'allowed_connection_types: ["STANDARD"]' in line, line


def test_a_classic_stack_serves_no_broker_websocket(tmp_path: Path) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost", nats=False)
    caddyfile = (tmp_path / ".deploy/docker/Caddyfile").read_text(encoding="utf-8")
    assert "/nats" not in caddyfile


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write any file")
def test_a_root_owned_env_stops_the_deploy_before_it_writes(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("A=1\n")
    env.chmod(0o444)

    with pytest.raises(click.ClickException, match="chown"):
        setup_local_deploy(str(tmp_path), base_domain="localhost", nats=False)

    assert not (tmp_path / "docker-compose.yml").exists()


def _assert_mcp_server_is_opt_in_and_keyless(service: dict) -> None:
    """Started only with the ``mcp`` profile; each caller brings their own key."""
    assert service["profiles"] == ["mcp"]
    names = [str(item).split("=", 1)[0] for item in service["environment"]]
    assert RETIRED_KEY not in names
    assert "MCP_HOST" in names


def test_the_mcp_server_keeps_off_by_default_and_holds_no_key(tmp_path: Path) -> None:
    setup_local_deploy(str(tmp_path), base_domain="localhost", nats=True)
    service = _services(tmp_path / "docker-compose.yml")["mcp-server"]

    _assert_mcp_server_is_opt_in_and_keyless(service)
    assert "MCP_ALLOWED_HOSTS=127.0.0.1:*,localhost:*" in service["environment"]
