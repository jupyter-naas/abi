"""The three exports of a deck, from deck.json and its theme, in the sealed Chromium."""

from __future__ import annotations

import io
from typing import Any

from naas_abi.apps.nexus.slides import gallery
from naas_abi.apps.nexus.slides.export.office import pdf_page_count
from naas_abi.apps.nexus.slides.export.service import DeckExporter, ExportFormat
from naas_abi.apps.nexus.slides.render import RenderOptions
from pptx import Presentation

DECK = {
    "version": 1,
    "theme": "default",
    "slides": [
        {
            "id": "s1",
            "layout": "cover",
            "slots": {
                "title": "Review",
                "picture": {"src": gallery.PICTURE_PATH, "alt": "Hills"},
            },
        },
        {
            "id": "s2",
            "layout": "one-column",
            "slots": {"title": "One", "body": "- a\n- b"},
        },
    ],
}


def test_html_pdf_and_pptx(pool: Any, office: Any) -> None:
    exporter = DeckExporter(pool, office)
    theme = gallery.gallery_theme("default")
    options = RenderOptions(confidentiality="Internal")
    html = exporter.export(
        DECK,
        theme,
        "html",
        slug="review",
        assets=gallery.gallery_assets,
        options=options,
    )
    assert html.filename == "review.html" and html.media_type.startswith("text/html")
    assert b"<script" not in html.content and html.content.count(b'class="slide ') == 2

    pdf = exporter.export(
        DECK, theme, ExportFormat.PDF, assets=gallery.gallery_assets, options=options
    )
    assert pdf.content.startswith(b"%PDF") and pdf_page_count(pdf.content) == 2
    import pymupdf

    with pymupdf.open(stream=pdf.content, filetype="pdf") as document:
        assert (round(document[0].rect.width), round(document[0].rect.height)) == (
            960,
            540,
        )

    pptx = exporter.export(
        DECK,
        theme,
        "pptx",
        slug="review",
        assets=gallery.gallery_assets,
        options=options,
    )
    assert pptx.filename == "review.pptx"
    prs = Presentation(io.BytesIO(pptx.content))
    cover = prs.slides[0]
    # The SVG picture is drawn to PNG by Chromium, the logo too.
    assert cover.placeholders[14].image.content_type == "image/png"
    assert any(s.name == "Logo" for s in cover.shapes)
    assert pptx.parity is not None and pptx.parity.passed, pptx.parity.text()


def test_without_an_office_renderer_the_pptx_has_no_report(pool: Any) -> None:
    export = DeckExporter(pool).export(DECK, "default", "pptx")
    assert export.parity is None and export.parity_error
