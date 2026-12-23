"""Shared fixtures of the CLI's tests."""

from __future__ import annotations

import importlib

import pytest


@pytest.fixture(autouse=True)
def _no_chromium_install(monkeypatch: pytest.MonkeyPatch) -> None:
    """`abi dev up` installs Playwright's headless shell when the machine has no
    Chromium (slides_chromium.ensure_for_dev): never from a test, which would run
    `uv run` and download a browser. Its own tests call the helper directly."""
    # `naas_abi_cli.cli.dev` is also the click group the package exports under the
    # module's name: import the module explicitly.
    dev = importlib.import_module("naas_abi_cli.cli.dev")
    monkeypatch.setattr(dev, "_ensure_slides_chromium", lambda: None)
