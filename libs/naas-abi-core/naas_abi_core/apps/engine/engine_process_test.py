"""The engine alone (``ABI_PROCESS_MODE=engine``, #1796): loads once, runs each
module's engine-process work once, and serves health endpoints, never the API."""

from fastapi.testclient import TestClient

from naas_abi_core.apps.engine.engine_process import EngineProcess, health_app
from naas_abi_core.module.Module import BaseModule


class Module:
    def __init__(self, calls: list[str], name: str) -> None:
        self.calls = calls
        self.name = name

    def on_engine_process(self) -> None:
        from naas_abi_core.engine.call_context import current_call_context

        self.calls.append(f"{self.name}:{current_call_context().principal.name}")

    def api(self, app) -> None:  # pragma: no cover - must never run
        raise AssertionError("the engine process mounts no module API")


class FakeEngine:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls
        self.serving = True
        self.modules = {"a": Module(calls, "a"), "b": Module(calls, "b")}

    def load(self) -> None:
        self.calls.append("load")

    def shutdown(self) -> None:
        self.calls.append("shutdown")


def test_it_loads_the_engine_once_then_runs_each_module_engine_work_once():
    calls: list[str] = []
    process = EngineProcess(lambda: FakeEngine(calls))

    process.start()

    assert calls == ["load", "a:engine", "b:engine"]
    assert process.ready()


def test_its_http_port_serves_health_only():
    calls: list[str] = []
    process = EngineProcess(lambda: FakeEngine(calls))
    process.start()
    app = health_app(process)

    paths = {getattr(route, "path", None) for route in app.routes}
    assert paths == {"/healthz", "/readyz"}
    with TestClient(app) as client:
        assert client.get("/healthz").json() == {"status": "alive"}
        ready = client.get("/readyz")
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready", "mode": "engine"}
        assert client.get("/agents").status_code == 404
    # The app's shutdown stops the engine.
    assert calls[-1] == "shutdown"


def test_it_is_not_ready_before_it_loaded_nor_while_it_stands_by():
    calls: list[str] = []
    engine = FakeEngine(calls)
    process = EngineProcess(lambda: engine)
    app = health_app(process)
    with TestClient(app) as client:
        assert client.get("/readyz").status_code == 503
        process.start()
        engine.serving = False  # a standby: loaded, not serving yet
        response = client.get("/readyz")
        assert response.status_code == 503
        assert response.json()["status"] == "standby"
        assert client.get("/healthz").status_code == 200


def test_a_failed_start_shuts_the_engine_down():
    calls: list[str] = []

    class Failing(Module):
        def on_engine_process(self) -> None:
            raise RuntimeError("pipeline failed")

    engine = FakeEngine(calls)
    engine.modules["b"] = Failing(calls, "b")
    process = EngineProcess(lambda: engine)

    try:
        process.start()
    except RuntimeError as exc:
        assert "pipeline failed" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("the start must fail")
    assert calls[-1] == "shutdown"
    assert not process.ready()


def test_base_modules_do_nothing_in_the_engine_process():
    assert BaseModule.on_engine_process(object.__new__(BaseModule)) is None  # type: ignore[func-returns-value]
