"""Two processes on a real broker (#1796): the engine alone
(``python -m naas_abi_core.apps.engine``) and the HTTP API alone
(``ABI_PROCESS_MODE=api python -m naas_abi_core.apps.api.api``).

The engine serves only its health endpoints and reports ready once it serves;
the API waits for it, then serves its routes and reports ready while the engine
answers on NATS. They share the files a deployment shares: IAM's store and the
``.env`` holding its signing keys.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from naas_abi_core.engine.nats_test_server import native_nats_server, nats_server_binary

pytestmark = pytest.mark.integration

START_SECONDS = 120


@pytest.fixture
def broker(tmp_path):
    if nats_server_binary() is None:
        pytest.skip("nats-server is not installed")
    workdir = tmp_path / "nats"
    workdir.mkdir()
    with native_nats_server(workdir, jetstream=True) as url:
        yield url


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def project(tmp_path, broker) -> Path:
    work = tmp_path / "project"
    work.mkdir()
    (work / ".env").write_text("")
    (work / "config.yaml").write_text(
        "api: {}\n"
        "global_config: {ai_mode: cloud, skip_ontology_loading: true}\n"
        "modules: []\n"
        "services:\n"
        "  secret: {secret_adapters: [{adapter: dotenv, config: {}}]}\n"
        f"nats: {{nats_url: '{broker}', engine: {{serving_wait_seconds: 60}}}}\n"
    )
    return work


@contextmanager
def started(
    cwd: Path, module: str, port: int, **env: str
) -> Iterator[subprocess.Popen]:
    environ = {
        key: value
        for key, value in os.environ.items()
        if key not in ("ABI_PROCESS_MODE", "ABI_ENGINE_ROLE", "ENV")
    }
    environ.update(env, ABI_HOST="127.0.0.1", ABI_PORT=str(port), LOG_LEVEL="INFO")
    log = (cwd / f"{module}.{port}.log").open("w")
    process = subprocess.Popen(
        [sys.executable, "-m", module],
        cwd=cwd,
        env=environ,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        yield process
    finally:
        process.terminate()
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()
        log.close()


def wait_ready(port: int, process: subprocess.Popen, log: Path) -> httpx.Response:
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            pytest.fail(f"exited {process.returncode}:\n{log.read_text()[-4000:]}")
        try:
            response = httpx.get(f"http://127.0.0.1:{port}/readyz", timeout=2)
            if response.status_code == 200:
                return response
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    pytest.fail(f"not ready after {START_SECONDS}s:\n{log.read_text()[-4000:]}")


def test_the_engine_and_the_api_run_as_two_processes(project):
    engine_port, api_port = free_port(), free_port()
    with started(project, "naas_abi_core.apps.engine", engine_port) as engine:
        ready = wait_ready(
            engine_port,
            engine,
            project / f"naas_abi_core.apps.engine.{engine_port}.log",
        )
        assert ready.json() == {"status": "ready", "mode": "engine"}
        # The engine process serves no API.
        assert httpx.get(f"http://127.0.0.1:{engine_port}/agents/").status_code == 404
        assert httpx.get(f"http://127.0.0.1:{engine_port}/").status_code == 404

        with started(
            project, "naas_abi_core.apps.api.api", api_port, ABI_PROCESS_MODE="api"
        ) as api:
            ready = wait_ready(
                api_port, api, project / f"naas_abi_core.apps.api.api.{api_port}.log"
            )
            assert ready.json() == {"status": "ready", "mode": "api"}
            assert httpx.get(f"http://127.0.0.1:{api_port}/healthz").status_code == 200
            # Its own routes: the landing page, and the engine routes behind the key.
            assert httpx.get(f"http://127.0.0.1:{api_port}/").status_code == 200
            assert httpx.get(f"http://127.0.0.1:{api_port}/agents/").status_code in (
                401,
                403,
                404,
            )
        log = (project / f"naas_abi_core.apps.api.api.{api_port}.log").read_text()
        assert "Engine role is api" in log
        assert "This engine serves the kernel services" not in log
        engine_log = project / f"naas_abi_core.apps.engine.{engine_port}.log"
        assert "This engine serves the kernel services" in engine_log.read_text()
