/**
 * The editor of a deck on layouts (#2207), as pure functions of `deck.json` and the layout
 * catalogue: what the preview may edit and how much fits, what a typed value changes, the values a
 * new slide starts with, a layout change applied, and the report placed slide by slide.
 */
import {
  chosenArrangement,
  isTypedKind,
  plainText,
  presetFor,
  setItemField,
  setSlot,
  type DeckDocument,
  type DeckItem,
  type DeckReport,
  type DeckSlide,
  type LayoutChange,
  type LayoutEntry,
  type SlotKind,
} from '@/lib/slides-deck';
import {
  violationText,
  type SlotEditInfo,
  type SlotEditState,
  type SlotTarget,
  type SlotViolationMark,
} from './slides-slot-bridge';

export type LayoutIndex = Record<string, LayoutEntry>;

export function indexLayouts(layouts: LayoutEntry[]): LayoutIndex {
  return Object.fromEntries(layouts.map((layout) => [layout.id, layout]));
}

/** What the preview may edit on each slide, the capacities it counts against. */
export function slotEditState(
  document: DeckDocument,
  layouts: LayoutIndex,
  labels: Record<string, string>,
  enabled = true,
): SlotEditState {
  const slides: SlotEditState['slides'] = {};
  for (const slide of document.slides) {
    const layout = layouts[slide.layout];
    if (!layout) continue;
    const slots: Record<string, SlotEditInfo> = {};
    for (const [name, view] of Object.entries(layout.slots)) {
      if (view.shown && view.shown !== 'slide') continue;
      // The agenda's entries are the sections' titles: they change with the sections.
      const derived = layout.role === 'agenda' && view.kind === 'bullets';
      const structured = view.kind === 'items' || view.kind === 'tree';
      const info: SlotEditInfo = {
        kind: view.kind,
        capacity: view.capacity,
        editable: !derived && (isTypedKind(view.kind) || structured),
      };
      if (structured && view.fields) {
        const preset = presetFor(view, slide.slots[name], chosenArrangement(slide, layout, name));
        info.fields = Object.fromEntries(
          Object.entries(view.fields).map(([field, spec]) => [field, preset?.capacities?.[field] ?? spec.capacity]),
        );
      }
      slots[name] = info;
    }
    slides[slide.id] = { slots };
  }
  return { enabled, labels, slides };
}

/** The document once a value typed in the preview is in its slot, item or field. */
export function commitTyped(
  document: DeckDocument,
  target: SlotTarget,
  value: string | string[],
): DeckDocument {
  if (!target.slot) return document;
  const kind = (target.kind || '') as SlotKind;
  if ((kind === 'items' || kind === 'tree') && target.item && target.field) {
    return setItemField(document, target.slide, target.slot, kind, target.item, target.field, String(value));
  }
  return setSlot(document, target.slide, target.slot, value);
}

/** The words a new slide's required values start with, in the person's language. */
export type StarterWords = {
  title: (number: number) => string;
  text: string;
  heading: string;
  figure: string;
  caption: string;
  item: (number: number) => string;
};

function titles(document: DeckDocument, layouts: LayoutIndex): Set<string> {
  const out = new Set<string>();
  for (const slide of document.slides) {
    const layout = layouts[slide.layout];
    for (const [name, view] of Object.entries(layout?.slots || {})) {
      const value = slide.slots[name];
      if (view.kind === 'title' && typeof value === 'string') out.add(plainText(value).toLowerCase());
    }
  }
  return out;
}

/** A title no slide of the deck has: "Untitled slide 5", 6… (slide titles are unique). */
export function freshTitle(document: DeckDocument, layouts: LayoutIndex, words: StarterWords): string {
  const taken = titles(document, layouts);
  for (let number = document.slides.length + 1; ; number += 1) {
    const title = words.title(number);
    if (!taken.has(title.toLowerCase())) return title;
  }
}

