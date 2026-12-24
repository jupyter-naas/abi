"""The PPTX's text styles are the stylesheets': for each slot of the stress gallery,
the size, weight and colour role the master writes are those Chromium computes."""

from __future__ import annotations

from typing import Any

import pytest
from naas_abi.apps.nexus.slides.export.styles import (
    role_of_colour,
    size_pt,
    slot_elements,
    slot_style,
)
from naas_abi.apps.nexus.slides.gallery import (
    gallery_assets,
    gallery_theme,
    stress_deck,
)
from naas_abi.apps.nexus.slides.render import render_deck_html
from naas_abi.apps.nexus.slides.spec import load_catalog
from naas_abi.apps.nexus.slides.themes import BUILTIN_THEMES

STYLES_JS = """() => {
  const rgb = (v) => '#' + v.match(/\\d+(\\.\\d+)?/g).slice(0, 3).map((n) => Math.round(+n).toString(16).padStart(2, '0')).join('');
  const out = [];
  for (const slide of document.querySelectorAll('section.slide')) {
    for (const box of slide.querySelectorAll('[data-slot]')) {
      if (box.querySelector('[data-item]')) continue;
      const fill = box.querySelector('[data-fill]');
      if (!fill) continue;
      const text = fill.querySelector('p, li') || fill;
      const cs = getComputedStyle(text);
      out.push([slide.dataset.layout, box.dataset.slot, parseFloat(cs.fontSize), parseInt(cs.fontWeight, 10), rgb(cs.color)]);
    }
  }
  return out;
}"""

ROLES = ("ink", "ink_muted", "accent_text", "background")


def test_every_layout_names_its_slots_elements() -> None:
    for spec in load_catalog().values():
        elements = slot_elements(spec)
        for name, slot in spec.slots.items():
            if slot.pptx is not None:
                assert name in elements, (spec.id, name)


@pytest.mark.parametrize("theme_id", BUILTIN_THEMES)
def test_the_master_styles_are_the_stylesheets(pool: Any, theme_id: str) -> None:
    theme = gallery_theme(theme_id)
    catalog = load_catalog()
    html = render_deck_html(stress_deck(theme_id), theme, assets=gallery_assets)
    for layout, slot, size, weight, colour in pool.evaluate(html, STYLES_JS):
        spec = catalog[layout]
        element = slot_elements(spec).get(slot)
        if element is None or element.element == "entries":
            continue
        style = slot_style(element)
        if style is None:
            continue
        assert size == pytest.approx(size_pt(theme, style.size) * 4 / 3, abs=0.05), (
            layout,
            slot,
        )
        assert (weight >= 600) == style.bold, (layout, slot)
        if style.colour != "on_scrim":
            assert role_of_colour(theme, colour, ROLES) == style.colour, (layout, slot)
