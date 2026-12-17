"""The Jaeger service of the Compose stacks keeps traces on disk.

Covers the repository's stack, the CLI's local template in the variants
`abi new project` and `abi deploy local` render, and the Dokploy template:
each runs Jaeger v2 by default, with Badger on the `jaeger_data` volume and
spans kept 7 days, on a `tracing` network that only the engines join. Only
the repository and local stacks publish the UI, on 127.0.0.1; Dokploy
publishes no port and no route for it.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest
import yaml

from naas_abi_cli.cli.deploy.stack_access_test import REPO, STACKS, TEMPLATES

CONFIGS = {
    "root": REPO / ".deploy" / "docker" / "jaeger" / "jaeger.yaml",
    "local": TEMPLATES / "local" / "docker" / "jaeger" / "jaeger.yaml",
}
CONFIG_MOUNT = "./.deploy/docker/jaeger/jaeger.yaml:/etc/jaeger/jaeger.yaml:ro"
BADGER_MOUNT = "jaeger_data:/badger"
# The image runs as this user; a new named volume belongs to root.
JAEGER_UID = "10001"


def _publishes_ui(stack: str) -> bool:
    return not stack.startswith("dokploy")


def _config(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("stack", sorted(STACKS))
def test_jaeger_runs_by_default_and_keeps_its_traces_on_a_volume(stack: str) -> None:
    compose = STACKS[stack]
    services = compose["services"]
    jaeger = services["jaeger"]
    init = services["jaeger-init"]

    # By version and digest, as every stack image (#904, supply_chain_test).
    assert re.fullmatch(
        r"jaegertracing/jaeger:2\.\d+\.\d+@sha256:[0-9a-f]{64}", jaeger["image"]
    )
    assert init["image"] == jaeger["image"]
    for service in (jaeger, init):
        assert "profiles" not in service
        assert BADGER_MOUNT in service["volumes"]
        assert list(service["networks"]) == ["tracing"]
    assert "jaeger_data" in compose["volumes"]

    assert CONFIG_MOUNT in jaeger["volumes"]
    assert jaeger["command"] == ["--config", "/etc/jaeger/jaeger.yaml"]
    assert jaeger["restart"] == "unless-stopped"
    assert jaeger["depends_on"] == {
        "jaeger-init": {"condition": "service_completed_successfully"}
    }
    assert jaeger["healthcheck"]["test"] == [
        "CMD",
        "wget",
        "-qO-",
        "http://127.0.0.1:13133/status",
    ]
    # The init step gives the volume to the Jaeger user, then exits.
    assert init["user"] == "0:0"
    assert init["entrypoint"] == ["chown", f"{JAEGER_UID}:{JAEGER_UID}", "/badger"]
    assert init["restart"] == "no"


@pytest.mark.parametrize("stack", sorted(STACKS))
def test_tracing_never_holds_the_engine_back(stack: str) -> None:
    """The engine sends its spans in the background: it starts whatever
    Jaeger does, so a tracing problem never stops the platform."""
    for name, service in STACKS[stack]["services"].items():
        assert "jaeger" not in service.get("depends_on", {}) or name == "jaeger"
        assert "jaeger-init" not in service.get("depends_on", {}) or name == "jaeger"


@pytest.mark.parametrize("stack", sorted(STACKS))
def test_the_jaeger_ui_is_reachable_from_this_machine_only(stack: str) -> None:
    jaeger = STACKS[stack]["services"]["jaeger"]

    assert "ports" not in STACKS[stack]["services"]["jaeger-init"]
    if _publishes_ui(stack):
        # The UI and the query API share 16686; OTLP (4318) is not published.
        assert jaeger["ports"] == ["127.0.0.1:16686:16686"]
    else:
        assert "ports" not in jaeger
        assert "labels" not in jaeger


@pytest.mark.parametrize("stack", sorted(STACKS))
def test_only_the_engines_reach_jaeger(stack: str) -> None:
    """The query API and OTLP have no login: Jaeger is on the `tracing`
    network alone, which only the engines join: abi, and dagster (legacy),
    which builds an Engine() from the same config and sends its spans to
    telemetry.otlp_endpoint. Remote modules, the IdP, mcp-server and nexus-web
    are on abi-network and cannot read or write traces."""
    compose = STACKS[stack]
    on_tracing = {
        name
        for name, service in compose["services"].items()
        if "tracing" in (service.get("networks") or [])
    }
    engines = {"abi"} | ({"dagster"} & set(compose["services"]))

    assert on_tracing == {"jaeger", "jaeger-init"} | engines
    network = compose["networks"]["tracing"]
    assert "name" not in network  # unique per Compose project
    # An internal network cannot publish a port: the repository and local
    # stacks publish the UI on 127.0.0.1, Dokploy publishes nothing.
    assert bool(network.get("internal")) is not _publishes_ui(stack)


@pytest.mark.parametrize(
    "stack", ["root", "local:classic", "dokploy:nats=False:coding=False"]
)
def test_dagster_sends_its_spans_to_jaeger(stack: str) -> None:
    """Dagster runs where there is no NATS (and in the repository's `legacy`
    profile): its engine reads the same `telemetry.otlp_endpoint`
    (http://jaeger:4318), so it must resolve `jaeger`."""
    networks = STACKS[stack]["services"]["dagster"]["networks"]

    assert "tracing" in networks
    assert "abi-network" in networks


def test_the_stacks_share_one_jaeger_config() -> None:
    assert CONFIGS["root"].read_text(encoding="utf-8") == CONFIGS["local"].read_text(
        encoding="utf-8"
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_git_and_the_cli_package_keep_the_jaeger_config() -> None:
    """Dokploy builds from git, and the CLI wheel leaves out what git ignores
    (the repository ignores every `config.yaml`)."""
    ignored = subprocess.run(
        ["git", "check-ignore", *map(str, CONFIGS.values())],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ignored.stdout == ""


@pytest.mark.parametrize("name", sorted(CONFIGS))
def test_jaeger_keeps_spans_on_disk_for_seven_days(name: str) -> None:
    text = CONFIGS[name].read_text(encoding="utf-8")
    config = _config(CONFIGS[name])

    assert "memstore" not in text and "memory:" not in text
    backends = config["extensions"]["jaeger_storage"]["backends"]
    assert len(backends) == 1
    store, backend = next(iter(backends.items()))
    badger = backend["badger"]
    assert badger["ephemeral"] is False
    assert badger["ttl"]["spans"] == "168h"
    assert badger["directories"] == {
        "keys": "/badger/keys",
        "values": "/badger/values",
    }
    # Spans in and traces out go through the same store.
    assert config["exporters"]["jaeger_storage_exporter"]["trace_storage"] == store
    assert config["extensions"]["jaeger_query"]["storage"] == {"traces": store}


@pytest.mark.parametrize("name", sorted(CONFIGS))
def test_jaeger_listens_for_otlp_http_and_queries_only(name: str) -> None:
    config = _config(CONFIGS[name])
    service = config["service"]

    assert config["receivers"] == {
        "otlp": {"protocols": {"http": {"endpoint": "0.0.0.0:4318"}}}
    }
    query = config["extensions"]["jaeger_query"]
    assert query["http"]["endpoint"] == "0.0.0.0:16686"
    # gRPC query and the health endpoint stay inside the container.
    assert query["grpc"]["endpoint"].startswith("127.0.0.1:")
    health = config["extensions"]["healthcheckv2"]
    assert health["http"]["endpoint"] == "127.0.0.1:13133"
    assert set(service["extensions"]) == {
        "jaeger_storage",
        "jaeger_query",
        "healthcheckv2",
    }
    assert service["pipelines"]["traces"]["receivers"] == ["otlp"]
    # No self-tracing and no metrics endpoint.
    assert service["telemetry"]["traces"] == {"level": "none"}
    assert service["telemetry"]["metrics"] == {"level": "none"}


# -- A real Jaeger, as the repository's stack runs it -------------------------


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    return (
        subprocess.run(["docker", "info"], capture_output=True, check=False).returncode
        == 0
    )


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=check, timeout=180
    )


def _wait_healthy(container: str) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        status = _docker(
            "exec",
            container,
            "wget",
            "-qO-",
            "http://127.0.0.1:13133/status",
            check=False,
        )
        if status.returncode == 0 and json.loads(status.stdout).get("healthy"):
            return
        time.sleep(0.5)
    logs = _docker("logs", container, check=False)
    raise AssertionError(f"Jaeger is not healthy:\n{logs.stdout}{logs.stderr}")


def _span(trace_id: str) -> str:
    now = time.time_ns()
    return json.dumps(
        {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {
                                "key": "service.name",
                                "value": {"stringValue": "persistence-check"},
                            }
                        ]
                    },
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": trace_id,
                                    "spanId": "eee19b7ec3c1b174",
                                    "name": "before-restart",
                                    "kind": 1,
                                    "startTimeUnixNano": str(now),
                                    "endTimeUnixNano": str(now + 1_000_000),
                                }
                            ]
                        }
                    ],
                }
            ]
        }
    )


