"""The API with several uvicorn workers (#1797): only with the engine apart, each
worker loading its own app, and a worker that cannot start stops them all."""

import os
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi_core.apps.api import api as api_module
from naas_abi_core.apps.api import workers as workers_module
from naas_abi_core.apps.api.proxy_headers import ProxyHeadersMiddleware
from naas_abi_core.engine.api_workers import API_WORKERS_ENV
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ApiConfiguration,
)
from naas_abi_core.engine.process_mode import (
    ENGINE_ROLE_ENV,
    PROCESS_MODE_ENV,
    ProcessModeError,
)
from naas_abi_sdk import lifeline


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    # Set, then removed: monkeypatch restores what was there, also what the
    # code under test writes to the environment.
    for name in (
        PROCESS_MODE_ENV,
        ENGINE_ROLE_ENV,
        API_WORKERS_ENV,
        "ABI_API_RELOAD",
        workers_module.START_FAILURE_ENV,
    ):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


@pytest.fixture
def uvicorn_run(monkeypatch) -> list[dict]:
    """Starts the API without serving; records what uvicorn.run was given."""
    runs: list[dict] = []

    def run(**kwargs):
        kwargs["environ"] = dict(os.environ)
        runs.append(kwargs)

    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(run=run))
    monkeypatch.setattr(api_module, "get_app", lambda: "app")
    return runs


@pytest.fixture
def lifeline_calls(monkeypatch) -> list[bool]:
    calls: list[bool] = []

    def exit_on_connection_loss(*args, **kwargs):
        calls.append(True)
        return lambda: None

    monkeypatch.setattr(lifeline, "exit_on_connection_loss", exit_on_connection_loss)
    return calls


def _start(monkeypatch, *, nats: bool = True, **api_settings) -> None:
    monkeypatch.setattr(
        api_module, "api_runtime_configuration", ApiConfiguration(**api_settings)
    )
    monkeypatch.setattr(api_module, "_nats_mode", nats)
    monkeypatch.setattr(
        api_module,
        "_nats_configuration",
        types.SimpleNamespace(engine=types.SimpleNamespace(role="serve"))
        if nats
        else None,
    )
    api_module.api()


def test_one_worker_serves_the_app_as_before(monkeypatch, uvicorn_run):
    _start(monkeypatch, nats=False)

    (run,) = uvicorn_run
    # Behind the configured proxy's headers, as each worker is (#904).
    assert isinstance(run["app"], ProxyHeadersMiddleware)
    assert run["app"].app == "app"
    assert "workers" not in run
    assert API_WORKERS_ENV not in run["environ"]


def test_several_workers_with_the_engine_in_process_are_refused(
    monkeypatch, uvicorn_run
):
    monkeypatch.setenv(API_WORKERS_ENV, "2")

    with pytest.raises(SystemExit) as refused:
        _start(monkeypatch)

    assert "ABI_PROCESS_MODE=api" in str(refused.value.code)
    assert "naas_abi_core.apps.engine" in str(refused.value.code)
    assert uvicorn_run == []


def test_the_configured_count_is_refused_too(monkeypatch, uvicorn_run):
    with pytest.raises(SystemExit):
        _start(monkeypatch, workers=3)
    assert uvicorn_run == []


def test_several_workers_with_reload_are_refused(monkeypatch, uvicorn_run):
    monkeypatch.setenv(PROCESS_MODE_ENV, "api")
    monkeypatch.setenv(API_WORKERS_ENV, "2")

    with pytest.raises(SystemExit, match="reload"):
        _start(monkeypatch, reload=True)
    assert uvicorn_run == []


def test_a_bad_count_is_refused(monkeypatch, uvicorn_run):
    monkeypatch.setenv(API_WORKERS_ENV, "zero")

    with pytest.raises(SystemExit, match=API_WORKERS_ENV):
        _start(monkeypatch)


