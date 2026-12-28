"""The Slides routes' tests run without Chromium: the render check of a save (#2205)
measures every slide as clean, unless a test sets ``app.state.slides_browser``."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def clean_render(monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.services.slides import deck_check
    from naas_abi.apps.nexus.slides.render_check import DEFAULT_CACHE
    from naas_abi.apps.nexus.slides.testing import CleanBrowser

    browser = CleanBrowser()
    monkeypatch.setattr(deck_check, "default_browser", lambda: browser)
    DEFAULT_CACHE.clear()
    yield browser
    DEFAULT_CACHE.clear()
