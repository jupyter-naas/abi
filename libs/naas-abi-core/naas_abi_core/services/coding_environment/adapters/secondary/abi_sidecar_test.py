"""The exec sidecar reads no request body larger than ``MAX_BODY``: an
authenticated caller cannot make it hold an unbounded body in memory."""

from __future__ import annotations

import http.client
import importlib.util
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

SIDECAR = Path(__file__).with_name("abi_sidecar.py")
SECRET = "s3cret"


def _load(path: Path, monkeypatch: pytest.MonkeyPatch, root: Path) -> ModuleType:
    monkeypatch.setenv("ABI_SIDECAR_SECRET", SECRET)
    monkeypatch.setenv("ABI_SIDECAR_ROOT", str(root))
    monkeypatch.delenv("ABI_SIDECAR_INSECURE", raising=False)
    spec = importlib.util.spec_from_file_location(f"sidecar_{abs(hash(path))}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def sidecar(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[tuple[ModuleType, int]]:
    module = _load(SIDECAR, monkeypatch, tmp_path)
    server = module.ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield module, server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _post(port: int, headers: dict[str, str], body: bytes = b"") -> tuple[int, dict]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.putrequest("POST", "/tools/write_file")
        for name, value in headers.items():
            connection.putheader(name, value)
        connection.endheaders()
        if body:
            connection.send(body)
        response = connection.getresponse()
        return response.status, json.loads(response.read() or b"{}")
    finally:
        connection.close()


def test_a_body_over_max_body_is_refused_unread(sidecar) -> None:
    module, port = sidecar
    status, payload = _post(
        port,
        {
            "Authorization": f"Bearer {SECRET}",
            # Announced, never sent: the sidecar answers without waiting for it.
            "Content-Length": str(module.MAX_BODY + 1),
        },
    )
    assert status == 413
    assert payload["ok"] is False


@pytest.mark.parametrize("length", ["-1", "lots"])
def test_an_invalid_content_length_is_refused(sidecar, length: str) -> None:
    _, port = sidecar
    status, payload = _post(
        port, {"Authorization": f"Bearer {SECRET}", "Content-Length": length}
    )
    assert status == 400
    assert payload["ok"] is False


def test_a_body_within_max_body_is_served(sidecar, tmp_path: Path) -> None:
    _, port = sidecar
    body = json.dumps({"path": "a.txt", "content": "hello"}).encode()
    status, payload = _post(
        port,
        {"Authorization": f"Bearer {SECRET}", "Content-Length": str(len(body))},
        body,
    )
    assert status == 200 and payload["ok"] is True
    assert (tmp_path / "a.txt").read_text() == "hello"


def test_a_caller_without_the_secret_is_refused_before_any_read(sidecar) -> None:
    module, port = sidecar
    status, _ = _post(port, {"Content-Length": str(module.MAX_BODY + 1)})
    assert status == 401
