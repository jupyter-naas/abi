from __future__ import annotations

import json
import time
from unittest.mock import patch

from naas_abi_core.services.coding_environment.adapters.secondary.OpencodeHarnessClient import (
    _extract_text,
    create_session,
    is_healthy,
    run_task,
)


def test_extract_text_joins_parts() -> None:
    assert _extract_text([{"type": "text", "text": "hello"}, {"text": "world"}]) == (
        "hello\nworld"
    )


def test_is_healthy_true() -> None:
    payload = json.dumps({"healthy": True}).encode()

    class FakeResp:
        def read(self) -> bytes:
            return payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    with patch("urllib.request.urlopen", return_value=FakeResp()):
        assert is_healthy("http://127.0.0.1:18200") is True


def test_create_session_parses_id() -> None:
    payload = json.dumps({"id": "sess-1"}).encode()

    class FakeResp:
        def read(self) -> bytes:
            return payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    with patch("urllib.request.urlopen", return_value=FakeResp()):
        assert create_session("http://127.0.0.1:18200") == "sess-1"


def test_run_task_unhealthy() -> None:
    with patch(
        "naas_abi_core.services.coding_environment.adapters.secondary.OpencodeHarnessClient.wait_for_healthy",
        return_value=False,
    ):
        result = run_task("http://127.0.0.1:18200", "fix tests")
    assert result["error"]
    assert "not healthy" in result["error"]


def test_an_approved_task_answers_its_own_sessions_permissions_only(
    monkeypatch,
) -> None:
    """#908: the sandbox's OpenCode asks before commands and edits; a task the
    user approved answers ``once`` for its session, never for another one."""
    from naas_abi_core.services.coding_environment.adapters.secondary import (
        OpencodeHarnessClient as client,
    )

    posted: list[tuple[str, dict]] = []

    def _post(method: str, url: str, payload: dict | None = None, **_: object) -> dict:
        posted.append((url, payload or {}))
        return {}

    monkeypatch.setattr(client, "_request_json", _post)
    answered: set[str] = set()

    def event(session: str, pid: str) -> dict:
        return {
            "type": "permission.updated",
            "properties": {"sessionID": session, "id": pid},
        }

    assert client.answer_task_permission(
        "http://h", "ses_1", event("ses_1", "per_1"), answered
    )
    assert not client.answer_task_permission(
        "http://h", "ses_1", event("ses_1", "per_1"), answered
    )
    assert not client.answer_task_permission(
        "http://h", "ses_1", event("ses_2", "per_2"), answered
    )
    assert not client.answer_task_permission(
        "http://h",
        "ses_1",
        {"type": "message.part.updated", "properties": {}},
        answered,
    )
    assert posted == [
        ("http://h/session/ses_1/permissions/per_1", {"response": "once"})
    ]


def _line(event: dict) -> bytes:
    return f"data: {json.dumps(event)}\n".encode()


def _permission(session: str, pid: str) -> dict:
    return {
        "type": "permission.updated",
        "properties": {"sessionID": session, "id": pid},
    }


def test_a_request_right_after_the_task_starts_is_answered(monkeypatch) -> None:
    """Review round 2: the task is sent only once the event stream is
    subscribed, so a request OpenCode emits at once is not missed."""
    import threading

    from naas_abi_core.services.coding_environment.adapters.secondary import (
        OpencodeHarnessClient as client,
    )

    subscribed = threading.Event()
    task_sent = threading.Event()
    done = threading.Event()
    posted: list[str] = []

    class _Events:
        def __iter__(self):
            subscribed.set()
            yield _line({"type": "server.connected", "properties": {}})
            task_sent.wait(5)
            yield _line(_permission("ses_1", "per_1"))
            done.wait(5)

        def close(self) -> None:
            done.set()

    def _request(
        method: str, url: str, payload: dict | None = None, **_: object
    ) -> dict:
        if url.endswith("/message"):
            assert subscribed.is_set(), "the task went out before the subscription"
            task_sent.set()
            deadline = time.monotonic() + 5
            while not posted and time.monotonic() < deadline:
                time.sleep(0.01)
            return {"parts": [{"text": "done"}]}
        posted.append(url)
        return {}

    monkeypatch.setattr(client, "wait_for_healthy", lambda *a, **k: True)
    monkeypatch.setattr(client, "_open_events", lambda url: _Events())
    monkeypatch.setattr(client, "_request_json", _request)

    out = client.run_task("http://h", "fix it", session_id="ses_1")

    assert out["completion"] == "done"
    assert posted == ["http://h/session/ses_1/permissions/per_1"]


def test_a_failed_answer_does_not_stop_the_watch() -> None:
    from naas_abi_core.services.coding_environment.adapters.secondary import (
        OpencodeHarnessClient as client,
    )

    calls: list[str] = []

    def _request(
        method: str, url: str, payload: dict | None = None, **_: object
    ) -> dict:
        calls.append(url)
        if url.endswith("per_1") and calls.count(url) <= 2:
            raise client.OpencodeHarnessUnavailableError("connection reset")
        return {}

    watch = client._ApprovedTaskPermissions("http://h", "ses_1")
    original = client._request_json
    client._request_json = _request  # type: ignore[assignment]
    try:
        watch.handle(_permission("ses_1", "per_1"))  # both tries fail
        watch.handle(_permission("ses_1", "per_2"))
        watch.handle(_permission("ses_1", "per_1"))  # asked again: answered
    finally:
        client._request_json = original  # type: ignore[assignment]

    assert watch.answered == {"per_1", "per_2"}


def test_a_subagent_sessions_requests_are_answered_another_sessions_are_not(
    monkeypatch,
) -> None:
    from naas_abi_core.services.coding_environment.adapters.secondary import (
        OpencodeHarnessClient as client,
    )

    posted: list[str] = []

    def _post(method: str, url: str, payload: dict | None = None, **_: object) -> dict:
        posted.append(url)
        return {}

    monkeypatch.setattr(client, "_request_json", _post)
    watch = client._ApprovedTaskPermissions("http://h", "ses_1")
    for event in (
        {
            "type": "session.created",
            "properties": {"info": {"id": "ses_child", "parentID": "ses_1"}},
        },
        {
            "type": "session.created",
            "properties": {"info": {"id": "ses_grand", "parentID": "ses_child"}},
        },
        {
            "type": "session.created",
            "properties": {"info": {"id": "ses_x", "parentID": "ses_other"}},
        },
        _permission("ses_child", "per_c"),
        _permission("ses_grand", "per_g"),
        _permission("ses_x", "per_x"),
        _permission("ses_other", "per_o"),
    ):
        watch.handle(event)

    assert posted == [
        "http://h/session/ses_child/permissions/per_c",
        "http://h/session/ses_grand/permissions/per_g",
    ]
