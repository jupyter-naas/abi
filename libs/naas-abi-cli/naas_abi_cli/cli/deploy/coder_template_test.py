"""What the Coder workspace templates do with the values Nexus gives them.

* The exec sidecar they ship reads no request body over ``MAX_BODY`` (Fn3).
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[5]
TEMPLATE_DIRS = [
    REPO / ".deploy/docker/coder_prototype/template",
    REPO / ".deploy/docker/coder_prototype/slides_template",
]
IDS = ["code-server", "slides"]
SECRET = "s3cret"


def _sidecar(path: Path, monkeypatch: pytest.MonkeyPatch, root: Path) -> ModuleType:
    monkeypatch.setenv("ABI_SIDECAR_SECRET", SECRET)
    monkeypatch.setenv("ABI_SIDECAR_ROOT", str(root))
    monkeypatch.delenv("ABI_SIDECAR_INSECURE", raising=False)
    spec = importlib.util.spec_from_file_location(f"sidecar_{abs(hash(path))}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(params=TEMPLATE_DIRS, ids=IDS)
def sidecar(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[tuple[ModuleType, int]]:
    module = _sidecar(request.param / "abi_sidecar.py", monkeypatch, tmp_path)
    server = module.ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield module, server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _post(port: int, length: str) -> int:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.putrequest("POST", "/tools/write_file")
        connection.putheader("Authorization", f"Bearer {SECRET}")
        connection.putheader("Content-Length", length)
        connection.endheaders()
        response = connection.getresponse()
        assert json.loads(response.read())["ok"] is False
        return response.status
    finally:
        connection.close()


def test_the_template_sidecar_refuses_a_body_over_max_body(sidecar) -> None:
    module, port = sidecar
    # Announced, never sent: the sidecar answers without waiting for it.
    assert _post(port, str(module.MAX_BODY + 1)) == 413
    assert _post(port, "-1") == 400