def test_api_mode_serves_n_workers_from_the_import_string(
    monkeypatch, uvicorn_run, lifeline_calls
):
    monkeypatch.setenv(PROCESS_MODE_ENV, "api")
    monkeypatch.setenv(API_WORKERS_ENV, "4")
    monkeypatch.setattr(
        api_module, "get_app", lambda: pytest.fail("the parent loads no app")
    )

    _start(monkeypatch)

    (run,) = uvicorn_run
    assert run["app"] == "naas_abi_core.apps.api.api:get_worker_app"
    assert run["factory"] is True
    assert run["workers"] == 4
    assert run["reload"] is False
    assert (
        run["timeout_worker_healthcheck"] == workers_module.WORKER_HEALTHCHECK_SECONDS
    )
    # The workers inherit the count (their pools), the mode and the role, and
    # where to write a start failure.
    assert run["environ"][API_WORKERS_ENV] == "4"
    assert run["environ"][ENGINE_ROLE_ENV] == "api"
    assert run["environ"][workers_module.START_FAILURE_ENV]
    # The parent holds no NATS connection: the workers each opt in.
    assert lifeline_calls == []
    # The failure record is gone once the workers stopped.
    assert not os.path.exists(run["environ"][workers_module.START_FAILURE_ENV])
    assert workers_module.START_FAILURE_ENV not in os.environ


def test_the_configured_count_serves_workers_in_api_mode(monkeypatch, uvicorn_run):
    monkeypatch.setenv(PROCESS_MODE_ENV, "api")

    _start(monkeypatch, workers=2)

    assert uvicorn_run[0]["workers"] == 2
    assert uvicorn_run[0]["environ"][API_WORKERS_ENV] == "2"


def test_an_older_uvicorn_is_not_given_the_worker_healthcheck(monkeypatch, uvicorn_run):
    def config(app, workers=None, factory=False):  # uvicorn before 0.30
        return None

    sys.modules["uvicorn"].Config = config
    monkeypatch.setenv(PROCESS_MODE_ENV, "api")
    monkeypatch.setenv(API_WORKERS_ENV, "2")

    _start(monkeypatch)

    (run,) = uvicorn_run
    assert run["workers"] == 2
    assert "timeout_worker_healthcheck" not in run


def test_api_mode_without_nats_is_refused_before_any_worker(monkeypatch, uvicorn_run):
    monkeypatch.setenv(PROCESS_MODE_ENV, "api")
    monkeypatch.setenv(API_WORKERS_ENV, "2")

    with pytest.raises(ProcessModeError, match="nats"):
        _start(monkeypatch, nats=False)
    assert uvicorn_run == []


def test_a_worker_that_could_not_start_stops_the_api_with_its_reason(monkeypatch):
    def run(**kwargs):
        # What a worker does when its start fails (and the supervisor returns).
        with open(os.environ[workers_module.START_FAILURE_ENV], "a") as record:
            record.write("[pid 7] SecretsKeyMissing: no NEXUS_SECRETS_KEY\n")

    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(run=run))
    monkeypatch.setenv(PROCESS_MODE_ENV, "api")
    monkeypatch.setenv(API_WORKERS_ENV, "2")

    with pytest.raises(workers_module.WorkerStartFailed) as stopped:
        _start(monkeypatch)

    assert stopped.value.code != 0
    assert "NEXUS_SECRETS_KEY" in str(stopped.value.code)


