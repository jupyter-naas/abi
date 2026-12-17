from naas_abi_cli.cli import stack_services
from naas_abi_cli.cli.stack_runtime import ComposeServiceState
from naas_abi_cli.cli.stack_services import evaluate_service_readiness


def test_readiness_uses_docker_health_when_healthy() -> None:
    state = ComposeServiceState(
        service="postgres",
        container_name="project-postgres-1",
        state="running",
        health="healthy",
        exit_code=None,
        status="Up",
    )

    readiness = evaluate_service_readiness("postgres", state)
    assert readiness.ready is True
    assert readiness.source == "docker-health"


def test_readiness_detects_one_shot_completed() -> None:
    state = ComposeServiceState(
        service="minio-init",
        container_name="project-minio-init-1",
        state="exited",
        health=None,
        exit_code=0,
        status="Exited (0)",
    )

    readiness = evaluate_service_readiness("minio-init", state)
    assert readiness.ready is True


def test_readiness_is_false_when_not_running_without_health() -> None:
    state = ComposeServiceState(
        service="qdrant",
        container_name="project-qdrant-1",
        state="created",
        health=None,
        exit_code=None,
        status="Created",
    )

    readiness = evaluate_service_readiness("qdrant", state)
    assert readiness.ready is False
    assert readiness.source == "compose"


def test_readiness_for_abi_requires_port_9879(monkeypatch) -> None:
    state = ComposeServiceState(
        service="abi",
        container_name="project-abi-1",
        state="running",
        health="healthy",
        exit_code=None,
        status="Up",
    )

    monkeypatch.setattr(
        stack_services, "_check_http", lambda url, timeout=1.5: (False, "down")
    )

    readiness = evaluate_service_readiness("abi", state)
    assert readiness.ready is False
    assert readiness.source == "http"


def test_readiness_for_abi_is_true_when_port_9879_is_alive(monkeypatch) -> None:
    state = ComposeServiceState(
        service="abi",
        container_name="project-abi-1",
        state="running",
        health="healthy",
        exit_code=None,
        status="Up",
    )

    monkeypatch.setattr(
        stack_services, "_check_http", lambda url, timeout=1.5: (True, "HTTP 200")
    )

    readiness = evaluate_service_readiness("abi", state)
    assert readiness.ready is True
    assert readiness.source == "http"


def test_the_catalog_lists_jaeger_and_its_volume_init() -> None:
    jaeger = stack_services.SERVICE_CATALOG["jaeger"]
    init = stack_services.SERVICE_CATALOG["jaeger-init"]

    assert jaeger.urls == ("http://127.0.0.1:16686",)
    assert not jaeger.is_one_shot
    assert init.is_one_shot


def test_jaeger_init_is_ready_once_it_gave_the_volume_to_jaeger() -> None:
    state = ComposeServiceState(
        service="jaeger-init",
        container_name="project-jaeger-init-1",
        state="exited",
        health=None,
        exit_code=0,
        status="Exited (0)",
    )

    assert evaluate_service_readiness("jaeger-init", state).ready is True