function inlineWord(kind: SlotKind, words: StarterWords): string {
  if (kind === 'heading') return words.heading;
  if (kind === 'figure') return words.figure;
  if (kind === 'caption') return words.caption;
  return words.text;
}

function starterItem(layout: LayoutEntry, slot: string, number: number, words: StarterWords): DeckItem {
  const fields = layout.slots[slot]?.fields || {};
  const item: DeckItem = {};
  Object.entries(fields).forEach(([field, spec], index) => {
    if (spec.required) item[field] = index === 0 ? words.item(number) : words.text;
  });
  return item;
}

/** A new item of a structured slot: its required fields with a word to type over. */
export function newItem(layout: LayoutEntry, slot: string, number: number, words: StarterWords): DeckItem {
  return starterItem(layout, slot, number, words);
}

/**
 * The slot values a slide on `layout` needs to be saved, on top of `slots`: each required slot
 * still empty gets a word to type over (a title the deck has not used, the least items its layout
 * places). A required picture stays empty: the person picks it.
 */
export function fillRequired(
  layout: LayoutEntry,
  slots: Record<string, unknown>,
  document: DeckDocument,
  layouts: LayoutIndex,
  words: StarterWords,
): Record<string, unknown> {
  const out = { ...slots };
  for (const [name, view] of Object.entries(layout.slots)) {
    if (!view.required || out[name] != null) continue;
    if (layout.role === 'agenda' && view.kind === 'bullets') continue; // the write path fills it
    if (view.kind === 'title') out[name] = freshTitle(document, layouts, words);
    else if (view.kind === 'items') {
      const count = Math.max(view.min_items ?? 1, Math.min(...(view.presets || []).map((p) => p.count ?? 1)));
      out[name] = Array.from({ length: count }, (_, i) => starterItem(layout, name, i + 1, words));
    } else if (view.kind === 'tree') {
      const children = Math.min(...(view.presets || [{ children: 2 }]).map((p) => p.children ?? 2));
      out[name] = {
        ...starterItem(layout, name, 1, words),
        children: Array.from({ length: Math.max(1, children) }, (_, i) => starterItem(layout, name, i + 2, words)),
      };
    } else if (view.kind === 'bullets') {
      out[name] = Array.from({ length: Math.max(1, view.min_items ?? 1) }, () => words.text);
    } else if (view.kind !== 'image' && view.kind !== 'choice' && view.kind !== 'table') {
      out[name] = inlineWord(view.kind, words);
    }
  }
  return out;
}

/** Whether a new slide on `layout` needs a picture before it can be saved. */
export function needsPicture(layout: LayoutEntry): string | null {
  const found = Object.entries(layout.slots).find(([, view]) => view.required && view.kind === 'image');
  return found ? found[0] : null;
}

/** The slide's values once on another layout, as the server maps them (`change_layout`). */
export function changedSlots(slide: DeckSlide, change: LayoutChange): Record<string, unknown> {
  const dropped = new Set(change.dropped);
  const out: Record<string, unknown> = {};
  for (const [name, value] of Object.entries(slide.slots)) {
    if (dropped.has(name)) continue;
    out[change.moved[name] ?? name] = value;
  }
  return out;
}

/** A slot's name in words: `left_body` -> "Left body". */
export function slotLabel(name: string): string {
  const words = name.replace(/[_-]+/g, ' ').trim();
  return words ? words[0].toUpperCase() + words.slice(1) : name;
}

/** What a layout change does to the slide's values, by slot: kept in a slot of the same name,
 * moved to another one, or dropped (the server's mapping). Empty values are left out. */
export type LayoutChangeSummary = {
  kept: string[];
  moved: Array<{ from: string; to: string }>;
  dropped: string[];
};

export function layoutChangeSummary(slide: DeckSlide, change: LayoutChange): LayoutChangeSummary {
  const dropped = new Set(change.dropped);
  const filled = Object.keys(slide.slots).filter((name) => valueSummary(slide.slots[name]) !== '');
  const staying = filled.filter((name) => !dropped.has(name));
  return {
    kept: staying.filter((name) => (change.moved[name] ?? name) === name),
    moved: staying
      .filter((name) => (change.moved[name] ?? name) !== name)
      .map((name) => ({ from: name, to: change.moved[name] })),
    dropped: change.dropped.filter((name) => filled.includes(name)),
  };
}

