"""The platform's provider keys: the engine's secret store, then the
deployment's environment (#921 review: the store no longer serves the
environment itself)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.services import platform_secret as module


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    values: dict[str, str] = {}
    secret = SimpleNamespace(get=lambda name, default=None: values.get(name, default))
    engine = SimpleNamespace(services=SimpleNamespace(secret=secret))
    monkeypatch.setattr(module, "_secret_service", lambda: engine.services.secret)
    return values


def test_the_store_comes_first(stored, monkeypatch):
    stored["OPENAI_API_KEY"] = " stored "
    monkeypatch.setenv("OPENAI_API_KEY", "from-the-environment")
    assert module.platform_secret("OPENAI_API_KEY") == "stored"


def test_a_key_only_the_environment_holds_is_read_there(stored, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "from-the-environment")
    assert module.platform_secret("OPENAI_API_KEY") == "from-the-environment"


def test_nothing_anywhere_is_none(stored, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "  ")
    assert module.platform_secret("OPENAI_API_KEY") is None
    assert module.platform_secret("OPENROUTER_API_KEY") is None


def test_a_reserved_name_is_never_read_from_the_environment(stored, monkeypatch):
    monkeypatch.setenv("NATS_ENGINE_PASSWORD", "broker-password")
    assert module.platform_secret("NATS_ENGINE_PASSWORD") is None
