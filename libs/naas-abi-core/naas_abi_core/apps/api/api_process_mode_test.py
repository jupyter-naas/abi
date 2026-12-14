"""The kernel API's process modes (#1796): ``all`` as always, ``api`` (the HTTP
API apart, an engine of role api) and ``engine`` (the engine alone)."""

import sys
import types

import pytest
from fastapi.testclient import TestClient
from naas_abi_core.apps.api import api as api_module
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ApiConfiguration,
)
from naas_abi_core.engine.process_mode import ENGINE_ROLE_ENV, PROCESS_MODE_ENV


@pytest.fixture(autouse=True)
def no_mode(monkeypatch):
    # Set, then removed: monkeypatch restores what was there, also what
    # ``apply_process_mode`` writes to the environment during a test.
    for name in (PROCESS_MODE_ENV, ENGINE_ROLE_ENV, "ABI_API_RELOAD"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


def test_health_answers_whatever_the_mode():
    with TestClient(api_module.app) as client:
        assert client.get("/healthz").json() == {"status": "alive"}


def test_readiness_follows_the_start_up(monkeypatch):
    monkeypatch.setattr(api_module.app.state, "started", False, raising=False)
    with TestClient(api_module.app) as client:
        # The lifespan ran the (empty) start hooks: ready.
        response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "mode": "all"}


def test_the_api_alone_is_not_ready_while_the_serving_engine_is_silent(monkeypatch):
    def silent() -> None:
        raise TimeoutError("no responders")

    monkeypatch.setenv(PROCESS_MODE_ENV, "api")
    monkeypatch.setattr(api_module, "_readiness_probe", lambda: silent)
    monkeypatch.setattr(api_module, "_readiness", None)
    with TestClient(api_module.app) as client:
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "engine unreachable", "mode": "api"}


def test_the_api_alone_loads_an_engine_of_role_api(monkeypatch):
    seen: list[str | None] = []

    def routes() -> None:
        import os

        seen.append(os.environ.get(ENGINE_ROLE_ENV))

    monkeypatch.setenv(PROCESS_MODE_ENV, "api")
    monkeypatch.setattr(api_module, "_nats_mode", True)
    monkeypatch.setattr(api_module, "_load_runtime_routes", routes)
    monkeypatch.setattr(
        "naas_abi_core.apps.api.abi_api_key_auth.refuse_retired_abi_api_key",
        lambda: None,
    )

    api_module.get_app()

    assert seen == ["api"]


def test_the_api_alone_without_nats_refuses_to_start(monkeypatch):
    from naas_abi_core.engine.process_mode import ProcessModeError

    monkeypatch.setenv(PROCESS_MODE_ENV, "api")
    monkeypatch.setattr(api_module, "_nats_mode", False)
    monkeypatch.setattr(
        api_module,
        "_load_runtime_routes",
        lambda: pytest.fail("the engine must not load"),
    )
    with pytest.raises(ProcessModeError, match="nats"):
        api_module.get_app()


def test_one_process_keeps_its_engine_role(monkeypatch):
    seen: list[str | None] = []

    def routes() -> None:
        import os

        seen.append(os.environ.get(ENGINE_ROLE_ENV))

    monkeypatch.setattr(api_module, "_nats_mode", True)
    monkeypatch.setattr(api_module, "_load_runtime_routes", routes)
    monkeypatch.setattr(
        "naas_abi_core.apps.api.abi_api_key_auth.refuse_retired_abi_api_key",
        lambda: None,
    )

    api_module.get_app()

    assert seen == [None]


def test_the_engine_mode_runs_the_engine_process_and_no_api(monkeypatch):
    started: list[str] = []
    monkeypatch.setenv(PROCESS_MODE_ENV, "engine")
    monkeypatch.setitem(
        sys.modules,
        "uvicorn",
        types.SimpleNamespace(run=lambda **_: pytest.fail("no API is served")),
    )
    monkeypatch.setattr(
        api_module, "get_app", lambda: pytest.fail("the API app is never built")
    )
    monkeypatch.setattr(
        "naas_abi_core.apps.engine.engine_process.main",
        lambda: started.append("engine"),
    )
    monkeypatch.setattr(api_module, "api_runtime_configuration", ApiConfiguration())

    api_module.api()

    assert started == ["engine"]
