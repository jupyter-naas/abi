"""abi workspace tool-exec sidecar.

Runs beside a local git checkout and exposes filesystem tools, kept inside the
checkout, and a shell over HTTP. Used by ``local_directory`` coding workspaces
and Slides/Coder runtimes. The shell is not confined to the checkout: it runs as
the sidecar's OS user, with the sidecar's environment, so the isolation is the
runtime's (a per-user container with Coder; none with ``local_directory``,
which is single-user development only).
"""

from __future__ import annotations

import base64
import hmac
import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.realpath(
    os.environ.get("ABI_SIDECAR_ROOT") or os.path.expanduser("~/project")
)
SECRET = os.environ.get("ABI_SIDECAR_SECRET", "")
INSECURE = os.environ.get("ABI_SIDECAR_INSECURE", "").strip() in {
    "1",
    "true",
    "TRUE",
    "yes",
    "YES",
}
PORT = int(os.environ.get("ABI_SIDECAR_PORT", "8378"))
MAX_BODY = 8 * 1024 * 1024
MAX_OUT = 20000
DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600


def _resolve(rel_path: str) -> str:
    candidate = os.path.realpath(os.path.join(ROOT, rel_path.lstrip("/")))
    if candidate != ROOT and not candidate.startswith(ROOT + os.sep):
        raise ValueError(f"path escapes project root: {rel_path}")
    return candidate


def _write_file(body: dict) -> dict:
    path = body["path"]
    target = _resolve(path)
    os.makedirs(os.path.dirname(target) or ROOT, exist_ok=True)
    if body.get("content_base64") is not None:
        try:
            data = base64.b64decode(body["content_base64"], validate=True)
        except (TypeError, ValueError) as exc:
            raise ValueError("content_base64 must be valid base64") from exc
    else:
        content = body.get("content", "")
        if not isinstance(content, str):
            raise ValueError("content must be text")
        data = content.encode("utf-8")
    with open(target, "wb") as fh:
        fh.write(data)
    return {"ok": True, "path": os.path.relpath(target, ROOT), "bytes": len(data)}


def _read_file(body: dict) -> dict:
    target = _resolve(body["path"])
    with open(target, "rb") as fh:
        raw = fh.read(MAX_BODY)
    try:
        text = raw.decode("utf-8")
        return {"ok": True, "path": os.path.relpath(target, ROOT), "content": text}
    except UnicodeDecodeError:
        return {
            "ok": True,
            "path": os.path.relpath(target, ROOT),
            "binary": True,
            "bytes": len(raw),
        }


def _list_dir(body: dict) -> dict:
    target = _resolve(body.get("path", "."))
    entries = []
    for name in sorted(os.listdir(target)):
        full = os.path.join(target, name)
        entries.append({"name": name, "type": "dir" if os.path.isdir(full) else "file"})
    return {"ok": True, "path": os.path.relpath(target, ROOT), "entries": entries}


def _run_terminal(body: dict) -> dict:
    """Run ``command`` through the shell. ``cwd`` (inside the checkout) is
    where it starts, not a limit: it may reach whatever the sidecar's OS user
    may."""
    command = body.get("command")
    if not command or not isinstance(command, str):
        raise ValueError("command (string) is required")
    timeout = min(max(int(body.get("timeout_s", DEFAULT_TIMEOUT)), 1), MAX_TIMEOUT)
    cwd = _resolve(body.get("cwd") or ".")
    if not os.path.isdir(cwd):
        cwd = ROOT
    try:
        proc = subprocess.run(
            command,
            shell=True,  # nosec B602 - the workspace's own shell, isolated by its runtime
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        return {
            "ok": False,
            "timed_out": True,
            "timeout_s": timeout,
            "stdout": out[-MAX_OUT:],
            "stderr": err[-MAX_OUT:],
        }
    return {
        "ok": True,
        "exit_code": proc.returncode,
        "cwd": os.path.relpath(cwd, ROOT),
        "stdout": proc.stdout[-MAX_OUT:],
        "stderr": proc.stderr[-MAX_OUT:],
    }


TOOLS = {
    "write_file": _write_file,
    "read_file": _read_file,
    "list_dir": _list_dir,
    "run_terminal": _run_terminal,
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silence default stderr logging
        pass

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authed(self) -> bool:
        if INSECURE and not SECRET:
            return True
        header = self.headers.get("Authorization", "")
        token = header[7:] if header.startswith("Bearer ") else ""
        if not SECRET or not token:
            return False
        return hmac.compare_digest(token, SECRET)

    def _body_length(self) -> int:
        """The size the request announces for its body, or -1 once it is
        refused: not a size (400), or over ``MAX_BODY`` (413). A refused body
        is never read, and the connection closes after the answer."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if 0 <= length <= MAX_BODY:
            return length
        self.close_connection = True
        if length < 0:
            self._send(400, {"ok": False, "error": "invalid Content-Length"})
        else:
            self._send(
                413, {"ok": False, "error": f"request body over {MAX_BODY} bytes"}
            )
        return -1

    def do_GET(self) -> None:
        if self.path != "/health":
            self._send(404, {"ok": False, "error": "not found"})
            return
        if not self._authed():
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        self._send(200, {"ok": True})

    def do_POST(self) -> None:
        if not self.path.startswith("/tools/"):
            self._send(404, {"ok": False, "error": "not found"})
            return
        if not self._authed():
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        tool = self.path[len("/tools/") :]
        fn = TOOLS.get(tool)
        if fn is None:
            self._send(404, {"ok": False, "error": f"unknown tool: {tool}"})
            return
        length = self._body_length()
        if length < 0:
            return
        try:
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
            self._send(200, fn(body))
        except (ValueError, KeyError) as exc:
            self._send(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._send(500, {"ok": False, "error": str(exc)})


def main() -> None:
    if not SECRET and not INSECURE:
        raise SystemExit(
            "ABI_SIDECAR_SECRET is required "
            "(set ABI_SIDECAR_INSECURE=1 only for explicit local keyless mode)"
        )
    os.makedirs(ROOT, exist_ok=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
