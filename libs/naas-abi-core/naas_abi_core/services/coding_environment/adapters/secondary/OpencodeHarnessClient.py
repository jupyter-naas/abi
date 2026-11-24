"""Minimal sync HTTP client for an OpenCode ``serve`` instance in a sandbox."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any


class OpencodeHarnessError(Exception):
    """Base error for harness HTTP failures."""


class OpencodeHarnessUnavailableError(OpencodeHarnessError):
    """Harness server is not reachable or not healthy."""


class OpencodeHarnessRequestError(OpencodeHarnessError):
    def __init__(self, status_code: int, body: str):
        super().__init__(f"opencode request failed ({status_code}): {body}")
        self.status_code = status_code
        self.body = body


def is_healthy(base_url: str, *, timeout_s: float = 1.0) -> bool:
    url = f"{base_url.rstrip('/')}/global/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:  # nosec B310
            payload = json.loads(resp.read().decode("utf-8"))
            return isinstance(payload, dict) and payload.get("healthy") is True
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return False


def wait_for_healthy(
    base_url: str, *, timeout_s: float = 15.0, poll_s: float = 0.25
) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if is_healthy(base_url):
            return True
        time.sleep(poll_s)
    return False


def _model_payload(model: str | None) -> dict[str, str] | None:
    if not model:
        return None
    model_value = model.strip()
    if not model_value or "/" not in model_value:
        return None
    provider_id, model_id = model_value.split("/", 1)
    provider_id = provider_id.strip()
    model_id = model_id.strip()
    if not provider_id or not model_id:
        return None
    return {"providerID": provider_id, "modelID": model_id}


def _request_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # nosec B310
            body = resp.read().decode("utf-8").strip()
            if not body:
                return {}
            parsed = json.loads(body)
            return parsed if isinstance(parsed, dict) else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise OpencodeHarnessRequestError(exc.code, body) from exc
    except urllib.error.URLError as exc:
        raise OpencodeHarnessUnavailableError(str(exc)) from exc


def _extract_text(parts: list[dict[str, Any]]) -> str:
    chunks: list[str] = []
    for part in parts:
        text = part.get("text") or part.get("content")
        if isinstance(text, str) and text.strip():
            chunks.append(text.strip())
    return "\n".join(chunks).strip()


def _extract_parts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    parts = payload.get("parts")
    if isinstance(parts, list):
        return [part for part in parts if isinstance(part, dict)]
    message = payload.get("message")
    if isinstance(message, dict) and isinstance(message.get("parts"), list):
        return [part for part in message["parts"] if isinstance(part, dict)]
    return []


def create_session(base_url: str, *, title: str = "abi-coding-harness") -> str:
    payload = _request_json(
        "POST",
        f"{base_url.rstrip('/')}/session",
        {"title": title},
        timeout_s=30.0,
    )
    session_id = (
        payload.get("id")
        or payload.get("session", {}).get("id")
        or payload.get("session_id")
    )
    if not session_id:
        raise OpencodeHarnessRequestError(200, json.dumps(payload))
    return str(session_id)


def answer_task_permission(
    base_url: str,
    sessions: str | set[str],
    event: dict[str, Any],
    answered: set[str],
) -> bool:
    """Answer ``once`` to a permission request of the task's sessions (its own
    and its subagents'): the user approved the task they run
    (``run_coding_harness_task`` asks first). Another session's request is left
    to whoever runs it. The id is recorded once answered, so a failed answer is
    tried again when the request comes back; raises ``OpencodeHarnessError``."""
    if not str(event.get("type") or "").startswith("permission."):
        return False
    properties = event.get("properties") or {}
    owned = {sessions} if isinstance(sessions, str) else sessions
    if not isinstance(properties, dict) or properties.get("sessionID") not in owned:
        return False
    session_id = str(properties["sessionID"])
    permission_id = str(properties.get("id") or "")
    if not permission_id.startswith("per_") or permission_id in answered:
        return False
    _request_json(
        "POST",
        f"{base_url.rstrip('/')}/session/{session_id}/permissions/{permission_id}",
        {"response": "once"},
        timeout_s=10.0,
    )
    answered.add(permission_id)
    return True


def follow_child_session(sessions: set[str], event: dict[str, Any]) -> bool:
    """Add a session created under one of ``sessions`` (a subagent of the task,
    OpenCode's ``task`` tool) to them."""
    if event.get("type") not in ("session.created", "session.updated"):
        return False
    properties = event.get("properties") or {}
    info = properties.get("info") if isinstance(properties, dict) else None
    if not isinstance(info, dict):
        return False
    child, parent = info.get("id"), info.get("parentID")
    if not child or parent not in sessions or child in sessions:
        return False
    sessions.add(str(child))
    return True


def _open_events(url: str) -> Any:
    return urllib.request.urlopen(url, timeout=None)  # nosec B310


class _ApprovedTaskPermissions:
    """While an approved task runs, answer the permission requests of its
    session and of the subagent sessions it creates.

    The sandbox's OpenCode asks before a command, an edit or a fetch
    (``OPENCODE_PERMISSION``); a task the user approved as a whole is answered
    for until it ends. The task is sent once the event stream is subscribed
    (its first line, OpenCode's ``server.connected``), so no early request is
    missed; one answer that fails does not stop the watch."""

    SUBSCRIBE_TIMEOUT_S = 10.0

    def __init__(self, base_url: str, session_id: str) -> None:
        self._base_url = base_url
        self.sessions: set[str] = {session_id}
        self.answered: set[str] = set()
        self._stop = threading.Event()
        self._subscribed = threading.Event()
        self._response: Any = None
        self._thread = threading.Thread(
            target=self._watch, name="opencode-task-permissions", daemon=True
        )

    def __enter__(self) -> None:
        self._thread.start()
        # Past the timeout the task goes anyway: the watch may still catch up.
        self._subscribed.wait(self.SUBSCRIBE_TIMEOUT_S)

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        response = self._response
        if response is not None:
            try:
                response.close()
            except OSError:
                pass

    def handle(self, event: dict[str, Any]) -> None:
        follow_child_session(self.sessions, event)
        for _attempt in range(2):
            try:
                answer_task_permission(
                    self._base_url, self.sessions, event, self.answered
                )
                return
            except (OpencodeHarnessError, OSError):
                continue

    def _watch(self) -> None:
        try:
            self._response = _open_events(f"{self._base_url.rstrip('/')}/event")
            for raw in self._response:
                self._subscribed.set()
                if self._stop.is_set():
                    return
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line.removeprefix("data:").strip())
                except json.JSONDecodeError:
                    continue
                if isinstance(event, dict):
                    self.handle(event)
        except (OSError, ValueError):
            return
        finally:
            self._subscribed.set()


def run_task(
    base_url: str,
    message: str,
    *,
    model: str | None = None,
    session_id: str | None = None,
    timeout_s: float = 600.0,
) -> dict[str, Any]:
    """Send a task to OpenCode and return assistant text plus session id."""
    if not wait_for_healthy(base_url, timeout_s=min(15.0, timeout_s)):
        return {"error": "OpenCode harness is not healthy", "session_id": session_id}

    active_session = session_id
    try:
        if not active_session:
            active_session = create_session(base_url)
        body: dict[str, Any] = {
            "parts": [{"type": "text", "text": message}],
            "noReply": False,
        }
        model_payload = _model_payload(model)
        if model_payload is not None:
            body["model"] = model_payload
        with _ApprovedTaskPermissions(base_url, active_session):
            payload = _request_json(
                "POST",
                f"{base_url.rstrip('/')}/session/{active_session}/message",
                body,
                timeout_s=timeout_s,
            )
        text = _extract_text(_extract_parts(payload))
        return {
            "session_id": active_session,
            "completion": text,
            "raw_parts": _extract_parts(payload),
        }
    except OpencodeHarnessError as exc:
        return {"error": str(exc), "session_id": active_session}
