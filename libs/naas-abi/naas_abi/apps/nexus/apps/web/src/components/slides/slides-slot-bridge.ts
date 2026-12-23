/**
 * Slot editing in the preview of a deck on layouts (#2207): the Manual edit bridge of
 * `slides-preview-fit.ts`, restricted to the boxes the render marks.
 *
 * The render (`render.py`, `RenderOptions(editing=True)`) draws each slot as a box
 * `[data-slot][data-kind]`, an empty one marked `data-empty`, a structured slot's items as
 * `[data-item]` and their fields as `[data-field]`, the text of each in a `[data-fill]` node. The
 * script below, injected into the sandboxed preview (no same origin), makes those text nodes
 * editable and nothing else: chrome, tabs, the agenda's entries (derived from the sections) and
 * links stay as drawn. While a box is typed in, a discreet counter shows its characters against its
 * capacity (what a reader sees: Markdown markup is not counted). The value is posted to the page as
 * Markdown of the slides subset (bold, italic, links; paragraphs and bullets in a text slot), never
 * as HTML.
 *
 * Messages, both ways, on the preview channel (`SLIDES_PREVIEW_MESSAGE_SOURCE`):
 *   page → frame  set-slot-edit {enabled, labels, slides}   what is editable, capacities, words
 *                 set-report {violations}                    the inline report, at each box
 *                 focus-slot {target}                        put the caret in a box (after a render)
 *   frame → page  slot-commit {target, value}                a box's new value (idle or blur)
 *                 slot-select {target, editing}              the box the person is in, or the slide
 */

export const SLIDES_SLOT_BRIDGE_SCRIPT_ID = 'nexus-slides-slot-bridge';
export const SLIDES_SLOT_EDIT_STYLE_ID = 'nexus-slides-slot-edit';

/** Idle commit while typing in a box (blur, Enter on one line and Escape commit at once). */
export const SLIDES_SLOT_IDLE_MS = 600;

/** A box of a slide: a slot, an item of a structured slot and its field, a bullet by index. */
export type SlotTarget = {
  slide: string;
  slot: string | null;
  kind: string | null;
  item: string | null;
  field: string | null;
  index: number | null;
};

/** What the frame needs to know of a slot to edit it. */
export type SlotEditInfo = {
  kind: string;
  /** Characters a reader sees that fit (per bullet for a list). */
  capacity?: number;
  /** Typed in place; false for the agenda's entries (derived) and pictures (picked). */
  editable: boolean;
  /** A structured slot's fields: the capacity of each in the slide's current preset. */
  fields?: Record<string, number | undefined>;
};

export type SlotEditState = {
  enabled: boolean;
  /** The placeholder of an empty box, by slot kind (`title`, `text`…), and by field name. */
  labels: Record<string, string>;
  slides: Record<string, { slots: Record<string, SlotEditInfo> }>;
};

/** A violation placed on the slide: at its slot, its item, else on the slide itself. */
export type SlotViolationMark = { slide: string; slot: string | null; item: number | null; message: string };

export type SlotBridgeToParent =
  | { type: 'slot-commit'; target: SlotTarget; value: string | string[] }
  | { type: 'slot-select'; target: SlotTarget | null; editing: boolean };

/** The words of a violation without its "slide s4, slot body:" head, which the box already says. */
export function violationText(message: string): string {
  const match = /^slide [^,:]+(?:, slot [^,:]+)?(?:, item \d+)?: (.+)$/s.exec(message.trim());
  return match ? match[1] : message.trim();
}

