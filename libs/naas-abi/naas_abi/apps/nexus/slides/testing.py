"""Sealed browsers for tests that check decks without Chromium (#2205).

- ``CleanBrowser``: every slide renders clean (nothing overflows, the footer shows);
- ``MissingBrowser``: there is no browser (``BrowserUnavailable``), as on a server
  without Chromium.

The render check's own tests measure in Chromium (``tests/render_check_test.py``).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from naas_abi.apps.nexus.slides.browser import BrowserUnavailable
from naas_abi.apps.nexus.slides.port import SealedBrowserPort

_SLIDE = re.compile(
    r'<section class="slide[^"]*"[^>]*data-slide-id="([^"]*)"[^>]*data-layout="([^"]*)"'
)


class CleanBrowser(SealedBrowserPort):
    """Measures each slide of the document as clean; counts what it was shown."""

    def __init__(self) -> None:
        self.documents: list[str] = []

    def evaluate(self, html: str, script: str, arg: Any = None) -> Any:
        self.documents.append(html)
        return [
            {
                "id": slide_id,
                "layout": layout,
                "boxes": [],
                "outside": [],
                "overlaps": [],
                "pictures": [],
                "footer": True,
            }
            for slide_id, layout in _SLIDE.findall(html)
        ]

    def run(self, task: Callable[[Any], Any]) -> Any:
        raise BrowserUnavailable("CleanBrowser has no page")


class MissingBrowser(SealedBrowserPort):
    def evaluate(self, html: str, script: str, arg: Any = None) -> Any:
        raise BrowserUnavailable("no Chromium on this server")

    def run(self, task: Callable[[Any], Any]) -> Any:
        raise BrowserUnavailable("no Chromium on this server")
