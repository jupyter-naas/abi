"""What the PPTX reads from the HTML render, measured in the sealed Chromium.

- **Lines.** Where Chrome breaks each paragraph's lines: the number of words on each
  line of every paragraph, bullet and one-line text of a slot or a field. The PPTX
  writes a soft break where Chrome broke the line, so PowerPoint and LibreOffice,
  whose glyph advances add up a little differently, break the same lines. The cost:
  an edited paragraph keeps those breaks (the ADR).
- **Fields.** A workflow step, a graph box, a person or an experience is placed by
  its preset (the spec), but the fields inside it are laid out by the element's
  stylesheet (``elements/structured.css``: padding, gaps, a grid for experiences).
  Rather than lay them out twice, the PPTX reads each field's box, font size, weight,
  alignment and colour, its item's fill, and a workflow step's number.

``render_facts(browser, html)`` measures every slide of the deck at once.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from naas_abi.apps.nexus.slides.port import SealedBrowserPort
from naas_abi.apps.nexus.slides.spec import Box

FACTS_JS = """() => {
  const rgb = (value) => {
    const m = value.match(/rgba?\\(([^)]+)\\)/);
    if (!m) return null;
    const [r, g, b, a] = m[1].split(',').map((v) => parseFloat(v));
    if (a !== undefined && a === 0) return null;
    return '#' + [r, g, b].map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');
  };
  // The words of a paragraph on each line: the words split on whitespace across the
  // element's whole text, as the PPTX splits its runs' text.
  const lines = (el) => {
    const nodes = [];
    let text = '';
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      nodes.push([n, text.length]);
      text += n.textContent;
    }
    const at = (offset) => {
      let k = nodes.length - 1;
      while (k > 0 && nodes[k][1] > offset) k--;
      return [nodes[k][0], offset - nodes[k][1]];
    };
    const size = parseFloat(getComputedStyle(el).fontSize) || 16;
    const range = document.createRange();
    const counts = [];
    let last = null;
    const re = /\\S+/g;
    for (let m = re.exec(text); m; m = re.exec(text)) {
      const [n, offset] = at(m.index);
      range.setStart(n, offset);
      range.setEnd(n, Math.min(n.textContent.length, offset + 1));
      const rect = Array.from(range.getClientRects()).find((q) => q.width > 0 || q.height > 0);
      const top = rect ? rect.top : last;
      if (last === null || (top !== null && top > last + size * 0.5)) {
        counts.push(1);
        last = top;
      } else {
        counts[counts.length - 1] += 1;
      }
    }
    return counts;
  };
  const paragraphs = (root) => Array.from(root.querySelectorAll('p, li, h1, h2, h3'))
    .filter((el) => !el.querySelector('p, li') && !el.closest('[data-item]'))
    .map(lines);
  const style = (el, slide) => {
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return {
      box: [r.left - slide.left, r.top - slide.top, r.width, r.height],
      size: parseFloat(cs.fontSize),
      weight: parseInt(cs.fontWeight, 10) || 400,
      align: cs.textAlign,
      colour: rgb(cs.color),
    };
  };
  const out = {};
  for (const section of document.querySelectorAll('section.slide')) {
    const slide = section.getBoundingClientRect();
    const slots = {};
    for (const box of section.querySelectorAll('[data-slot]')) {
      if (box.querySelector('[data-item]')) continue;
      slots[box.dataset.slot] = paragraphs(box);
    }
    const items = [];
    for (const item of section.querySelectorAll('[data-slot] [data-item]')) {
      const number = item.querySelector('.el-flow__number');
      const fields = [];
      for (const f of item.querySelectorAll('[data-field]')) {
        const text = f.querySelector('[data-fill]') || f;
        fields.push({...style(text, section.getBoundingClientRect()), name: f.dataset.field,
                     box: style(f, slide).box, lines: lines(text)});
      }
      items.push({
        slot: item.closest('[data-slot]').dataset.slot,
        key: item.dataset.item,
        fill: rgb(getComputedStyle(item).backgroundColor),
        number: number ? style(number, slide) : null,
        fields,
      });
    }
    out[section.dataset.slideId] = {slots, items};
  }
  return out;
}"""


@dataclass(frozen=True)
class TextFact:
    box: Box
    size_px: float
    bold: bool
    align: str
    colour: str | None
    lines: tuple[int, ...] = ()


@dataclass(frozen=True)
class ItemFact:
    slot: str
    key: str
    fill: str | None
    number: TextFact | None
    fields: dict[str, TextFact] = field(default_factory=dict)


@dataclass(frozen=True)
class SlideFacts:
    # Per slot: the words on each line of each of its paragraphs, in order.
    lines: dict[str, list[list[int]]] = field(default_factory=dict)
    items: dict[tuple[str, str], ItemFact] = field(default_factory=dict)


def _box(values: list[float]) -> Box:
    x, y, w, h = values
    return Box(
        x=max(0, round(x)), y=max(0, round(y)), w=max(1, round(w)), h=max(1, round(h))
    )


def _text(data: dict[str, Any]) -> TextFact:
    return TextFact(
        box=_box(data["box"]),
        size_px=float(data["size"]),
        bold=int(data["weight"]) >= 600,
        align=str(data["align"]),
        colour=data.get("colour"),
        lines=tuple(int(n) for n in data.get("lines") or ()),
    )


@dataclass
class RenderFacts:
    """Per slide id: the lines of its slots and its structured items."""

    slides: dict[str, SlideFacts] = field(default_factory=dict)

    def lines(self, slide_id: str, slot: str) -> list[list[int]] | None:
        found = self.slides.get(slide_id)
        return found.lines.get(slot) if found else None

    def item(self, slide_id: str, slot: str, key: str) -> ItemFact | None:
        found = self.slides.get(slide_id)
        return found.items.get((slot, key)) if found else None

    @classmethod
    def from_js(cls, data: dict[str, dict[str, Any]]) -> RenderFacts:
        slides = {}
        for slide_id, found in data.items():
            items = {}
            for item in found.get("items") or []:
                number = item.get("number")
                items[(item["slot"], item["key"])] = ItemFact(
                    slot=item["slot"],
                    key=item["key"],
                    fill=item.get("fill"),
                    number=_text(number) if number else None,
                    fields={f["name"]: _text(f) for f in item.get("fields") or []},
                )
            lines = {
                name: [[int(n) for n in paragraph] for paragraph in paragraphs]
                for name, paragraphs in (found.get("slots") or {}).items()
            }
            slides[str(slide_id)] = SlideFacts(lines=lines, items=items)
        return cls(slides)


def measure_page(page: Any) -> RenderFacts:
    """The facts of the deck loaded in ``page``."""
    return RenderFacts.from_js(page.evaluate(FACTS_JS))


def render_facts(browser: SealedBrowserPort, html: str) -> RenderFacts:
    """The facts of ``html`` (a whole deck), measured in the sealed browser."""
    return RenderFacts.from_js(browser.evaluate(html, FACTS_JS))


__all__ = [
    "FACTS_JS",
    "ItemFact",
    "RenderFacts",
    "SlideFacts",
    "TextFact",
    "measure_page",
    "render_facts",
]
