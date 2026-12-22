"""Headless Chromium for the slides: capacity measurement, the stress gallery and,
later, the render check (#2205).

Playwright drives it. The browser is ``SLIDES_CHROMIUM`` when set, else an installed
Chrome or Chromium, else Playwright's own (``playwright install chromium``). Without
either, ``BrowserUnavailable`` is raised: the tests skip, unless
``SLIDES_REQUIRE_CHROMIUM`` is set, as in CI.

``OVERFLOW_JS`` is the one overflow rule: a box marked ``data-fit`` (a slot's box, an
agenda row) overflows by how far anything it holds reaches past its edges, in px,
whether its text grows down, up (a box anchored at the bottom) or sideways.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from collections.abc import Iterator
from typing import Any

CHROMIUM_ENV = "SLIDES_CHROMIUM"
REQUIRE_ENV = "SLIDES_REQUIRE_CHROMIUM"
_CANDIDATES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")


class BrowserUnavailable(RuntimeError):
    """No Chromium to render with."""


def chromium_executable() -> str | None:
    """``SLIDES_CHROMIUM``, else the first Chrome or Chromium on ``PATH``, else None
    (Playwright's own browser)."""
    configured = os.environ.get(CHROMIUM_ENV, "").strip()
    if configured:
        return configured
    for name in _CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    return None


@contextlib.contextmanager
def chromium_page(
    width: int = 1280, height: int = 720, scale: float = 1
) -> Iterator[Any]:
    """A page of a headless Chromium, closed on exit."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise BrowserUnavailable(f"playwright is not installed: {error}") from error
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(executable_path=chromium_executable())
        except Exception as error:  # no browser installed, no sandbox…
            raise BrowserUnavailable(str(error).splitlines()[0]) from error
        try:
            yield browser.new_page(
                viewport={"width": width, "height": height}, device_scale_factor=scale
            )
        finally:
            browser.close()


def load(page: Any, html: str) -> None:
    """Show ``html`` and wait for its fonts."""
    page.set_content(html, wait_until="load")
    page.evaluate("() => document.fonts.ready.then(() => true)")


# How far, in px, what a [data-fit] box holds reaches past its edges.
OVERFLOW_JS = """() => {
window.__slidesOverflow = (box) => {
  const r = box.getBoundingClientRect();
  let top = r.top, bottom = r.bottom, left = r.left, right = r.right;
  for (const el of box.querySelectorAll('*')) {
    const c = el.getBoundingClientRect();
    if (!c.width && !c.height) continue;
    top = Math.min(top, c.top); bottom = Math.max(bottom, c.bottom);
    left = Math.min(left, c.left); right = Math.max(right, c.right);
  }
  return Math.max(r.top - top, bottom - r.bottom, r.left - left, right - r.right,
                  box.scrollWidth - box.clientWidth, 0);
};
return true;
}"""

# Every [data-fit] box of the page that overflows: [slide id, slot, item, px].
CHECK_JS = """() => {
  const out = [];
  for (const box of document.querySelectorAll('[data-fit]')) {
    const px = window.__slidesOverflow(box);
    if (px <= 0.5) continue;
    const slide = box.closest('section.slide');
    const slot = box.closest('[data-slot]');
    let item = null;
    if (slot && slot !== box) item = [...slot.querySelectorAll('[data-fit]')].indexOf(box) + 1;
    out.push([slide ? slide.dataset.slideId : null, slot ? slot.dataset.slot : null, item,
              Math.round(px * 10) / 10]);
  }
  return out;
}"""


def overflows(page: Any) -> list[tuple[str | None, str | None, int | None, float]]:
    """The boxes of the loaded page that overflow: slide id, slot, item (from 1, in a
    slot of rows) and by how many px."""
    page.evaluate(OVERFLOW_JS)
    return [tuple(row) for row in page.evaluate(CHECK_JS)]  # type: ignore[misc]
