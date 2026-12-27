import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.model_registry.adapters.secondary.model_registry_client import (
    ModelRegistryNATSClient,
)
from naas_abi_core.services.model_registry.ModelRegistryPort import ModelNotFoundError
from naas_abi_sdk.transport import RPCError


def test_local_bootstrap_and_remote_error_translation(monkeypatch):
    owner = Mock()
    client = ModelRegistryNATSClient(
        owner, "nats://unused:4222", TEST_TOKENS.source("engine")
    )
    model = Mock()
    client.register("id", model)
    owner.register.assert_called_once_with("id", model)
    monkeypatch.setattr(
        "naas_abi_core.engine.nats_runtime.run_coro",
        lambda coroutine, timeout: asyncio.run(coroutine),
    )
    client.remote.get_chat_model = AsyncMock(
        side_effect=RPCError("MODEL_NOT_FOUND", "missing")
    )
    with pytest.raises(ModelNotFoundError):
        client.get_chat_model("id")
    client.remote.get_chat_model.assert_awaited_once_with("id", None)


def test_a_provider_refusal_keeps_its_code(monkeypatch):
    client = ModelRegistryNATSClient(
        Mock(), "nats://unused:4222", TEST_TOKENS.source("engine")
    )
    monkeypatch.setattr(
        "naas_abi_core.engine.nats_runtime.run_coro",
        lambda coroutine, timeout: asyncio.run(coroutine),
    )
    client.remote.get_chat_model = AsyncMock(
        side_effect=RPCError("MODEL_CREDITS_EXHAUSTED", "masked")
    )
    with pytest.raises(RPCError) as failure:
        client.get_chat_model("id")
    assert failure.value.code == "MODEL_CREDITS_EXHAUSTED"


def test_a_remote_embedding_model_keeps_its_query_template():
    from types import SimpleNamespace

    remote = SimpleNamespace(
        model_id="qwen3-embedding-0.6b",
        provider="local",
        model=Mock(),
        name=None,
        description=None,
        model_type="embedding",
        metadata={
            "dimensions": 1024,
            "query_template": "Instruct: {task}\nQuery:{text}",
            "query_task": None,
        },
    )
    model = ModelRegistryNATSClient._wrap(remote)
    assert model.dimensions == 1024
    assert model.query_template == "Instruct: {task}\nQuery:{text}"
    assert model.query_task is None
    assert model.query_text("Ada").endswith("\nQuery:Ada")


def test_a_remote_embedding_model_from_an_older_engine_declares_no_template():
    from types import SimpleNamespace

    remote = SimpleNamespace(
        model_id="acme-embed",
        provider="acme",
        model=Mock(),
        name=None,
        description=None,
        model_type="embedding",
        metadata={"dimensions": 3},
    )
    model = ModelRegistryNATSClient._wrap(remote)
    assert model.query_template is None
    assert model.query_text("Ada") == "Ada"