def _find_trace(container: str, trace_id: str) -> bool:
    found = _docker(
        "exec",
        container,
        "wget",
        "-qO-",
        f"http://127.0.0.1:16686/api/v3/traces/{trace_id}",
        check=False,
    )
    return found.returncode == 0 and trace_id in found.stdout


@pytest.mark.skipif(not _docker_available(), reason="needs docker")
def test_a_trace_outlives_a_jaeger_restart(tmp_path: Path) -> None:
    """The repository's jaeger and jaeger-init, run as Compose runs them, on a
    new volume: a span sent before a restart is read after it."""
    services = STACKS["root"]["services"]
    jaeger, init = services["jaeger"], services["jaeger-init"]
    suffix = uuid.uuid4().hex[:12]
    volume, container = f"abi-jaeger-test-{suffix}", f"abi-jaeger-test-{suffix}"
    trace_id = uuid.uuid4().hex
    payload = tmp_path / "span.json"
    payload.write_text(_span(trace_id), encoding="utf-8")
    payload.chmod(0o644)

    _docker("volume", "create", volume)
    try:
        _docker(
            "run", "--rm", "--network", "none",
            "--user", init["user"],
            "--entrypoint", init["entrypoint"][0],
            "-v", f"{volume}:/badger",
            init["image"], *init["entrypoint"][1:],
        )  # fmt: skip
        _docker(
            "run", "-d", "--name", container,
            "-v", f"{volume}:/badger",
            "-v", f"{CONFIGS['root']}:/etc/jaeger/jaeger.yaml:ro",
            "-v", f"{payload}:/span.json:ro",
            jaeger["image"], *jaeger["command"],
        )  # fmt: skip
        _wait_healthy(container)
        _docker(
            "exec", container, "wget", "-qO-",
            "--header", "Content-Type: application/json",
            "--post-file", "/span.json",
            "http://127.0.0.1:4318/v1/traces",
        )  # fmt: skip
        deadline = time.monotonic() + 20
        while not _find_trace(container, trace_id):
            assert time.monotonic() < deadline, "the span never reached Jaeger"
            time.sleep(0.5)

        _docker("restart", container)
        _wait_healthy(container)

        assert _find_trace(container, trace_id)
        # Jaeger did not trace itself into the store.
        services_found = _docker(
            "exec", container, "wget", "-qO-", "http://127.0.0.1:16686/api/v3/services"
        )
        assert json.loads(services_found.stdout)["services"] == ["persistence-check"]
    finally:
        _docker("rm", "-f", container, check=False)
        _docker("volume", "rm", "-f", volume, check=False)


