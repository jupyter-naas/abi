from __future__ import annotations

import json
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
