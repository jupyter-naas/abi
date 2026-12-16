"""The API chat demo calls Nexus's gateway with a personal API key
(``NEXUS_ACCESS_TOKEN``), never the shared deployment key. The gateway keeps
the conversation through the ``abi-chat`` marker of its replies: the demo sends
it back and never shows it."""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).with_name("chat_interface_api.py"))


@pytest.fixture
def environment(monkeypatch: pytest.MonkeyPatch):
    """No ``.env`` of the developer's, no Postgres, the old deployment key set."""
    for name in ("NEXUS_ACCESS_TOKEN", "NEXUS_WORKSPACE_ID", "POSTGRES_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ABI_API" + "_KEY", "deployment-key")
    monkeypatch.setenv("ABI_API_BASE", "http://nexus.test/")
    with patch("dotenv.load_dotenv"):
        yield monkeypatch


def test_the_demo_needs_a_personal_api_key(environment) -> None:
    at = AppTest.from_file(APP).run(timeout=30)

    [error] = at.error
    assert "NEXUS_ACCESS_TOKEN" in error.value
    assert "abi_pk_" in error.value


def test_the_demo_asks_the_gateway_with_the_personal_api_key(environment) -> None:
    environment.setenv("NEXUS_ACCESS_TOKEN", "abi_pk_example_secret")
    environment.setenv("NEXUS_WORKSPACE_ID", "ws-1")
    posted: list[dict] = []

    def post(url, json=None, headers=None, params=None, timeout=None):
        posted.append({"url": url, "json": json, "headers": headers, "params": params})
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"choices": [{"message": {"content": "Hello from Abi"}}]},
        )

    with (
        patch("requests.post", post),
        patch("requests.get", lambda *a, **k: SimpleNamespace(status_code=200)),
    ):
        at = AppTest.from_file(APP).run(timeout=30)
        at.chat_input[0].set_value("Hi").run(timeout=30)

    [call] = posted
    assert call["url"] == "http://nexus.test/api/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer abi_pk_example_secret"
    assert call["params"] == {"workspace_id": "ws-1"}
    assert call["json"] == {
        "model": "Abi",
        "messages": [{"role": "user", "content": "Hi"}],
        "stream": False,
    }
    assert "deployment-key" not in str(call)
    assert any("Hello from Abi" in m.value for m in at.markdown)


MARKER = "<!-- abi-chat:0123456789abcdef -->"


def _gateway(posted: list[dict]):
    """A gateway that answers like Nexus's: the reply ends with the marker of
    the conversation's thread."""

    def post(url, json=None, headers=None, params=None, timeout=None):
        posted.append({"url": url, "json": json})
        content = f"Answer {len(posted)}\n\n{MARKER}"
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"choices": [{"message": {"content": content}}]},
        )

    return post


def _shown(at: AppTest) -> str:
    return "\n".join(m.value for m in at.markdown)


def test_a_follow_up_sends_the_marker_back_and_the_page_hides_it(environment) -> None:
    environment.setenv("NEXUS_ACCESS_TOKEN", "abi_pk_example_secret")
    posted: list[dict] = []

    with (
        patch("requests.post", _gateway(posted)),
        patch("requests.get", lambda *a, **k: SimpleNamespace(status_code=200)),
    ):
        at = AppTest.from_file(APP).run(timeout=30)
        at.chat_input[0].set_value("Hi").run(timeout=30)
        at.chat_input[0].set_value("And then?").run(timeout=30)

    assert [m for m in posted[1]["json"]["messages"]] == [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": f"Answer 1\n\n{MARKER}"},
        {"role": "user", "content": "And then?"},
    ]
    assert "Answer 1" in _shown(at) and "Answer 2" in _shown(at)
    assert "abi-chat" not in _shown(at)


def test_a_new_chat_starts_a_new_gateway_thread(environment) -> None:
    environment.setenv("NEXUS_ACCESS_TOKEN", "abi_pk_example_secret")
    posted: list[dict] = []

    with (
        patch("requests.post", _gateway(posted)),
        patch("requests.get", lambda *a, **k: SimpleNamespace(status_code=200)),
    ):
        at = AppTest.from_file(APP).run(timeout=30)
        at.chat_input[0].set_value("Hi").run(timeout=30)
        at.button(key="new_chat").click().run(timeout=30)
        assert "Answer 1" not in _shown(at)
        at.chat_input[0].set_value("Hello again").run(timeout=30)

    assert posted[1]["json"]["messages"] == [{"role": "user", "content": "Hello again"}]


def test_the_page_reads_no_checkpoint_threads(environment) -> None:
    """The gateway's threads are not listed from the database: a thread id is
    the key to its conversation, and the gateway does not tie it to a user."""
    environment.setenv("NEXUS_ACCESS_TOKEN", "abi_pk_example_secret")
    environment.setenv("POSTGRES_URL", "postgresql://demo@localhost/abi")
    connects: list[object] = []
    psycopg = ModuleType("psycopg")
    psycopg.Connection = SimpleNamespace(connect=lambda *a, **k: connects.append(a))  # type: ignore[attr-defined]
    rows = ModuleType("psycopg.rows")
    rows.dict_row = object()  # type: ignore[attr-defined]
    environment.setitem(sys.modules, "psycopg", psycopg)
    environment.setitem(sys.modules, "psycopg.rows", rows)

    with patch("requests.get", lambda *a, **k: SimpleNamespace(status_code=200)):
        at = AppTest.from_file(APP).run(timeout=30)

    assert connects == []
    assert not at.exception
    assert not [b for b in at.button if (b.key or "").startswith("thread_")]
