"""What the coding stack keeps apart: workspaces and CI jobs run on networks of
their own, with no data service on them, coderd and the CI runner reach Docker
only through their guard (no stack hands the host's Docker socket to them or to
anything users drive), Coder has an owner before anything reaches it, and the
workspace template keeps the editor on the container's loopback and the
system's trust store as it is. The repository's own stack runs no coding
service and keeps its edge on this machine."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import jinja2
import pytest
import yaml

from naas_abi_cli.cli.deploy.dokploy import _CODING_FILES
from naas_abi_cli.cli.deploy.images import stack_images
from naas_abi_cli.cli.deploy.local import outdated_stack, setup_local_deploy

REPO = Path(__file__).resolve().parents[5]
TEMPLATES = Path(__file__).resolve().parent / "templates"
CODER_TEMPLATES = [
    REPO / ".deploy/docker/coder_prototype/template/main.tf",
    REPO / ".deploy/docker/coder_prototype/slides_template/main.tf",
]
DATA_SERVICES = {
    "postgres",
    "fuseki",
    "qdrant",
    "redis",
    "minio",
    "nats",
    "mcp-server",
    "rabbitmq",
    "dagster",
}


HOST_SOCKET = "/var/run/docker.sock"
GUARDS = {"coder-docker", "ci-docker"}
# The one-shot that execs Forgejo's CLI at deploy time: a fixed script.
SOCKET_HOLDERS = GUARDS | {"coding-init"}
GUARD_SOURCE = TEMPLATES / "coding/docker/docker-guard/guard.py"


def _socket_holders(services: dict) -> set[str]:
    return {
        name
        for name, service in services.items()
        if any(HOST_SOCKET in str(volume) for volume in service.get("volumes") or [])
    }


def _environment(service: dict) -> dict[str, str]:
    env = service.get("environment") or {}
    if isinstance(env, list):
        return dict(str(item).split("=", 1) for item in env)
    return {key: str(value) for key, value in env.items()}


def _caddy_upstreams(caddyfile: str) -> set[str]:
    return set(re.findall(r"reverse_proxy\s+([A-Za-z0-9_.-]+):\d+", caddyfile))


def _members(services: dict, network: str) -> set[str]:
    return {
        name
        for name, service in services.items()
        if network in (service.get("networks") or [])
    }


@pytest.fixture
def local(tmp_path: Path) -> dict:
    project = tmp_path / "acme"
    project.mkdir()
    setup_local_deploy(
        str(project), base_domain="localhost", include_coding=True, nats=True
    )
    env = dict(
        line.split("=", 1)
        for line in (project / ".env").read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.startswith("#")
    )
    return {
        "project": project,
        "env": env,
        "services": yaml.safe_load((project / "docker-compose.yml").read_text())[
            "services"
        ],
        "runner": yaml.safe_load(
            (project / ".deploy/docker/act-runner-config.yaml").read_text()
        ),
    }


def _dokploy(coding: bool = True) -> dict:
    text = (TEMPLATES / "dokploy/docker-compose.dokploy.yml").read_text(
        encoding="utf-8"
    )
    return yaml.safe_load(
        jinja2.Template(text).render(
            IMAGES=stack_images(),
            NATS=True,
            INCLUDE_CODING=coding,
            CODER_WILDCARD_CERT=False,
            DISCOVERY_PROJECT="p",
            SECRETS_DIR="/s",
            SECRETS_SETUP="true",
            CODING_SECRETS_DIR="/c",
            CODING_SECRETS_FILE="/c/coding.env",
        )
    )


def test_coding_workspaces_keep_off_the_data_services_network(local: dict) -> None:
    assert local["env"]["CODING_WORKSPACE_DOCKER_NETWORK"] == "acme_coding"
    services = local["services"]
    assert (
        "CODING_WORKSPACE_DOCKER_NETWORK=${CODING_WORKSPACE_DOCKER_NETWORK}"
        in services["abi"]["environment"]
    )
    # Forgejo, coderd, and the API (which calls each workspace's sidecar).
    assert _members(services, "coding") == {"abi", "coder", "forgejo"}


def test_ci_jobs_keep_to_forgejo_without_the_docker_socket(local: dict) -> None:
    container = local["runner"]["container"]
    assert container["network"] == "acme_ci"
    assert container["docker_host"] == "-"
    assert container["valid_volumes"] == []
    assert container["privileged"] is False
    assert _members(local["services"], "ci") == {"act-runner", "forgejo"}


def test_coder_keeps_its_owner_before_anyone_reaches_it(local: dict) -> None:
    services = local["services"]
    coder = services["coder"]
    assert coder["depends_on"]["coder-owner"] == {
        "condition": "service_completed_successfully"
    }
    script = services["coder-owner"]["entrypoint"][2].replace("$$", "$")
    assert "--http-address 127.0.0.1:7080" in script
    assert "/api/v2/users/first" in script
    assert all(
        port.startswith("127.0.0.1:")
        for port in services["coder-owner"].get("ports") or []
    )
    # The bootstrap that runs once Coder is up never makes an owner.
    bootstrap = (local["project"] / ".deploy/docker/bootstrap-coding.sh").read_text(
        encoding="utf-8"
    )
    assert "users/first" not in bootstrap

    assert services["coder-owner"]["environment"]["CODER_PROVISIONER_DAEMONS"] == "0"
    assert "coder_data:/home/coder" in services["coder-owner"]["volumes"]


def test_coder_owner_keeps_to_its_first_run(tmp_path: Path, local: dict) -> None:
    """The one-shot runs coderd once: with the marker in Coder's volume, it
    only hands the volume to Coder's user and exits; without credentials it
    refuses."""
    script = local["services"]["coder-owner"]["entrypoint"][2].replace("$$", "$")
    home = tmp_path / "home"
    home.mkdir()
    runnable = script.replace("/home/coder", str(home)).replace("chown", "true")
    # Stop before coderd: what runs up to it is the marker check and the guard.
    guard = runnable.split("\n/opt/coder server", 1)[0] + "\nexit 7\n"
    env = {"PATH": os.environ["PATH"]}
    for email, password, code in (("", "p", 1), ("a@b.c", "", 1), ("a@b.c", "p", 7)):
        result = subprocess.run(
            ["sh", "-c", guard],
            env={**env, "CODER_ADMIN_EMAIL": email, "CODER_ADMIN_PASSWORD": password},
            capture_output=True,
            check=False,
        )
        assert result.returncode == code
    (home / ".abi-coder-owner").touch()
    marked = subprocess.run(
        ["sh", "-c", guard], env=env, capture_output=True, text=True, check=False
    )
    assert marked.returncode == 0
    assert "Coder owner exists" in marked.stdout


def test_bootstrap_keeps_the_workspace_template_current(local: dict) -> None:
    bootstrap = (local["project"] / ".deploy/docker/bootstrap-coding.sh").read_text(
        encoding="utf-8"
    )
    # A template whose content changed is pushed again, as a new version.
    assert "sha256sum" in bootstrap
    assert (
        'if [ "${TPL_COUNT:-0}" != "0" ] && [ "$TPL_PUSHED" = "$TPL_HASH" ]; then'
        in bootstrap
    )
    assert 'replace_env CODER_TEMPLATE_SHA256 "$TPL_HASH"' in bootstrap


def test_upgrade_keeps_an_older_coding_stack_until_it_regenerates(
    tmp_path: Path,
) -> None:
    import click

    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  coder:\n    image: ghcr.io/coder/coder:v2.34.1\n    user: root\n"
    )
    (tmp_path / ".deploy").mkdir()
    with pytest.raises(click.ClickException, match="--regenerate"):
        setup_local_deploy(
            str(tmp_path), base_domain="localhost", include_coding=True, nats=True
        )


@pytest.mark.parametrize("stack", ["local", "dokploy"])
def test_coder_keeps_its_docker_access_narrow(local: dict, stack: str) -> None:
    services = local["services"] if stack == "local" else _dokploy()["services"]
    coder = services["coder"]
    assert "user" not in coder
    assert not any(
        "docker.sock" in str(volume) for volume in coder.get("volumes") or []
    )
    env = coder["environment"]
    assert env["DOCKER_HOST"] == "tcp://coder-docker:2375"
    # The guard creates workspaces on the coding network only, never
    # privileged or with a host path, and execs into nothing.
    guard = _environment(services["coder-docker"])
    assert guard["DOCKER_GUARD_NAME"] == (
        "acme-coder" if stack == "local" else "${ABI_STACK_NAME}-coder"
    )
    assert guard["DOCKER_GUARD_NETWORKS"] == (
        "${CODING_WORKSPACE_DOCKER_NETWORK:?run abi deploy local --coding}"
        if stack == "local"
        else "${ABI_STACK_NAME}-coding"
    )
    assert guard.get("DOCKER_GUARD_EXEC", "0") == "0"
    # No workspace joins another's network namespace (its loopback).
    assert guard.get("DOCKER_GUARD_SHARED_NETNS", "0") == "0"
    assert {"coder", "forgejo", "abi"} <= set(
        guard["DOCKER_GUARD_RESERVED_NAMES"].split(",")
    )
    assert "DOCKER_GUARD_BUILD_TAG_PREFIX" not in guard
    assert _members(services, "coder-docker") == {"coder", "coder-docker"}
    # No two workspaces share a network (finding Cn4): each gets its own, a
    # /28 of the pool, which only the services on the coding network join.
    assert guard["DOCKER_GUARD_WORKSPACE_SUBNETS"] == (
        "${CODING_WORKSPACE_SUBNETS:-10.213.0.0/16}"
    )
    assert guard["DOCKER_GUARD_HUBS"] == "coder,forgejo,abi"
    assert _members(services, "coding") == {"coder", "forgejo", "abi"}


STACKS = ["root", "local", "local:no-coding", "dokploy", "dokploy:no-coding"]


@pytest.fixture
def stacks(local: dict, tmp_path: Path) -> dict[str, dict]:
    plain = tmp_path / "plain"
    plain.mkdir()
    setup_local_deploy(
        str(plain), base_domain="localhost", include_coding=False, nats=True
    )
    return {
        "root": yaml.safe_load((REPO / "docker-compose.yml").read_text()),
        "local": yaml.safe_load((local["project"] / "docker-compose.yml").read_text()),
        "local:no-coding": yaml.safe_load((plain / "docker-compose.yml").read_text()),
        "dokploy": _dokploy(),
        "dokploy:no-coding": _dokploy(coding=False),
    }


@pytest.mark.parametrize("stack", STACKS)
def test_only_the_docker_guards_hold_the_host_socket(stacks: dict, stack: str) -> None:
    services = stacks[stack]["services"]
    holders = _socket_holders(services)
    assert holders <= SOCKET_HOLDERS
    if stack == "root" or stack.endswith("no-coding"):
        assert holders == set()
        return
    for name in GUARDS:
        guard = services[name]
        assert guard["command"] == ["python", "/guard.py"]
        assert guard["image"].startswith("python:3.13-alpine@sha256:")
        assert any(str(v).endswith(":/guard.py:ro") for v in guard["volumes"])
        assert guard["read_only"] is True
        assert guard["cap_drop"] == ["ALL"]
        assert guard["security_opt"] == ["no-new-privileges:true"]
        # On its own internal network, with its one client.
        assert list(guard["networks"]) == [name]
        assert stacks[stack]["networks"][name]["internal"] is True
        assert not guard.get("ports")


@pytest.mark.parametrize("stack", ["local", "dokploy"])
def test_ci_jobs_reach_docker_only_through_their_guard(local: dict, stack: str) -> None:
    doc = (
        yaml.safe_load((local["project"] / "docker-compose.yml").read_text())
        if stack == "local"
        else _dokploy()
    )
    services = doc["services"]
    runner = services["act-runner"]
    assert not any(HOST_SOCKET in str(v) for v in runner.get("volumes") or [])
    assert _environment(runner)["DOCKER_HOST"] == "tcp://ci-docker:2375"
    assert runner["image"].startswith("gitea/act_runner:0.6.1@sha256:")
    assert set(runner["networks"]) == {"ci", "ci-docker"}
    assert _members(services, "ci-docker") == {"act-runner", "ci-docker"}
    guard = _environment(services["ci-docker"])
    assert guard == {
        "DOCKER_GUARD_NAME": "acme-ci" if stack == "local" else "${ABI_STACK_NAME}-ci",
        "DOCKER_GUARD_NETWORKS": "acme_ci"
        if stack == "local"
        else "${ABI_STACK_NAME}-ci",
        "DOCKER_GUARD_EXEC": "1",
        "DOCKER_GUARD_BUILD_TAG_PREFIX": "act-",
        "DOCKER_GUARD_SCRATCH_VOLUMES": "act-toolcache",
        "DOCKER_GUARD_RESERVED_NAMES": (
            "forgejo,act-runner"
            if stack == "local"
            else "forgejo,act-runner,${ABI_STACK_NAME}-forgejo"
        ),
        "DOCKER_GUARD_VOLUME_SCOPE": "^GITEA-ACTIONS-TASK-[A-Za-z0-9]+-",
        "DOCKER_GUARD_SHARED_NETNS": "1",
    }


def test_ci_jobs_rebuild_their_docker_actions(local: dict) -> None:
    # An action image another repository built is never reused, and no other
    # job of the stack runs meanwhile: act names the image after the action's
    # path only, so a concurrent job could re-tag it between build and run.
    runner = yaml.safe_load(_dokploy()["configs"]["act_runner_config"]["content"])
    for config in (local["runner"], runner):
        assert config["container"]["force_rebuild"] is True
        assert config["runner"]["capacity"] == 1


def test_the_runner_takes_jobs_of_the_coding_organization_only(local: dict) -> None:
    bootstrap = (local["project"] / ".deploy/docker/bootstrap-coding.sh").read_text(
        encoding="utf-8"
    )
    registrations = re.findall(r"actions register[^\n]*", bootstrap)
    assert registrations
    assert all('--scope "$FORGEJO_ORG"' in line for line in registrations)


def test_both_stacks_ship_the_guard_they_mount(local: dict) -> None:
    source = GUARD_SOURCE.read_text(encoding="utf-8")
    rendered = local["project"] / ".deploy/docker/docker-guard/guard.py"
    assert rendered.read_text(encoding="utf-8") == source
    # Dokploy renders the same file, with Jinja's strict undefined values.
    assert "docker/docker-guard/guard.py" in _CODING_FILES
    strict = jinja2.Template(
        source, undefined=jinja2.StrictUndefined, keep_trailing_newline=True
    )
    assert strict.render() == source


def test_an_older_coding_stack_regenerates_before_ci_runs_behind_the_guard() -> None:
    older = "services:\n  coder:\n    image: x\n  coder-owner:\n    image: x\n  act-runner:\n    volumes:\n      - /var/run/docker.sock:/var/run/docker.sock\n"
    assert any("Docker" in line for line in outdated_stack(older))


@pytest.mark.parametrize("stack", STACKS)
def test_coder_never_starts_without_its_owner(stacks: dict, stack: str) -> None:
    services = stacks[stack]["services"]
    if "coder" in services:
        assert services["coder"]["depends_on"]["coder-owner"] == {
            "condition": "service_completed_successfully"
        }


def test_the_repository_stack_runs_no_coding_service() -> None:
    services = yaml.safe_load((REPO / "docker-compose.yml").read_text())["services"]
    assert not {"coder", "coder-owner", "forgejo", "act-runner"} & set(services)


def test_the_repository_stack_keeps_its_edge_on_this_machine() -> None:
    """Its Nexus is the development server (next dev) and its engine mounts the
    checkout: Caddy answers on this machine only."""
    services = yaml.safe_load((REPO / "docker-compose.yml").read_text())["services"]
    assert services["caddy"]["ports"] == ["127.0.0.1:80:80", "127.0.0.1:443:443"]


def test_the_repository_caddy_routes_only_to_services_started_by_default() -> None:
    services = yaml.safe_load((REPO / "docker-compose.yml").read_text())["services"]
    caddyfile = (REPO / ".deploy/docker/Caddyfile").read_text(encoding="utf-8")
    upstreams = _caddy_upstreams(caddyfile)
    assert upstreams == {"nexus-web", "abi"}
    assert all(not services[name].get("profiles") for name in upstreams)


@pytest.mark.parametrize("coding", [True, False])
def test_the_local_caddy_routes_only_to_services_of_its_stack(
    tmp_path: Path, coding: bool
) -> None:
    project = tmp_path / "acme"
    project.mkdir()
    setup_local_deploy(
        str(project), base_domain="localhost", include_coding=coding, nats=True
    )
    services = yaml.safe_load((project / "docker-compose.yml").read_text())["services"]
    upstreams = _caddy_upstreams(
        (project / ".deploy/docker/Caddyfile").read_text(encoding="utf-8")
    )
    assert upstreams <= {name for name, s in services.items() if not s.get("profiles")}
    assert ({"coder", "forgejo"} <= upstreams) is coding


def test_no_dead_template_listens_on_every_interface() -> None:
    cli = Path(__file__).resolve().parents[1]
    assert not (cli / "setup/headscale/templates").exists()
    assert not (TEMPLATES / "local/docker/oxigraph-proxy").exists()
    assert not (REPO / ".deploy/docker/oxigraph-proxy").exists()
    # The Coder prototype's stack (root, the socket, 0.0.0.0) is gone; the
    # workspace templates bootstrap-coding.sh pushes stay.
    prototype = REPO / ".deploy/docker/coder_prototype"
    assert not (prototype / "docker-compose.yml").exists()
    assert all(path.exists() for path in CODER_TEMPLATES)


def test_dokploy_coding_stack_keeps_its_own_networks() -> None:
    doc = _dokploy()
    services = doc["services"]
    assert (
        "CODING_WORKSPACE_DOCKER_NETWORK=${ABI_STACK_NAME}-coding"
        in services["abi"]["environment"]
    )
    assert _members(services, "coding") == {"abi", "coder", "forgejo"}
    assert _members(services, "ci") == {"act-runner", "forgejo"}
    assert doc["networks"]["coder-docker"]["internal"] is True
    runner = yaml.safe_load(doc["configs"]["act_runner_config"]["content"])
    assert runner["container"]["network"] == "${ABI_STACK_NAME}-ci"
    assert runner["container"]["docker_host"] == "-"
    assert services["coder"]["depends_on"]["coder-owner"] == {
        "condition": "service_completed_successfully"
    }
    assert not (_members(services, "coding") | _members(services, "ci")) & DATA_SERVICES


def test_older_project_keeps_its_workspaces_off_the_stack_network(
    tmp_path: Path,
) -> None:
    project = tmp_path / "acme"
    project.mkdir()
    (project / ".env").write_text(
        "CODING_WORKSPACE_DOCKER_NETWORK=acme_abi-network\nCODER_ACCESS_URL=http://host.docker.internal:7080\n",
        encoding="utf-8",
    )
    setup_local_deploy(
        str(project), base_domain="localhost", include_coding=True, nats=True
    )
    env = (project / ".env").read_text(encoding="utf-8")
    assert "CODING_WORKSPACE_DOCKER_NETWORK=acme_coding\n" in env
    assert "CODER_ACCESS_URL=http://coder:7080\n" in env
    assert "acme_abi-network" not in env


@pytest.mark.parametrize("template", CODER_TEMPLATES, ids=["code-server", "slides"])
def test_workspace_template_keeps_the_editor_on_loopback(template: Path) -> None:
    text = template.read_text(encoding="utf-8")
    hosts = re.findall(r"code-server [^\n]*--host (\S+)", text)
    assert hosts == ["127.0.0.1"]


@pytest.mark.parametrize("template", CODER_TEMPLATES, ids=["code-server", "slides"])
def test_workspace_template_keeps_the_system_trust_store(template: Path) -> None:
    text = template.read_text(encoding="utf-8")
    assert "BEGIN CERTIFICATE" not in text
    assert "update-ca-certificates" not in text
    assert "ca-certificates/" not in text
    # No route to the host's own ports either.
    assert "host-gateway" not in text


@pytest.mark.parametrize("template", CODER_TEMPLATES, ids=["code-server", "slides"])
def test_workspace_template_answers_by_its_container_name(template: Path) -> None:
    """The API calls a workspace's sidecar by its container name: the guard
    refuses a hostname or alias that names anything else (#913's review: a
    workspace named after another's container answered for it). The template
    sets no hostname (Docker's is the short id): a hostname has 64 bytes at
    most, and `coder-<owner>-<workspace>` can have 71."""
    text = template.read_text(encoding="utf-8")
    block = re.search(
        r'resource "docker_container" "workspace" \{(.*?)\n\}', text, re.DOTALL
    )
    assert block is not None
    name = re.search(r"^\s*name\s*=\s*(\S+)\s*$", block.group(1), re.MULTILINE)
    assert name is not None and name.group(1) == "local.container_name"
    assert not re.search(r"^\s*(hostname|domainname)\s*=", block.group(1), re.MULTILINE)
    assert "aliases" not in block.group(1)
    assert re.search(
        r'container_name\s*=\s*"coder-\$\{data\.coder_workspace_owner\.me\.name\}-'
        r'\$\{lower\(data\.coder_workspace\.me\.name\)\}"',
        text,
    )


@pytest.mark.parametrize("template", CODER_TEMPLATES, ids=["code-server", "slides"])
def test_workspace_template_keeps_its_network_fixed(template: Path) -> None:
    text = template.read_text(encoding="utf-8")
    block = re.search(
        r'data "coder_parameter" "docker_network" \{(.*?)\n\}', text, re.DOTALL
    )
    assert block is not None
    assert re.search(r"mutable\s*=\s*false", block.group(1))


def test_the_bootstrap_finds_the_services_of_its_own_project(
    local: dict, tmp_path: Path
) -> None:
    """coding-init hands Coder's and Forgejo's admin tokens to the container it
    finds: never one of another project, nor a job or workspace carrying a
    Compose label (the guard refuses those; this is the second lock)."""
    bootstrap = (local["project"] / ".deploy/docker/bootstrap-coding.sh").read_text(
        encoding="utf-8"
    )
    found = re.search(
        r"^stack_container\(\) \{\n.*?^\}\n", bootstrap, re.MULTILINE | re.DOTALL
    )
    assert found, "bootstrap-coding.sh defines stack_container()"
    assert "docker ps -q $NET_FILTER --filter label=com.docker.compose.service" not in (
        bootstrap
    )
    assert 'FJ_CID="$(stack_container forgejo)"' in bootstrap
    assert 'CODER_CID="$(stack_container coder)"' in bootstrap
    stub = tmp_path / "bin"
    stub.mkdir()
    calls = tmp_path / "calls"
    (stub / "docker").write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> {calls}\n'
        'case "$1" in\n'
        '  inspect) echo \'[{"Config":{"Labels":{"com.docker.compose.project":"acme"}}}]\' ;;\n'
        "  ps) echo c0ffee ;;\n"
        "esac\n"
    )
    (stub / "docker").chmod(0o755)
    script = found.group(0) + 'echo "found=$(stack_container coder)"\n'
    env = {"PATH": f"{stub}:{os.environ['PATH']}", "HOSTNAME": "self"}
    result = subprocess.run(
        ["sh", "-c", script], env=env, capture_output=True, text=True, check=False
    )
    assert "found=c0ffee" in result.stdout
    ps = [line for line in calls.read_text().splitlines() if line.startswith("ps")]
    assert ps == [
        (
            "ps -q --filter label=com.docker.compose.project=acme "
            "--filter label=com.docker.compose.service=coder"
        )
    ]
    # Its own project unknown: nothing is found, no token handed out.
    (stub / "docker").write_text(
        f'#!/bin/sh\necho "$*" >> {calls}\ncase "$1" in inspect) echo "[]" ;; ps) echo c0ffee ;; esac\n'
    )
    result = subprocess.run(
        ["sh", "-c", script], env=env, capture_output=True, text=True, check=False
    )
    assert "found=\n" in result.stdout or result.stdout.strip() == "found="


def test_each_stack_names_its_own_guards(tmp_path: Path) -> None:
    """A guard acts on what carries its name: with one name for every stack,
    one stack's Coder would read and write another stack's workspaces on the
    same Docker host."""
    names = {}
    for project in ("acme", "beta"):
        path = tmp_path / project
        path.mkdir()
        setup_local_deploy(
            str(path), base_domain="localhost", include_coding=True, nats=True
        )
        services = yaml.safe_load((path / "docker-compose.yml").read_text())["services"]
        names[project] = {
            name: _environment(services[name])["DOCKER_GUARD_NAME"] for name in GUARDS
        }
    assert names["acme"] == {"coder-docker": "acme-coder", "ci-docker": "acme-ci"}
    assert names["beta"] == {"coder-docker": "beta-coder", "ci-docker": "beta-ci"}
    dokploy = _dokploy()["services"]
    assert {
        name: _environment(dokploy[name])["DOCKER_GUARD_NAME"] for name in GUARDS
    } == {
        "coder-docker": "${ABI_STACK_NAME}-coder",
        "ci-docker": "${ABI_STACK_NAME}-ci",
    }
    for guard_names in (*names.values(),):
        assert not set(guard_names.values()) & {"coder", "ci", ""}


def test_a_stack_whose_workspaces_share_a_network_regenerates_first() -> None:
    older = (
        "services:\n  coder:\n    image: x\n  coder-owner:\n    image: x\n"
        "  coder-docker:\n    environment:\n"
        '      DOCKER_GUARD_NAME: "acme-coder"\n'
    )
    assert any("share one network" in line for line in outdated_stack(older))
    current = (TEMPLATES / "local/docker-compose.yml").read_text(encoding="utf-8")
    assert not any("share one network" in line for line in outdated_stack(current))


def test_a_stack_with_the_shared_guard_names_regenerates_first() -> None:
    older = (
        "services:\n  coder:\n    image: x\n  coder-owner:\n    image: x\n"
        "  act-runner:\n    image: x\n  ci-docker:\n    environment:\n"
        '      DOCKER_GUARD_NAME: "ci"\n'
    )
    assert any("guard" in line for line in outdated_stack(older))


# -- Hn10: the admin tokens abi holds ----------------------------------------------

BOOTSTRAP = TEMPLATES / "coding/docker/bootstrap-coding.sh"
COMPOSE_FILES = [
    TEMPLATES / "local/docker-compose.yml",
    TEMPLATES / "dokploy/docker-compose.dokploy.yml",
]
DAY_NS = 86400 * 1_000_000_000


def test_the_forgejo_admin_token_holds_only_the_scopes_abi_uses() -> None:
    bootstrap = BOOTSTRAP.read_text(encoding="utf-8")
    assert "--scopes all" not in bootstrap
    assert (
        "--scopes write:admin,write:organization,write:repository,write:issue,read:user"
        in bootstrap
    )


@pytest.mark.parametrize("compose", COMPOSE_FILES, ids=["local", "dokploy"])
def test_coder_admin_tokens_live_thirty_days_at_most(compose: Path) -> None:
    assert 'CODER_MAX_ADMIN_TOKEN_LIFETIME: "720h"' in compose.read_text(
        encoding="utf-8"
    )
    bootstrap = BOOTSTRAP.read_text(encoding="utf-8")
    assert f'"lifetime":{30 * DAY_NS}' in bootstrap


def _coder_token_check(tmp_path: Path, expires_at: str | None) -> int:
    """Run the bootstrap's ``coder_token_current`` with Coder answering
    ``expires_at`` for the stored token (None: the token is refused)."""
    bootstrap = BOOTSTRAP.read_text(encoding="utf-8")
    found = re.search(
        r"^coder_token_current\(\) \{\n.*?^\}\n", bootstrap, re.MULTILINE | re.DOTALL
    )
    assert found, "bootstrap-coding.sh defines coder_token_current()"
    helper = re.search(
        r"^curl_auth\(\) \{\n.*?^\}\n", bootstrap, re.MULTILINE | re.DOTALL
    )
    assert helper, "bootstrap-coding.sh defines curl_auth()"
    stub = tmp_path / "bin"
    stub.mkdir(exist_ok=True)
    answer = (
        "exit 22" if expires_at is None else f'echo \'{{"expires_at":"{expires_at}"}}\''
    )
    (stub / "curl").write_text(f"#!/bin/sh\n{answer}\n")
    (stub / "curl").chmod(0o755)
    script = (
        'CODER_URL="http://coder:7080"\nlog() { :; }\n'
        + helper.group(0)
        + found.group(0)
        + 'coder_token_current "abcdef1234-secret"\n'
    )
    env = {"PATH": f"{stub}:{os.environ['PATH']}"}
    return subprocess.run(["sh", "-c", script], env=env, check=False).returncode


def test_the_bootstrap_keeps_a_coder_token_far_from_its_end(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    ends = (datetime.now(UTC) + timedelta(days=25)).strftime(
        "%Y-%m-%dT%H:%M:%S.123456Z"
    )
    assert _coder_token_check(tmp_path, ends) == 0


@pytest.mark.parametrize("days", [3, 365])
def test_the_bootstrap_renews_a_coder_token_near_its_end_or_of_the_older_lifetime(
    tmp_path: Path, days: int
) -> None:
    from datetime import UTC, datetime, timedelta

    ends = (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert _coder_token_check(tmp_path, ends) != 0


def test_the_bootstrap_renews_a_coder_token_coder_refuses(tmp_path: Path) -> None:
    assert _coder_token_check(tmp_path, None) != 0


@pytest.mark.parametrize("stack", ["local", "dokploy"])
def test_a_service_keeps_the_stored_coder_token_renewed(
    stacks: dict, stack: str
) -> None:
    """abi reads the Coder admin token at its start, and coding-init runs once:
    `coding-token-renew` mints a new one before the stored one ends, so an abi
    that restarts on its own after 30 days reads a token Coder takes."""
    services = stacks[stack]["services"]
    renew = services["coding-token-renew"]
    assert renew["restart"] == "unless-stopped"
    env = _environment(renew)
    assert env["CODING_RENEW_LOOP"] == "1"
    assert env["CODER_ADMIN_PASSWORD"]
    assert not any(HOST_SOCKET in str(v) for v in renew.get("volumes") or [])
    init = services["coding-init"]
    assert renew["entrypoint"] == init["entrypoint"]


def test_the_renewal_loop_writes_a_new_token_where_abi_reads_it(tmp_path: Path) -> None:
    """The bootstrap in its loop mode, against a Coder that refuses the stored
    token: one renewal, written to the env file, then the loop sleeps."""
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "curl").write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        "  *buildinfo*) echo '{}' ;;\n"
        '  *users/login*) echo \'{"session_token":"sess"}\' ;;\n'
        '  *keys/tokens*) echo \'{"key":"fresh0000-secret"}\' ;;\n'
        "  *) exit 22 ;;\n"
        "esac\n"
    )
    (stub / "sleep").write_text("#!/bin/sh\nexit 1\n")
    docker_calls = tmp_path / "docker-calls"
    (stub / "docker").write_text(f'#!/bin/sh\necho "$*" >> {docker_calls}\nexit 1\n')
    for tool in ("curl", "sleep", "docker"):
        (stub / tool).chmod(0o755)
    env_file = tmp_path / "secrets.env"
    env_file.write_text("CODER_ADMIN_TOKEN=stale00000-old\n")
    env = {
        "PATH": f"{stub}:{os.environ['PATH']}",
        "CODING_RENEW_LOOP": "1",
        "CODING_SECRETS_FILE": str(env_file),
        "CODER_ADMIN_EMAIL": "a@example.com",
        "CODER_ADMIN_PASSWORD": "p",
    }
    result = subprocess.run(
        ["sh", str(BOOTSTRAP)],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert "CODER_ADMIN_TOKEN=fresh0000-secret" in env_file.read_text()
    # The renewal alone: no Docker, no Forgejo, no template push.
    assert not docker_calls.exists()
    assert "Forgejo" not in result.stdout and "template" not in result.stdout