/** The editing CSS: hover and focus rings, empty boxes, the counter, the report's marks. */
export const SLIDES_SLOT_EDIT_CSS = `
  /* The frame is as tall as the deck and the page scrolls it: the caret never scrolls it. */
  html, body { overflow: hidden !important; }
  html.nexus-slot-edit [data-nexus-slot] { cursor: text; }
  html.nexus-slot-edit [data-nexus-pick] { cursor: pointer; }
  /* Rings inside the box: a slot's box clips what is drawn outside it. */
  html.nexus-slot-edit [data-slot]:not(.slot--structured):has([data-nexus-slot]:hover),
  html.nexus-slot-edit [data-field]:has([data-nexus-slot]:hover),
  html.nexus-slot-edit [data-nexus-pick]:hover { box-shadow: inset 0 0 0 1px rgba(37, 99, 235, 0.35); }
  html.nexus-slot-edit [data-nexus-selected] { box-shadow: inset 0 0 0 2px rgba(37, 99, 235, 0.7) !important; }
  html.nexus-slot-edit [data-fill][contenteditable="true"] { outline: none; caret-color: rgb(37, 99, 235); }
  html.nexus-slot-edit [data-empty] { outline: 1px dashed rgba(100, 116, 139, 0.45); outline-offset: 4px; }
  /* Quiet: a slide's empty boxes show while the pointer is on it, or one is being typed in. */
  html.nexus-slot-edit section.slide:not(:hover):not(:focus-within) [data-empty]:not([data-nexus-violation]) {
    outline-color: transparent;
  }
  html.nexus-slot-edit section.slide:not(:hover):not(:focus-within) [data-empty] [data-fill]::before,
  html.nexus-slot-edit section.slide:not(:hover):not(:focus-within) [data-empty]::before,
  html.nexus-slot-edit section.slide:not(:hover):not(:focus-within) [data-empty] .el-picture__empty::after {
    visibility: hidden;
  }
  html.nexus-slot-edit section.slide:not(:hover):not(:focus-within) [data-empty] .el-picture__empty {
    background: transparent;
  }
  html.nexus-slot-edit [data-empty] [data-fill]:empty::before,
  html.nexus-slot-edit [data-empty] [data-fill]:has(> br:only-child)::before {
    content: attr(data-nexus-placeholder); color: rgba(100, 116, 139, 0.75); font-weight: 400;
  }
  html.nexus-slot-edit [data-empty][data-kind="image"] .el-picture__empty::after,
  html.nexus-slot-edit [data-empty][data-kind="items"]::before,
  html.nexus-slot-edit [data-empty][data-kind="tree"]::before {
    content: attr(data-nexus-placeholder); color: rgba(100, 116, 139, 0.85);
    font: 400 18px/1.4 system-ui, sans-serif; margin: auto;
  }
  html.nexus-slot-edit [data-empty][data-kind="image"] .el-picture__empty { display: flex; }
  .nexus-slot-counter {
    position: absolute; z-index: 20; pointer-events: none;
    font: 500 22px/1 system-ui, sans-serif; color: rgba(71, 85, 105, 0.9);
    background: rgba(255, 255, 255, 0.92); padding: 3px 6px; font-variant-numeric: tabular-nums;
  }
  .nexus-slot-counter[data-over] { color: rgb(185, 28, 28); }
  [data-nexus-violation] { outline: 2px solid rgba(220, 38, 38, 0.85) !important; outline-offset: 4px; }
  section.slide[data-nexus-violation] { outline-offset: -2px; }
  /* One small, calm line, placed where it covers nothing (showReport); all of it on hover. */
  .nexus-violation-note {
    position: absolute; z-index: 21; box-sizing: border-box;
    font: 500 20px/1.3 system-ui, sans-serif; color: rgb(153, 27, 27);
    background: rgb(254, 242, 242); border-left: 3px solid rgb(220, 38, 38); padding: 4px 10px;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  /* A value over its capacity is not drawn over its neighbours: its start in its box, the rest
     faded out; all of it, on the slide's background, while it is typed in. */
  html.nexus-slot-edit [data-nexus-over] {
    justify-content: flex-start !important;
    -webkit-mask-image: linear-gradient(to bottom, #000 calc(100% - 24px), transparent);
    mask-image: linear-gradient(to bottom, #000 calc(100% - 24px), transparent);
  }
  html.nexus-slot-edit [data-nexus-over]:focus-within {
    overflow: visible !important; z-index: 30; -webkit-mask-image: none; mask-image: none;
  }
  html.nexus-slot-edit [data-nexus-over]:focus-within [data-fill] {
    background: var(--slide-background, #fff); box-shadow: 0 0 0 8px var(--slide-background, #fff);
  }
`;