class TestWorkerApp:
    def test_a_worker_stops_when_nats_is_gone_for_good(
        self, monkeypatch, lifeline_calls
    ):
        monkeypatch.setattr(api_module, "_nats_mode", True)
        monkeypatch.setattr(api_module, "get_served_app", lambda: "app")

        assert api_module.get_worker_app() == "app"
        assert lifeline_calls == [True]

    def test_a_worker_reads_forwarded_headers_from_the_configured_proxy(
        self, monkeypatch
    ):
        """#904: uvicorn's own forwarded-headers handling is off, so each
        worker's app is behind the middleware, as one process's is."""

        monkeypatch.setattr(api_module, "_nats_mode", False)
        monkeypatch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1")
        inner = FastAPI()
        monkeypatch.setattr(api_module, "get_app", lambda: inner)

        served = api_module.get_worker_app()

        assert isinstance(served, ProxyHeadersMiddleware)
        assert served.app is inner

    def test_a_worker_that_cannot_start_stops_the_others(self, monkeypatch):
        reasons: list[str] = []
        monkeypatch.setattr(api_module, "_nats_mode", False)
        monkeypatch.setattr(api_module, "worker_start_failed", reasons.append)

        def refuse():
            raise RuntimeError("serving engine unreachable")

        monkeypatch.setattr(api_module, "get_app", refuse)

        with pytest.raises(RuntimeError):
            api_module.get_worker_app()
        assert reasons == ["RuntimeError: serving engine unreachable"]

    def test_a_failed_start_up_hook_stops_the_others(self, monkeypatch):
        reasons: list[str] = []
        monkeypatch.setattr(api_module, "worker_start_failed", reasons.append)
        app = FastAPI(lifespan=api_module._lifespan)

        def broken() -> None:
            raise RuntimeError("migrations failed")

        app.router.on_startup.append(broken)

        with pytest.raises(RuntimeError), TestClient(app):
            pass
        assert len(reasons) == 1
        assert "migrations failed" in reasons[0]


class TestDatabasePools:
    """The start logs the PostgreSQL connections the deployment can open."""

    @staticmethod
    def _engine(monkeypatch, *modules):
        from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
            EngineConfiguration,
        )

        services = EngineConfiguration.from_yaml_content(
            "api: {}\n"
            "global_config: {ai_mode: local}\n"
            "modules: []\n"
            "services:\n"
            "  secret: {secret_adapters: []}\n"
            "  iam: {store: {adapter: postgres, dsn: 'postgresql://u:p@db/iam'}}\n"
        ).services
        runtime = types.SimpleNamespace(
            configuration=types.SimpleNamespace(services=services),
            modules={f"m{i}": module for i, module in enumerate(modules)},
        )
        monkeypatch.setattr(
            api_module, "engine", types.SimpleNamespace(get=lambda: runtime)
        )

    @staticmethod
    def _logged(monkeypatch) -> list[tuple[str, str]]:
        lines: list[tuple[str, str]] = []
        monkeypatch.setattr(
            api_module,
            "logger",
            types.SimpleNamespace(
                info=lambda m: lines.append(("info", m)),
                warning=lambda m: lines.append(("warning", m)),
            ),
        )
        return lines

    def test_kernel_and_module_pools_are_summed_per_worker(self, monkeypatch):
        from naas_abi_core.engine.pool_budget import PoolShare

        seen: list[int] = []

        class Module:
            def database_pools(self, workers):
                seen.append(workers)
                return [PoolShare("Nexus database", 5, 5, workers)]

        self._engine(monkeypatch, Module())
        lines = self._logged(monkeypatch)
        monkeypatch.setenv(PROCESS_MODE_ENV, "api")
        monkeypatch.setenv(API_WORKERS_ENV, "4")

        api_module._report_database_pools()

        assert seen == [4]
        ((level, message),) = lines
        assert level == "info"
        # Nexus 4 x (5+5), IAM 4 x (5+5) in the workers and 5+10 in the engine.
        assert "at most 95 connections" in message

    def test_above_the_budget_it_warns(self, monkeypatch):
        self._engine(monkeypatch)
        lines = self._logged(monkeypatch)
        monkeypatch.setenv("ABI_DB_MAX_CONNECTIONS", "10")

        api_module._report_database_pools()

        assert [level for level, _ in lines] == ["info", "warning"]
        assert "ABI_DB_MAX_CONNECTIONS=10" in lines[1][1]

    def test_a_failure_to_count_never_stops_the_start(self, monkeypatch):
        class Broken:
            def database_pools(self, workers):
                raise RuntimeError("no settings")

        self._engine(monkeypatch, Broken())
        lines = self._logged(monkeypatch)

        api_module._report_database_pools()

        assert lines[0][0] == "warning"
        assert "could not be counted" in lines[0][1]
