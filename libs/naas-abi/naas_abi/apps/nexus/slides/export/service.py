"""A deck's exports: HTML, native PPTX and PDF, all three from ``deck.json`` and its
theme, on the server.

    exporter = DeckExporter(browser=default_pool(), office=LibreOfficeRenderer())
    export = exporter.export(deck, theme, "pptx", slug="board-review", assets=resolve)
    export.content, export.filename, export.media_type, export.parity

- **html**: ``render.render_deck_html``, one sealed document (no script, nothing to
  fetch, pictures inlined by ``assets``).
- **pdf**: Chromium prints that HTML, one 1280×720 page per slide
  (``chromium.print_pdf``).
- **pptx**: the native PPTX on the theme's master (``writer.py``), its line breaks and
  structured fields read from the same render (``facts.py``), its SVG pictures drawn
  to PNG by Chromium; then the parity gate (``parity.py``) when an office renderer is
  given: its report rides with the export, it does not block it.

Blocking (Chromium, LibreOffice): call it off the event loop.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.slides.export.office import (
    OfficeRendererPort,
    OfficeUnavailable,
)
from naas_abi.apps.nexus.slides.export.parity import (
    ParityReport,
    Settings,
    check_parity,
)
from naas_abi.apps.nexus.slides.port import SealedBrowserPort
from naas_abi.apps.nexus.slides.render import (
    AssetResolver,
    RenderOptions,
    layout_catalog,
    render_deck_html,
    sealed_assets,
)
from naas_abi.apps.nexus.slides.spec import LAYOUTS_DIR
from naas_abi.apps.nexus.slides.themes import ThemeInput, as_theme


class ExportFormat(str, Enum):
    HTML = "html"
    PPTX = "pptx"
    PDF = "pdf"


MEDIA_TYPES = {
    ExportFormat.HTML: "text/html; charset=utf-8",
    ExportFormat.PPTX: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ExportFormat.PDF: "application/pdf",
}


@dataclass(frozen=True)
class DeckExport:
    format: ExportFormat
    content: bytes
    filename: str
    slides: int
    # The PPTX's parity report; None for HTML and PDF, or when no office renderer ran.
    parity: ParityReport | None = None
    parity_error: str | None = None

    @property
    def media_type(self) -> str:
        return MEDIA_TYPES[self.format]

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


class DeckExporter:
    def __init__(
        self,
        browser: SealedBrowserPort,
        office: OfficeRendererPort | None = None,
        *,
        settings: Settings | None = None,
    ) -> None:
        self.browser = browser
        self.office = office
        self.settings = settings

    def export(
        self,
        deck: Mapping[str, Any],
        theme: ThemeInput,
        format: ExportFormat | str,
        *,
        slug: str = "deck",
        assets: AssetResolver = sealed_assets,
        options: RenderOptions | None = None,
        layout_dirs: Sequence[Path] = (LAYOUTS_DIR,),
        parity: bool = True,
    ) -> DeckExport:
        fmt = ExportFormat(format)
        theme = as_theme(theme)
        dirs = tuple(layout_dirs)
        html = render_deck_html(
            deck, theme, layout_dirs=dirs, assets=assets, options=options
        )
        slides = len([s for s in deck.get("slides") or [] if isinstance(s, Mapping)])
        filename = f"{slug}.{fmt.value}"
        if fmt is ExportFormat.HTML:
            return DeckExport(fmt, html.encode("utf-8"), filename, slides)
        if fmt is ExportFormat.PDF:
            from naas_abi.apps.nexus.slides.export.chromium import print_pdf

            return DeckExport(fmt, print_pdf(self.browser, html), filename, slides)
        content = self.pptx(
            deck, theme, html, assets=assets, options=options, layout_dirs=dirs
        )
        report: ParityReport | None = None
        error: str | None = None
        if parity and self.office is not None:
            try:
                report = check_parity(
                    html,
                    content,
                    browser=self.browser,
                    office=self.office,
                    theme=theme,
                    settings=self.settings,
                )
            except OfficeUnavailable as exc:
                error = str(exc)
        elif parity:
            error = "no office renderer to check the PPTX with"
        return DeckExport(fmt, content, filename, slides, report, error)

    def pptx(
        self,
        deck: Mapping[str, Any],
        theme: ThemeInput,
        html: str,
        *,
        assets: AssetResolver = sealed_assets,
        options: RenderOptions | None = None,
        layout_dirs: Sequence[Path] = (LAYOUTS_DIR,),
    ) -> bytes:
        """The native PPTX of ``deck``; ``html`` is its render, the facts come from it."""
        from naas_abi.apps.nexus.slides.export.chromium import rasterize
        from naas_abi.apps.nexus.slides.export.facts import render_facts
        from naas_abi.apps.nexus.slides.export.writer import deck_to_pptx

        facts = render_facts(self.browser, html)
        return deck_to_pptx(
            deck,
            theme,
            catalog=layout_catalog(tuple(layout_dirs)),
            layout_dirs=tuple(layout_dirs),
            assets=assets,
            options=options,
            facts=facts,
            rasterize=lambda src, w, h, fit: rasterize(self.browser, src, w, h, fit),
        )


__all__ = ["MEDIA_TYPES", "DeckExport", "DeckExporter", "ExportFormat"]
