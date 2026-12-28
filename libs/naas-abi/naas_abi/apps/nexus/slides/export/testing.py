"""Fixtures of the export tests: a warm sealed Chromium and LibreOffice, skipped when the
machine has neither, unless ``SLIDES_REQUIRE_CHROMIUM`` / ``SLIDES_REQUIRE_OFFICE`` is
set (CI), where a missing one fails."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest
from naas_abi.apps.nexus.slides import pictures
from naas_abi.apps.nexus.slides.browser import REQUIRE_ENV, BrowserUnavailable
from naas_abi.apps.nexus.slides.export.office import LibreOfficeRenderer

REQUIRE_OFFICE_ENV = "SLIDES_REQUIRE_OFFICE"


@pytest.fixture(scope="session")
def pool() -> Iterator[Any]:
    from naas_abi.apps.nexus.slides.adapters.secondary.chromium_pool import ChromiumPool

    browser = ChromiumPool(1, timeout=180)
    try:
        browser.start()
    except BrowserUnavailable as error:
        if os.environ.get(REQUIRE_ENV):
            raise
        pytest.skip(f"no Chromium: {error}")
    yield browser
    browser.close()


@pytest.fixture(scope="session")
def office() -> LibreOfficeRenderer:
    renderer = LibreOfficeRenderer()
    if renderer.binary is None:
        if os.environ.get(REQUIRE_OFFICE_ENV):
            raise RuntimeError("LibreOffice (soffice) is not installed")
        pytest.skip("no LibreOffice")
    return renderer


def png_assets(src: str) -> str | None:
    """Pictures a PPTX holds as they are (PNG), for tests without a browser."""
    return pictures.landscape() if src.endswith((".png", ".svg")) else None