/** The script injected into the preview: slot editing, the counter and the inline report. */
export const SLIDES_SLOT_BRIDGE_SCRIPT = `<script id="${SLIDES_SLOT_BRIDGE_SCRIPT_ID}">
(function () {
  var SOURCE = 'nexus-slides-preview';
  var IDLE = ${SLIDES_SLOT_IDLE_MS};
  var TYPED = { title: 1, subtitle: 1, lead: 1, heading: 1, figure: 1, caption: 1, text: 1, bullets: 1 };
  var state = { enabled: false, labels: {}, slides: {} };
  var report = [];
  var idle = null;
  var active = null;
  var counter = null;

  function post(message) {
    message.source = SOURCE;
    parent.postMessage(message, '*');
  }
  function closest(el, selector) {
    while (el && el.nodeType !== 1) el = el.parentNode;
    return el && el.closest ? el.closest(selector) : null;
  }
  function slideOf(el) { return closest(el, 'section.slide[data-slide-id]'); }
  function slotOf(el) { return closest(el, '[data-slot]'); }
  function infoOf(slideId, slot) {
    var slide = state.slides[slideId];
    return (slide && slide.slots && slide.slots[slot]) || null;
  }
  function targetOf(el) {
    var slide = slideOf(el);
    if (!slide) return null;
    var slot = slotOf(el);
    var item = closest(el, '[data-item]');
    var field = closest(el, '[data-field]');
    var target = {
      slide: slide.getAttribute('data-slide-id'),
      slot: slot ? slot.getAttribute('data-slot') : null,
      kind: slot ? slot.getAttribute('data-kind') : null,
      item: item ? item.getAttribute('data-item') : null,
      field: field ? field.getAttribute('data-field') : null,
      index: null
    };
    var li = closest(el, 'li');
    if (target.kind === 'bullets' && li && li.parentNode) {
      target.index = Array.prototype.indexOf.call(li.parentNode.children, li);
    }
    return target;
  }

  // --- the value as Markdown of the slides subset -----------------------------------------
  function escapeText(text) { return text.replace(/([\\\\\`*_\\[\\]])/g, '\\\\$1'); }
  function wrap(mark, inner) {
    var m = /^(\\s*)([\\s\\S]*?)(\\s*)$/.exec(inner);
    return m[2] ? m[1] + mark + m[2] + mark + m[3] : inner;
  }
  function inline(node, plain) {
    var out = '';
    Array.prototype.forEach.call(node.childNodes, function (child) {
      if (child.nodeType === 3) { out += plain ? child.nodeValue : escapeText(child.nodeValue); return; }
      if (child.nodeType !== 1) return;
      var tag = child.tagName.toLowerCase();
      var inner = inline(child, plain);
      if (tag === 'br') out += ' ';
      else if (plain) out += inner;
      else if (tag === 'strong' || tag === 'b') out += wrap('**', inner);
      else if (tag === 'em' || tag === 'i') out += wrap('*', inner);
      else if (tag === 'a' && /^(https?:|mailto:)/.test(child.getAttribute('href') || '')) {
        out += inner.trim() ? '[' + inner.trim() + '](' + child.getAttribute('href') + ')' : '';
      } else out += inner;
    });
    return out;
  }
  function tidy(line) { return line.replace(/\\s+/g, ' ').trim(); }
  // A line the subset would read as a heading, a quote, a numbered list or a table.
  function guard(line, bullets) {
    if (/^(#|>|\\||\\d+[.)]\\s)/.test(line)) return line.replace(/^(\\d+)([.)])/, '$1\\\\$2').replace(/^([#>|])/, '\\\\$1');
    if (!bullets && /^[-*+] /.test(line)) return '\\\\' + line;
    return line;
  }
  function lines(node, plain) {
    var out = [];
    var current = '';
    function flush() { var line = tidy(current); if (line) out.push({ text: line, bullet: false }); current = ''; }
    Array.prototype.forEach.call(node.childNodes, function (child) {
      if (child.nodeType === 3) { current += plain ? child.nodeValue : escapeText(child.nodeValue); return; }
      if (child.nodeType !== 1) return;
      var tag = child.tagName.toLowerCase();
      if (tag === 'ul' || tag === 'ol') {
        flush();
        Array.prototype.forEach.call(child.children, function (li) {
          var text = tidy(inline(li, plain));
          if (text) out.push({ text: text, bullet: true });
        });
      } else if (tag === 'br') flush();
      else if (/^(p|div|h[1-6]|blockquote|li)$/.test(tag)) {
        flush();
        var nested = child.querySelector('p, div, ul, ol, li') ? lines(child, plain) : [{ text: tidy(inline(child, plain)), bullet: tag === 'li' }];
        nested.forEach(function (row) { if (row.text) out.push(row); });
      } else current += inline(child, plain);
    });
    flush();
    return out;
  }
  // A text slot: paragraphs apart, bullets one under the other; a typed "- " starts a bullet.
  function blockMarkdown(node) {
    var rows = lines(node, false).map(function (row) {
      var bullet = row.bullet || /^[-*] \\S/.test(row.text);
      return { text: bullet ? row.text.replace(/^[-*] /, '') : row.text, bullet: bullet };
    });
    return rows.map(function (row, i) {
      var text = row.bullet ? '- ' + guard(row.text, true) : guard(row.text, true);
      if (!i) return text;
      return (row.bullet && rows[i - 1].bullet ? '\\n' : '\\n\\n') + text;
    }).join('');
  }
  function valueOf(fill, target) {
    if (target.kind === 'bullets') {
      var list = closest(fill, 'ul, ol');
      var items = list ? Array.prototype.slice.call(list.querySelectorAll('[data-fill]')) : [fill];
      return items.map(function (li) { return guard(tidy(inline(li, false)), false); }).filter(Boolean);
    }
    if (target.kind === 'text' && !target.field) return blockMarkdown(fill);
    return guard(tidy(inline(fill, false)), false);
  }
  function countOf(fill, target) {
    if (target.kind === 'text' && !target.field) {
      var rows = lines(fill, true).map(function (row) { return row.text.replace(/^[-*] /, ''); });
      return rows.join('\\n').length;
    }
    return tidy(inline(fill, true)).length;
  }
  function capacityOf(target) {
    var info = infoOf(target.slide, target.slot);
    if (!info) return null;
    if (target.field) return (info.fields && info.fields[target.field]) || null;
    return info.capacity || null;
  }

  // --- the counter ----------------------------------------------------------------------------
  function boxOf(fill, target) {
    if (target.field) return closest(fill, '[data-field]');
    if (target.kind === 'bullets') return closest(fill, 'li') || slotOf(fill);
    return slotOf(fill);
  }
  function place(el, box, below) {
    var slide = slideOf(box);
    var at = box.getBoundingClientRect();
    var origin = slide.getBoundingClientRect();
    el.style.left = Math.max(0, at.left - origin.left) + 'px';
    el.style.top = Math.min(origin.height - 24, at.bottom - origin.top + (below || 6)) + 'px';
    return { at: at, origin: origin };
  }
  function showCounter(fill, target) {
    var capacity = capacityOf(target);
    var box = boxOf(fill, target);
    if (!capacity || !box) { hideCounter(); return; }
    var count = countOf(fill, target);
    if (!counter) { counter = document.createElement('div'); counter.className = 'nexus-slot-counter'; }
    var slide = slideOf(box);
    if (counter.parentNode !== slide) slide.appendChild(counter);
    counter.textContent = count + ' / ' + capacity;
    if (count > capacity) counter.setAttribute('data-over', ''); else counter.removeAttribute('data-over');
    markOver(fill, target);
    var spot = place(counter, box, 6);
    counter.style.left = Math.max(0, spot.at.right - spot.origin.left - counter.offsetWidth) + 'px';
  }
  // A box whose value is over its capacity (data-nexus-over), drawn so as to cover nothing.
  function markOver(fill, target) {
    var capacity = capacityOf(target);
    var box = boxOf(fill, target);
    if (!box) return;
    if (capacity && countOf(fill, target) > capacity) box.setAttribute('data-nexus-over', '');
    else box.removeAttribute('data-nexus-over');
  }
  function hideCounter() { if (counter && counter.parentNode) counter.parentNode.removeChild(counter); }

  // --- editing -----------------------------------------------------------------------------
  function commit(fill) {
    var target = targetOf(fill);
    if (!target || !target.slot) return;
    var value = valueOf(fill, target);
    var key = JSON.stringify(value);
    if (fill.getAttribute('data-nexus-last') === key) return;
    fill.setAttribute('data-nexus-last', key);
    if (target.kind === 'bullets') {
      var list = closest(fill, 'ul, ol');
      if (list) Array.prototype.forEach.call(list.querySelectorAll('[data-fill]'), function (li) { li.setAttribute('data-nexus-last', key); });
    }
    post({ type: 'slot-commit', target: target, value: value });
  }
  function scheduleCommit(fill) {
    if (idle) clearTimeout(idle);
    idle = setTimeout(function () { idle = null; commit(fill); }, IDLE);
  }
  function editableFill(fill) {
    var slot = slotOf(fill);
    var slide = slideOf(fill);
    if (!slot || !slide || closest(fill, '[data-chrome]')) return false;
    var info = infoOf(slide.getAttribute('data-slide-id'), slot.getAttribute('data-slot'));
    if (!info || info.editable === false) return false;
    var kind = slot.getAttribute('data-kind');
    if (kind === 'items' || kind === 'tree') return Boolean(closest(fill, '[data-field]'));
    return Boolean(TYPED[kind]);
  }
  function placeholderOf(fill) {
    var field = closest(fill, '[data-field]');
    var slot = slotOf(fill);
    var labels = state.labels || {};
    if (field) return labels['field:' + field.getAttribute('data-field')] || labels.field || '';
    return labels[slot.getAttribute('data-kind')] || '';
  }
  function select(el) {
    Array.prototype.forEach.call(document.querySelectorAll('[data-nexus-selected]'), function (n) { n.removeAttribute('data-nexus-selected'); });
    if (el) el.setAttribute('data-nexus-selected', '');
  }
  function apply() {
    var on = Boolean(state.enabled);
    document.documentElement.classList.toggle('nexus-slot-edit', on);
    Array.prototype.forEach.call(document.querySelectorAll('section.slide [data-fill]'), function (fill) {
      var editable = on && editableFill(fill);
      if (editable) {
        fill.setAttribute('contenteditable', 'true');
        fill.setAttribute('spellcheck', 'true');
        fill.setAttribute('data-nexus-slot', '');
        fill.setAttribute('data-nexus-placeholder', placeholderOf(fill));
        var target = targetOf(fill);
        if (target && !fill.hasAttribute('data-nexus-last')) {
          fill.setAttribute('data-nexus-last', JSON.stringify(valueOf(fill, target)));
        }
        if (target) markOver(fill, target);
      } else {
        fill.removeAttribute('contenteditable');
        fill.removeAttribute('data-nexus-slot');
      }
    });
    Array.prototype.forEach.call(document.querySelectorAll('section.slide [data-slot]'), function (slot) {
      var kind = slot.getAttribute('data-kind');
      var picked = kind === 'image' || ((kind === 'items' || kind === 'tree') && slot.hasAttribute('data-empty'));
      if (on && picked) {
        slot.setAttribute('data-nexus-pick', '');
        var label = (state.labels || {})[kind] || '';
        slot.setAttribute('data-nexus-placeholder', label);
        var tile = slot.querySelector('.el-picture__empty');
        if (tile) tile.setAttribute('data-nexus-placeholder', label);
      } else slot.removeAttribute('data-nexus-pick');
    });
    if (!on) { hideCounter(); select(null); }
  }

  // --- the inline report -------------------------------------------------------------------
  function rectIn(el, origin) {
    var r = el.getBoundingClientRect();
    return { l: r.left - origin.left, t: r.top - origin.top, r: r.right - origin.left, b: r.bottom - origin.top };
  }
  // Under the box when that covers nothing, else above it, else inside its bottom edge.
  function placeNote(note, box, slide) {
    var origin = slide.getBoundingClientRect();
    var at = rectIn(box, origin);
    var others = Array.prototype.filter.call(
      slide.querySelectorAll('[data-slot]:not([data-empty]), [data-item], [data-chrome]'),
      function (el) { return el !== box && !el.contains(box) && !box.contains(el); }
    ).map(function (el) { return rectIn(el, origin); });
    note.style.maxWidth = Math.min(origin.width - at.l - 8, Math.max(320, at.r - at.l)) + 'px';
    note.style.left = Math.max(0, at.l) + 'px';
    var h = note.offsetHeight;
    var w = note.offsetWidth;
    var free = function (top) {
      if (top < 0 || top + h > origin.height) return false;
      var spot = { l: at.l, r: at.l + w, t: top, b: top + h };
      return !others.some(function (o) { return spot.l < o.r && spot.r > o.l && spot.t < o.b && spot.b > o.t; });
    };
    var below = at.b + 6;
    var above = at.t - h - 6;
    if (free(below)) { note.style.top = below + 'px'; return; }
    if (free(above)) { note.style.top = above + 'px'; return; }
    note.style.left = Math.max(0, at.l + 4) + 'px';
    note.style.maxWidth = Math.max(120, at.r - at.l - 8) + 'px';
    note.style.top = Math.max(0, at.b - h - 4) + 'px';
  }

  function showReport() {
    Array.prototype.forEach.call(document.querySelectorAll('.nexus-violation-note'), function (n) { n.parentNode.removeChild(n); });
    Array.prototype.forEach.call(document.querySelectorAll('[data-nexus-violation]'), function (n) { n.removeAttribute('data-nexus-violation'); });
    var byBox = [];
    report.forEach(function (v) {
      var slide = document.querySelector('section.slide[data-slide-id="' + String(v.slide).replace(/"/g, '') + '"]');
      if (!slide) return;
      var box = null;
      if (v.slot) {
        var slot = slide.querySelector('[data-slot="' + String(v.slot).replace(/"/g, '') + '"]');
        if (slot && v.item) {
          box = slot.querySelector('[data-item="' + v.item + '"]');
          if (!box) { var rows = slot.querySelectorAll('li'); box = rows[v.item - 1] || null; }
        }
        box = box || slot;
      }
      box = box || slide;
      var found = byBox.filter(function (entry) { return entry.box === box; })[0];
      if (found) found.messages.push(v.message);
      else byBox.push({ box: box, slide: slide, messages: [v.message] });
    });
    byBox.forEach(function (entry) {
      entry.box.setAttribute('data-nexus-violation', '');
      var note = document.createElement('div');
      note.className = 'nexus-violation-note';
      note.setAttribute('role', 'note');
      note.textContent = entry.messages.join(' · ');
      note.title = entry.messages.join('\\n');
      entry.slide.appendChild(note);
      if (entry.box === entry.slide) {
        note.style.left = '48px';
        note.style.top = '8px';
        note.style.maxWidth = '1184px';
        return;
      }
      placeNote(note, entry.box, entry.slide);
    });
  }

  // --- events ------------------------------------------------------------------------------
  document.addEventListener('focusin', function (event) {
    var fill = event.target;
    if (!state.enabled || !fill || !fill.hasAttribute || !fill.hasAttribute('data-nexus-slot')) return;
    active = fill;
    var target = targetOf(fill);
    select(boxOf(fill, target));
    showCounter(fill, target);
    post({ type: 'slot-select', target: target, editing: true });
  });
  document.addEventListener('focusout', function (event) {
    var fill = event.target;
    if (!fill || !fill.hasAttribute || !fill.hasAttribute('data-nexus-slot')) return;
    if (idle) { clearTimeout(idle); idle = null; }
    commit(fill);
    hideCounter();
    active = null;
    post({ type: 'slot-select', target: targetOf(fill), editing: false });
  });
  document.addEventListener('input', function (event) {
    var fill = event.target;
    if (!state.enabled || !fill || !fill.hasAttribute || !fill.hasAttribute('data-nexus-slot')) return;
    showCounter(fill, targetOf(fill));
    scheduleCommit(fill);
  });
  document.addEventListener('paste', function (event) {
    var fill = event.target && closest(event.target, '[data-nexus-slot]');
    if (!fill) return;
    event.preventDefault();
    var text = (event.clipboardData && event.clipboardData.getData('text/plain')) || '';
    var target = targetOf(fill);
    if (!(target.kind === 'text' && !target.field)) text = text.replace(/\\s*\\n\\s*/g, ' ');
    document.execCommand('insertText', false, text);
  });
  document.addEventListener('keydown', function (event) {
    var fill = event.target && closest(event.target, '[data-nexus-slot]');
    if (!fill) return;
    var target = targetOf(fill);
    if (event.key === 'Escape') { event.preventDefault(); fill.blur(); return; }
    if (event.key !== 'Enter' && event.key !== 'Backspace') return;
    if (target.kind === 'bullets') {
      var li = closest(fill, 'li');
      if (event.key === 'Enter') {
        event.preventDefault();
        var next = li.cloneNode(false);
        next.removeAttribute('data-nexus-last');
        li.parentNode.insertBefore(next, li.nextSibling);
        apply();
        next.focus({ preventScroll: true });
      } else if (!tidy(li.textContent) && li.parentNode.children.length > 1) {
        event.preventDefault();
        var previous = li.previousElementSibling || li.nextElementSibling;
        var list = li.parentNode;
        list.removeChild(li);
        commit(previous);
        previous.focus({ preventScroll: true });
      }
      return;
    }
    if (event.key === 'Enter' && !(target.kind === 'text' && !target.field)) {
      event.preventDefault();
      fill.blur();
    }
  });
  document.addEventListener('click', function (event) {
    if (!state.enabled) return;
    var el = event.target;
    if (el && el.closest && el.closest('[data-nexus-slot]')) return;
    var pick = closest(el, '[data-nexus-pick]');
    var slide = slideOf(el);
    if (!slide) return;
    if (pick) { select(pick); post({ type: 'slot-select', target: targetOf(pick), editing: false }); return; }
    select(null);
    post({ type: 'slot-select', target: { slide: slide.getAttribute('data-slide-id'), slot: null, kind: null, item: null, field: null, index: null }, editing: false });
  });
  window.addEventListener('message', function (event) {
    var data = event.data;
    if (!data || data.source !== SOURCE) return;
    if (data.type === 'set-slot-edit') {
      state = { enabled: Boolean(data.enabled), labels: data.labels || {}, slides: data.slides || {} };
      apply();
      showReport();
    } else if (data.type === 'set-report') {
      report = Array.isArray(data.violations) ? data.violations : [];
      showReport();
    } else if (data.type === 'focus-slot' && data.target) {
      var t = data.target;
      var slide = document.querySelector('section.slide[data-slide-id="' + String(t.slide).replace(/"/g, '') + '"]');
      if (!slide) return;
      var selector = '[data-slot="' + String(t.slot).replace(/"/g, '') + '"]';
      if (t.item) selector += ' [data-item="' + String(t.item).replace(/"/g, '') + '"]';
      if (t.field) selector += ' [data-field="' + String(t.field).replace(/"/g, '') + '"]';
      var fills = slide.querySelectorAll(selector + ' [data-nexus-slot]');
      var fill = fills[t.index != null && fills[t.index] ? t.index : 0];
      if (!fill) return;
      fill.focus({ preventScroll: true });
      var range = document.createRange();
      range.selectNodeContents(fill);
      range.collapse(false);
      var selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
    }
  });
})();
</script>`;

/** Whether a message from the preview is the slot bridge's. */
export function isSlotBridgeMessage(data: unknown): data is SlotBridgeToParent & { source: string } {
  if (!data || typeof data !== 'object') return false;
  const message = data as { type?: unknown; target?: unknown };
  if (message.type === 'slot-commit') return typeof message.target === 'object' && message.target !== null;
  return message.type === 'slot-select';
}
