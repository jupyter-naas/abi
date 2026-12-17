"""How api() runs uvicorn: no reload by default, a log level of its own."""

import sys
import types

import pytest
from naas_abi_core.apps.api import api as api_module
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ApiConfiguration,
)


@pytest.fixture
def uvicorn_run(monkeypatch) -> list[dict]:
    """Starts the API without serving; records what uvicorn.run was given."""
    runs: list[dict] = []
    monkeypatch.setitem(
        sys.modules, "uvicorn", types.SimpleNamespace(run=lambda **kw: runs.append(kw))
    )
    monkeypatch.setattr(api_module, "get_app", lambda: "app")
    monkeypatch.setattr(api_module, "_nats_mode", False)
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    monkeypatch.delenv("ABI_API_RELOAD", raising=False)
    return runs


def _start(monkeypatch, **api_settings) -> None:
    monkeypatch.setattr(
        api_module, "api_runtime_configuration", ApiConfiguration(**api_settings)
    )
    api_module.api()


def test_reload_is_off_by_default():
    assert ApiConfiguration().reload is False


def test_by_default_the_app_is_served_without_reload_at_info(monkeypatch, uvicorn_run):
    _start(monkeypatch)

    (run,) = uvicorn_run
    assert run["reload"] is False
    assert run["app"].app == "app"
    assert run["log_level"] == "info"


def test_forwarded_headers_are_read_by_the_app_not_by_uvicorn(monkeypatch, uvicorn_run):
    """H9: uvicorn's own proxy headers trust addresses only; the app's
    middleware also trusts the proxy by its name (`caddy`, `dokploy-traefik`)."""
    from naas_abi_core.apps.api.proxy_headers import ProxyHeadersMiddleware

    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1,caddy")
    _start(monkeypatch)

    (run,) = uvicorn_run
    assert run["proxy_headers"] is False
    assert "forwarded_allow_ips" not in run
    assert isinstance(run["app"], ProxyHeadersMiddleware)
    assert run["app"].trusted.spec == "127.0.0.1,caddy"


def test_reload_does_not_force_debug(monkeypatch, uvicorn_run):
    _start(monkeypatch, reload=True)

    (run,) = uvicorn_run
    assert run["reload"] is True
    assert run["app"] == "naas_abi_core.apps.api.api:get_served_app"
    assert run["log_level"] == "info"


def test_abi_api_reload_turns_reload_on(monkeypatch, uvicorn_run):
    # What `abi dev up` sets: local development, whatever the config says.
    monkeypatch.setenv("ABI_API_RELOAD", "true")

    _start(monkeypatch, reload=False)

    (run,) = uvicorn_run
    assert run["reload"] is True
    assert run["app"] == "naas_abi_core.apps.api.api:get_served_app"


@pytest.mark.parametrize(
    ("value", "configured", "expected"),
    [
        ("false", True, False),
        ("0", True, False),
        ("YES", False, True),
        ("", True, True),
        ("maybe", True, True),
        ("maybe", False, False),
    ],
)
def test_abi_api_reload_values(monkeypatch, value, configured, expected):
    monkeypatch.setenv("ABI_API_RELOAD", value)

    assert api_module._reload_enabled(configured) is expected


def test_the_engine_log_level_does_not_reach_uvicorn(monkeypatch, uvicorn_run):
    # LOG_LEVEL=DEBUG in the local stacks: uvicorn at debug logs session cookies.
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")

    _start(monkeypatch, reload=True)

    assert uvicorn_run[0]["log_level"] == "info"


def test_the_configured_log_level_is_used(monkeypatch, uvicorn_run):
    _start(monkeypatch, log_level="WARNING")

    assert uvicorn_run[0]["log_level"] == "warning"


@pytest.mark.parametrize(
    ("value", "level"),
    [
        ("WARN", "warning"),
        ("SUCCESS", "info"),
        ("trace", "trace"),
        (" Error ", "error"),
        ("loud", "info"),
        ("", "info"),
        (None, "info"),
    ],
)
def test_levels_map_to_uvicorn_levels(value, level):
    assert api_module._uvicorn_log_level(value) == level
