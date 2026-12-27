"""The stress gallery (#2204) as a PPTX: every layout and preset at 100 % of its
capacity, each slide in the context ``gallery.stress_html`` renders it in (a content
slide under the full tab bar, the third tab active; any other slide alone), so that
the parity gate compares the same slides.

    python -m naas_abi.apps.nexus.slides.export.stress --out <dir>   # PPTX, PDFs, report
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.slides import gallery
from naas_abi.apps.nexus.slides.export.writer import (
    PptxWriter,
    Rasterizer,
    SlideContext,
)
from naas_abi.apps.nexus.slides.render import RenderOptions, agenda_entries, tab_entries
from naas_abi.apps.nexus.slides.spec import LayoutCatalog, LayoutRole, load_catalog


def stress_pptx(
    theme_id: str,
    shape: str = "mixed",
    *,
    catalog: LayoutCatalog | None = None,
    facts: Any = None,
    rasterize: Rasterizer | None = None,
) -> bytes:
    """The PPTX of ``gallery.stress_html(theme_id, shape)``."""
    catalog = catalog if catalog is not None else load_catalog()
    theme = gallery.gallery_theme(theme_id)
    writer = PptxWriter(
        theme,
        catalog=catalog,
        assets=gallery.gallery_assets,
        options=RenderOptions(confidentiality=gallery.CONFIDENTIALITY),
        facts=facts,
        rasterize=rasterize,
    )
    deck = gallery.stress_deck(theme_id, catalog, shape)
    sections = gallery._stress_sections(catalog, theme_id)
    tabs = tab_entries(sections, catalog)
    for number, slide in enumerate(deck["slides"], start=1):
        spec = catalog[slide["layout"]]
        if spec.tabs:
            context = SlideContext(
                number=number, tabs=tabs, active=gallery.ACTIVE_TAB - 1
            )
        else:
            alone = [slide]
            context = SlideContext(
                number=number,
                section_number="01" if spec.role is LayoutRole.SECTION else None,
                agenda=agenda_entries(alone, catalog),
            )
        writer.add(slide, context)
    return writer.finish(title="Stress gallery")


def stress_case(
    theme_id: str, shape: str = "mixed", *, browser: Any
) -> tuple[str, bytes]:
    """The stress gallery's HTML and its PPTX, the fields read from the render."""
    from naas_abi.apps.nexus.slides.export.chromium import rasterize
    from naas_abi.apps.nexus.slides.export.facts import render_facts

    html = gallery.stress_html(theme_id, shape)
    facts = render_facts(browser, html)
    pptx = stress_pptx(
        theme_id,
        shape,
        facts=facts,
        rasterize=lambda src, w, h, fit: rasterize(browser, src, w, h, fit),
    )
    return html, pptx


def main(argv: Sequence[str] | None = None) -> int:
    from naas_abi.apps.nexus.slides.adapters.secondary.chromium_pool import ChromiumPool
    from naas_abi.apps.nexus.slides.export.office import LibreOfficeRenderer, pdf_pages
    from naas_abi.apps.nexus.slides.export.parity import check_parity

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--theme", action="append", choices=gallery.BUILTIN_THEMES)
    parser.add_argument("--shape", default="mixed")
    parser.add_argument(
        "--pages", action="store_true", help="also write each LibreOffice page as a PNG"
    )
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    pool = ChromiumPool(1)
    office = LibreOfficeRenderer()
    failed = False
    try:
        for theme_id in args.theme or gallery.BUILTIN_THEMES:
            html, pptx = stress_case(theme_id, args.shape, browser=pool)
            (args.out / f"stress-{theme_id}.html").write_text(html, encoding="utf-8")
            (args.out / f"stress-{theme_id}.pptx").write_bytes(pptx)
            report = check_parity(
                html,
                pptx,
                browser=pool,
                office=office,
                theme=gallery.gallery_theme(theme_id),
            )
            (args.out / f"stress-{theme_id}.parity.json").write_text(
                json.dumps(report.to_dict(), indent=2), encoding="utf-8"
            )
            print(
                theme_id,
                json.dumps(report.summary()),
                "passed" if report.passed else "FAILED",
            )
            if not report.passed:
                failed = True
                print(report.text())
            if args.pages:
                pdf = office.to_pdf(pptx)
                (args.out / f"stress-{theme_id}.libreoffice.pdf").write_bytes(pdf)
                for i, png in enumerate(pdf_pages(pdf), start=1):
                    (args.out / f"stress-{theme_id}-{i:02d}.png").write_bytes(png)
    finally:
        pool.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