def _probe(network: str, image: str, url: str) -> bool:
    """Whether a container on ``network`` gets an answer from ``url``."""
    return (
        _docker(
            "run", "--rm", "--network", network, "--entrypoint", "wget",
            image, "-qO-", "-T", "3", url,
            check=False,
        ).returncode
        == 0
    )  # fmt: skip


@pytest.mark.skipif(not _docker_available(), reason="needs docker")
def test_a_container_on_abi_network_cannot_reach_jaeger(tmp_path: Path) -> None:
    """The repository's jaeger service, started by Compose: a container on
    abi-network (where remote modules run) gets no answer from OTLP or the
    query API; one on the tracing network (as abi) does."""
    text = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    env_file = tmp_path / "compose.env"
    env_file.write_text(
        "".join(
            f"{name}=1\n"
            for name in sorted(set(re.findall(r"\$\{([A-Z_][A-Z0-9_]*)", text)))
        )
    )
    # No host port: the test must not depend on a free 16686.
    override = tmp_path / "no-ports.yml"
    override.write_text("services:\n  jaeger:\n    ports: !reset []\n")
    project = f"abijaegertest{uuid.uuid4().hex[:10]}"
    compose = [
        "compose", "-p", project, "--env-file", str(env_file),
        "-f", str(REPO / "docker-compose.yml"), "-f", str(override),
    ]  # fmt: skip
    image = STACKS["root"]["services"]["jaeger"]["image"]
    try:
        _docker(*compose, "up", "-d", "--wait", "jaeger")
        query = "http://jaeger:16686/api/v3/services"
        otlp = "http://jaeger:4318/v1/traces"

        assert _probe(f"{project}_tracing", image, query)
        assert not _probe(f"{project}_abi-network", image, query)
        assert not _probe(f"{project}_abi-network", image, otlp)
    finally:
        _docker(*compose, "down", "-v", check=False)
