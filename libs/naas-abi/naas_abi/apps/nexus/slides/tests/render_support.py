"""What the render check's browser tests share: Chromium (skipped without it, unless
SLIDES_REQUIRE_CHROMIUM is set), pictures of a given size, and the fixtures of
``fixtures/render/<rule>.json``.

A fixture is a deck and the exact report it gets, with, when the rule needs it:

- ``layouts``: a deploy's own layouts (``<id>: {"layout.yaml", "slide.html"}``), read
  before the built-in ones, as ``slides_template_sources`` adds them;
- ``assets``: pictures the deck's images resolve to, by drive path: ``[width, height]``;
- ``html``: replacements made in the rendered document before it is measured, which
  stand in for an element stylesheet that breaks a rule the deck alone cannot.
"""

from __future__ import annotations

import base64
import json
import os
import struct
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from naas_abi.apps.nexus.slides.browser import REQUIRE_ENV, BrowserUnavailable
from naas_abi.apps.nexus.slides.port import SealedBrowserPort
from naas_abi.apps.nexus.slides.spec import LAYOUTS_DIR

FIXTURES = Path(__file__).parent / "fixtures" / "render"


def chromium_pool() -> Iterator[Any]:
    """A started pool, closed after; a skip without Chromium (unless required)."""
    from naas_abi.apps.nexus.slides.adapters.secondary.chromium_pool import (
        ChromiumPool,
    )

    pool = ChromiumPool(size=1)
    try:
        pool.start()
    except BrowserUnavailable as error:
        if os.environ.get(REQUIRE_ENV):
            raise
        pytest.skip(f"no Chromium: {error}")
    try:
        yield pool
    finally:
        pool.close()


def png(width: int, height: int) -> bytes:
    """A grey PNG of ``width`` × ``height`` px."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = b"".join(b"\x00" + b"\x80" * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def png_uri(width: int, height: int) -> str:
    return "data:image/png;base64," + base64.b64encode(png(width, height)).decode()


class Tampered(SealedBrowserPort):
    """A browser that shows the document with ``replacements`` made in it."""

    def __init__(self, inner: SealedBrowserPort, replacements: list[list[str]]):
        self.inner = inner
        self.replacements = replacements

    def evaluate(self, html: str, script: str, arg: Any = None) -> Any:
        for old, new in self.replacements:
            assert old in html, f"{old!r} is not in the render"
            html = html.replace(old, new)
        return self.inner.evaluate(html, script, arg)

    def run(self, task: Callable[[Any], Any]) -> Any:
        return self.inner.run(task)


def fixture_check(
    fixture: dict[str, Any], tmp_path: Path, browser: SealedBrowserPort
) -> dict[str, Any]:
    """``RenderCheck`` arguments for a fixture: its layouts, pictures and browser."""
    layout_dirs: tuple[Path, ...] = (LAYOUTS_DIR,)
    if fixture.get("layouts"):
        own = tmp_path / "layouts"
        for layout_id, files in fixture["layouts"].items():
            (own / layout_id).mkdir(parents=True)
            for name, text in files.items():
                (own / layout_id / name).write_text(text, encoding="utf-8")
        layout_dirs = (own, LAYOUTS_DIR)
    sizes = fixture.get("assets") or {}

    def assets(src: str) -> str | None:
        if src.startswith("data:"):
            return src
        return png_uri(*sizes[src]) if src in sizes else None

    if fixture.get("html"):
        browser = Tampered(browser, fixture["html"])
    return {"layout_dirs": layout_dirs, "assets": assets, "browser": browser}


def fixtures() -> list[Path]:
    return sorted(FIXTURES.glob("*.json"))


def read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


# The content layouts of a realistic deck, in the order the latency deck uses them.
_CONTENT = (
    "one-column",
    "two-columns",
    "key-figures",
    "text-picture",
    "workflow",
    "comparison",
    "three-columns",
    "graph",
    "four-cells",
    "org-chart",
    "profile",
    "frame",
)


def latency_deck(theme: str = "default") -> dict[str, Any]:
    """Twenty slides, every slot at 100 % of its capacity (the stress gallery's
    values), valid at every level on ``theme``'s capacities: a cover, an agenda, five
    sections of two or three content slides each, and a closing slide."""
    from naas_abi.apps.nexus.slides.gallery import stress_deck
    from naas_abi.apps.nexus.slides.render import sync_agenda

    stress = {s["layout"]: s for s in reversed(stress_deck(theme)["slides"])}
    slides = [dict(stress["cover"], id="s1"), dict(stress["agenda"], id="s2")]
    content = iter(_CONTENT)
    for rank in range(5):
        slides.append(
            {
                "id": f"s{len(slides) + 1}",
                "layout": "section",
                "slots": {"title": f"Part {rank + 1}"},
            }
        )
        for _ in range(3 if rank < 2 else 2):
            slides.append(dict(stress[next(content)], id=f"s{len(slides) + 1}"))
    slides.append(dict(stress["closing"], id=f"s{len(slides) + 1}"))
    assert len(slides) == 20
    for slide in slides:  # unique titles, each as long as the gallery's
        title = slide["slots"].get("title")
        if isinstance(title, str) and len(title) > 4 and slide["layout"] != "section":
            slide["slots"] = {
                **slide["slots"],
                "title": f"{title[:-3]} {slide['id'][1:]:>2}",
            }
    return sync_agenda({"version": 1, "theme": theme, "slides": slides})
