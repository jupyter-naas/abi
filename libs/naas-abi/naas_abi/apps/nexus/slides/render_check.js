// One pass over a rendered deck (render.py): what each slide shows, as plain facts.
// Run by render_check.py through page.evaluate(source, cfg). Python turns the facts
// into the measurement graph the render shapes check; no threshold is read here.
//
// cfg: {body: {x, y, w, h}, exempt: [[layout, slot]...]} (the body area of a slide,
// and the slots allowed outside it and under the others: a full-bleed picture).
(cfg) => {
  const exempt = new Set((cfg.exempt || []).map(([layout, slot]) => `${layout}/${slot}`));
  const round = (v) => Math.round(v * 10) / 10;
  const shown = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const rel = (r, o) => ({ x: r.left - o.left, y: r.top - o.top, w: r.width, h: r.height });
  // How far what a box holds reaches past its edges: down or up (vertical), and to
  // either side (horizontal), its scroll size against its client size included. An
  // inner fit box counts by its own box: what overflows it is its own report.
  const reach = (box) => {
    const r = box.getBoundingClientRect();
    let top = r.top, bottom = r.bottom, left = r.left, right = r.right;
    for (const el of box.querySelectorAll("*")) {
      const owner = el.parentElement.closest("[data-fit]");
      if (owner !== box) continue;
      const c = el.getBoundingClientRect();
      if (!c.width && !c.height) continue;
      top = Math.min(top, c.top); bottom = Math.max(bottom, c.bottom);
      left = Math.min(left, c.left); right = Math.max(right, c.right);
    }
    return {
      vertical: Math.max(r.top - top, bottom - r.bottom, box.scrollHeight - box.clientHeight, 0),
      horizontal: Math.max(r.left - left, right - r.right, box.scrollWidth - box.clientWidth, 0),
    };
  };
  // The smallest font size (px) of the text a fit box holds itself (not its inner fit boxes').
  const smallestFont = (box) => {
    let smallest = null;
    const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const el = n.parentElement;
      if (!n.textContent.trim() || !el || el.closest("[data-fit]") !== box || !shown(el)) continue;
      const size = parseFloat(getComputedStyle(el).fontSize);
      if (smallest === null || size < smallest) smallest = size;
    }
    return smallest;
  };
  const slides = [...document.querySelectorAll("main.deck > section.slide")];
  return slides.filter((s) => !s.hasAttribute("data-unknown-layout")).map((s) => {
    const sb = s.getBoundingClientRect();
    const layout = s.dataset.layout;
    const where = (el) => {
      const tab = el.closest("[data-tab]");
      if (tab) return { tab: Number(tab.dataset.tab) };
      const slot = el.closest("[data-slot]");
      const out = { slot: slot ? slot.dataset.slot : null };
      const item = el.closest("[data-item]");
      if (slot && item) {
        out.item = [...slot.querySelectorAll("[data-item]")].indexOf(item) + 1;
      } else if (slot && el !== slot) {
        out.item = [...slot.querySelectorAll("[data-fit]")].indexOf(el) + 1;
      }
      const field = el.closest("[data-field]");
      if (field) out.field = field.dataset.field;
      return out;
    };

    const boxes = [];
    for (const box of s.querySelectorAll("[data-fit]")) {
      if (!shown(box)) continue;
      const { vertical, horizontal } = reach(box);
      const font = box.closest("[data-chrome]") ? null : smallestFont(box);
      boxes.push({ ...where(box), vertical: round(vertical), horizontal: round(horizontal),
                   font: font === null ? null : Math.round(font * 100) / 100 });
    }

    // Each slot's area on the slide (a structured slot: each of its items), and the
    // chrome's pieces: what must neither leave the body area nor meet another.
    const regions = [];
    for (const slot of s.querySelectorAll(":scope > [data-slot]")) {
      if (!shown(slot) || exempt.has(`${layout}/${slot.dataset.slot}`)) continue;
      const items = [...slot.querySelectorAll("[data-item]")];
      if (items.length) {
        items.forEach((item, index) => {
          if (shown(item)) regions.push({ slot: slot.dataset.slot, item: index + 1, rect: rel(item.getBoundingClientRect(), sb) });
        });
      } else {
        regions.push({ slot: slot.dataset.slot, rect: rel(slot.getBoundingClientRect(), sb) });
      }
    }
    const outside = regions.filter((r) => r.slot !== undefined).map((r) => {
      const b = cfg.body, q = r.rect;
      const px = Math.max(b.x - q.x, b.y - q.y, q.x + q.w - (b.x + b.w), q.y + q.h - (b.y + b.h), 0);
      return { slot: r.slot, item: r.item, px: round(px) };
    });
    for (const piece of s.querySelectorAll(":scope > [data-chrome]")) {
      const name = piece.dataset.chrome;
      if (name === "scrim" || !shown(piece)) continue;
      regions.push({ chrome: name, rect: rel(piece.getBoundingClientRect(), sb) });
    }
    const overlaps = [];
    for (let i = 0; i < regions.length; i++) {
      for (let j = i + 1; j < regions.length; j++) {
        const a = regions[i].rect, b = regions[j].rect;
        const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
        const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
        if (w > 0 && h > 0) {
          const { rect: _a, ...first } = regions[i];
          const { rect: _b, ...second } = regions[j];
          overlaps.push({ a: first, b: second, px: round(Math.min(w, h)) });
        }
      }
    }

    // The pictures of the slots: their pixels against the CSS px they are shown at.
    const pictures = [];
    for (const img of s.querySelectorAll("[data-slot] .el-picture img")) {
      if (!shown(img)) continue;
      const r = img.getBoundingClientRect();
      const src = img.getAttribute("src") || "";
      pictures.push({ ...where(img.closest("[data-slot]")), natural: [img.naturalWidth, img.naturalHeight],
                      shown: [round(r.width), round(r.height)], fit: getComputedStyle(img).objectFit,
                      vector: src.startsWith("data:image/svg") });
    }

    const footer = s.querySelector(":scope > [data-chrome='footer']");
    let footerShown = false;
    if (footer && shown(footer)) {
      const f = footer.getBoundingClientRect();
      footerShown = f.left >= sb.left - 1 && f.top >= sb.top - 1 && f.right <= sb.right + 1 && f.bottom <= sb.bottom + 1;
    }
    return { id: s.dataset.slideId, layout, boxes, outside, overlaps, pictures, footer: footerShown };
  });
}
