"""The requests OpenAIIntegration sends, against a stand-in for OpenAI's API."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import openai
import pytest
from naas_abi_core.services.cache.adapters.secondary.CacheFSAdapter import (
    CacheFSAdapter,
)
from naas_abi_core.services.object_storage.ObjectStorageFactory import (
    ObjectStorageFactory,
)
from naas_abi_marketplace.ai.chatgpt.integrations import OpenAIIntegration as module


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[dict[str, Any]]:
    """The bodies posted to Chat Completions, which answers "Paris"."""
    sent: list[dict[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        sent.append(body)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "Paris"},
                    }
                ],
            },
        )

    def client(api_key: str) -> openai.OpenAI:
        return openai.OpenAI(
            api_key=api_key,
            base_url="https://api.openai.com/v1",
            http_client=httpx.Client(transport=httpx.MockTransport(answer)),
        )

    monkeypatch.setattr(module, "OpenAI", client)
    monkeypatch.setattr(
        module.cache.cold, "adapter", CacheFSAdapter(str(tmp_path / "cache"))
    )
    return sent


@pytest.fixture
def configuration(tmp_path: Path) -> module.OpenAIIntegrationConfiguration:
    return module.OpenAIIntegrationConfiguration(
        api_key="test-key-not-used",
        datastore_path="chatgpt",
        object_storage=ObjectStorageFactory.ObjectStorageServiceFS(
            str(tmp_path / "datastore")
        ),
    )


def test_defaults_send_a_supported_model_without_temperature(
    requests: list[dict[str, Any]],
    configuration: module.OpenAIIntegrationConfiguration,
) -> None:
    integration = module.OpenAIIntegration(configuration)

    answer = integration.create_chat_completion(prompt="Capital of France?")

    assert answer == {"content": "Paris"}
    assert requests == [
        {
            "model": "gpt-6.2-sol",
            "messages": [
                {"role": "developer", "content": "You are a helpful assistant."},
                {"role": "user", "content": "Capital of France?"},
            ],
        }
    ]


@pytest.mark.parametrize(
    ("model", "sent"),
    [
        ("gpt-4.1-mini", True),
        ("gpt-4o", True),
        ("ft:gpt-4.1-mini-2025-04-14:org::id", True),
        ("gpt-6.1-terra", False),
        ("gpt-5.6-sol", False),
        ("o3", False),
        ("ft:o4-mini-2025-04-16:org::id", False),
    ],
)
def test_temperature_goes_only_to_models_that_accept_it(
    requests: list[dict[str, Any]],
    configuration: module.OpenAIIntegrationConfiguration,
    model: str,
    sent: bool,
) -> None:
    integration = module.OpenAIIntegration(configuration)

    integration.create_chat_completion(prompt="Hi", model=model, temperature=0.7)

    assert requests[0].get("temperature") == (0.7 if sent else None)


def test_tool_uses_the_default_model(
    requests: list[dict[str, Any]],
    configuration: module.OpenAIIntegrationConfiguration,
) -> None:
    tools = {tool.name: tool for tool in module.as_tools(configuration)}

    answer = tools["openai_create_chat_completion"].invoke(
        {"prompt": "Capital of France?", "system_prompt": "Be brief."}
    )

    assert answer == {"content": "Paris"}
    assert requests[0]["model"] == "gpt-6.2-sol"
    assert "temperature" not in requests[0]


def test_the_completion_is_saved_as_json(
    requests: list[dict[str, Any]],
    configuration: module.OpenAIIntegrationConfiguration,
) -> None:
    module.OpenAIIntegration(configuration).create_chat_completion(prompt="Hi")

    saved = json.loads(
        configuration.object_storage.get_object(
            "chatgpt/completions/gpt-6.2-sol", "gpt-6.2-sol_0.3.json"
        )
    )
    assert saved["choices"][0]["message"]["content"] == "Paris"