/** The catalogue's words for slots (`slides.slots`): `t.has` and `t`, as next-intl gives them. */
export type SlotWords = { has: (key: string) => boolean; say: (key: string, values?: { n: number }) => string };

/**
 * A slot's name as a reader says it: its label in the catalogue ("Left column"), a numbered one
 * from its family's (`header_2`: "Heading 2"), else its words (`slotLabel`).
 */
export function slotName(name: string, words: SlotWords): string {
  if (words.has(name)) return words.say(name);
  const numbered = /^(.+)_(\d+)$/.exec(name);
  if (numbered && words.has(`${numbered[1]}_n`)) return words.say(`${numbered[1]}_n`, { n: Number(numbered[2]) });
  return slotLabel(name);
}

/** What a reader sees of a value, short: the dropped ones of a layout change say what is lost. */
export function valueSummary(value: unknown, limit = 60): string {
  let text = '';
  if (typeof value === 'string') text = plainText(value).replace(/\n/g, ' ');
  else if (Array.isArray(value)) text = value.map((v) => valueSummary(v, limit)).filter(Boolean).join(', ');
  else if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>;
    text = typeof record.alt === 'string' ? record.alt : Object.values(record).map((v) => valueSummary(v, limit)).filter(Boolean).join(', ');
  }
  return text.length > limit ? `${text.slice(0, limit - 1).trimEnd()}…` : text;
}

/** The violations of a report on the slides of `document`, at their boxes. */
export function reportMarks(report: DeckReport | null, document: DeckDocument | null): SlotViolationMark[] {
  if (!report || !document) return [];
  const ids = new Set(document.slides.map((s) => s.id));
  return report.violations
    .filter((v) => v.slide && ids.has(v.slide))
    .map((v) => ({ slide: v.slide as string, slot: v.slot, item: v.item, message: violationText(v.message) }));
}

/** The violations a report gives that no slide of `document` can show (a slide that is not there). */
export function unplacedViolations(report: DeckReport | null, document: DeckDocument | null): string[] {
  if (!report) return [];
  const ids = new Set((document?.slides || []).map((s) => s.id));
  return report.violations.filter((v) => !v.slide || !ids.has(v.slide)).map((v) => v.message);
}

/**
 * The document with a copy of the slide right after it, under the next free `s<n>` id. Slide
 * titles are unique, so the copy's title takes the next free "(2)", "(3)"…
 */
export function duplicateSlideOf(document: DeckDocument, slideId: string, layout: LayoutEntry | null): DeckDocument {
  const at = document.slides.findIndex((s) => s.id === slideId);
  if (at < 0) return document;
  const slide = document.slides[at];
  const titleSlot = layout ? Object.entries(layout.slots).find(([, view]) => view.kind === 'title')?.[0] : undefined;
  const original = titleSlot && typeof slide.slots[titleSlot] === 'string' ? (slide.slots[titleSlot] as string) : '';
  const taken = new Set(
    document.slides.map((s) => (titleSlot && typeof s.slots[titleSlot] === 'string' ? (s.slots[titleSlot] as string) : '').toLowerCase()),
  );
  let title = original;
  for (let n = 2; original && taken.has(title.toLowerCase()); n += 1) title = `${original} (${n})`;
  const highest = Math.max(0, ...document.slides.map((s) => Number(/^s(\d+)$/.exec(s.id)?.[1] ?? 0)));
  const copy: DeckSlide = JSON.parse(JSON.stringify(slide));
  copy.id = `s${highest + 1}`;
  if (titleSlot && original) copy.slots[titleSlot] = title;
  const slides = [...document.slides];
  slides.splice(at + 1, 0, copy);
  return { ...document, slides };
}
