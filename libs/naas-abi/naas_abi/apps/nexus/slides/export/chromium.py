"""What the exports ask of the sealed Chromium (``port.SealedBrowserPort``): the PDF of
the HTML render, a picture PowerPoint cannot hold (an SVG) as a PNG, and, for the parity
gate, each slide's picture and words.

Each task runs on a sealed page (``browser.sealed_context``: no script of the page, no
request but ``data:`` URIs), the document shown with ``browser.load``.
"""

from __future__ import annotations

import html as html_lib
from typing import Any

from naas_abi.apps.nexus.slides.browser import load
from naas_abi.apps.nexus.slides.export.office import Word
from naas_abi.apps.nexus.slides.port import SealedBrowserPort
from naas_abi.apps.nexus.slides.spec import CANVAS_HEIGHT, CANVAS_WIDTH

# A picture is drawn at twice its box, so that it stays sharp on a projector.
RASTER_SCALE = 2


def print_pdf(browser: SealedBrowserPort, html: str) -> bytes:
    """The deck as a PDF, one 1280×720 page per slide (13.333 × 7.5 in), its
    backgrounds printed: Chromium's own PDF of the HTML render."""

    def task(page: Any) -> bytes:
        load(page, html)
        page.emulate_media(media="print")
        return page.pdf(
            width=f"{CANVAS_WIDTH}px",
            height=f"{CANVAS_HEIGHT}px",
            print_background=True,
            prefer_css_page_size=True,
            margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
        )

    return browser.run(task)


def rasterize(
    browser: SealedBrowserPort, src: str, width: int, height: int, fit: str = "cover"
) -> bytes:
    """A PNG of the picture at ``src`` (a ``data:`` URI) drawn in a ``width`` ×
    ``height`` box at ``RASTER_SCALE``, cropped to fill it (``cover``) or kept whole
    (``contain``, the box shrunk to the picture, transparent around it)."""
    w, h = width * RASTER_SCALE, height * RASTER_SCALE
    position = "left top" if fit == "contain" else "center"
    document = (
        "<!DOCTYPE html><html><head><style>html,body{margin:0;background:transparent}"
        f"img{{display:block;width:{w}px;height:{h}px;object-fit:{fit};object-position:{position}}}"
        f'</style></head><body><img src="{html_lib.escape(src)}" alt=""></body></html>'
    )

    def task(page: Any) -> bytes:
        page.set_viewport_size({"width": max(w, 16), "height": max(h, 16)})
        load(page, document)
        return page.locator("img").screenshot(omit_background=True, type="png")

    return browser.run(task)


WORDS_JS = """() => {
  const visible = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const out = [];
  for (const slide of document.querySelectorAll('section.slide')) {
    const box = slide.getBoundingClientRect();
    const words = [];
    const range = document.createRange();
    const texts = document.createTreeWalker(slide, NodeFilter.SHOW_TEXT);
    for (let n = texts.nextNode(); n; n = texts.nextNode()) {
      const el = n.parentElement;
      if (!el || !visible(el)) continue;
      const size = parseFloat(getComputedStyle(el).fontSize);
      const re = /\\S+/g;
      for (let m = re.exec(n.textContent); m; m = re.exec(n.textContent)) {
        range.setStart(n, m.index);
        range.setEnd(n, m.index + m[0].length);
        const rects = Array.from(range.getClientRects()).filter((r) => r.width > 0.3 && r.height > 0.3);
        if (!rects.length) continue;
        const q = rects[0];
        // A word clipped by its box (overflow hidden) is not drawn where it is laid out.
        if (q.right <= box.left || q.left >= box.right || q.bottom <= box.top || q.top >= box.bottom) continue;
        words.push([m[0], q.left - box.left, q.top - box.top, q.right - box.left, q.bottom - box.top, size]);
      }
    }
    out.push(words);
  }
  return out;
}"""


def slide_shots(
    browser: SealedBrowserPort, html: str
) -> tuple[list[bytes], list[list[Word]]]:
    """Each slide of ``html`` as a 1280×720 PNG, and its words (text, box on the slide,
    font size in px)."""

    def task(page: Any) -> tuple[list[bytes], list[list[Word]]]:
        page.set_viewport_size({"width": CANVAS_WIDTH + 48, "height": CANVAS_HEIGHT})
        load(page, html)
        words = [
            [Word(str(w[0]), *(float(v) for v in w[1:6])) for w in slide]
            for slide in page.evaluate(WORDS_JS)
        ]
        slides = page.locator("section.slide")
        shots = [slides.nth(i).screenshot(type="png") for i in range(slides.count())]
        return shots, words

    return browser.run(task)


__all__ = ["RASTER_SCALE", "print_pdf", "rasterize", "slide_shots"]
