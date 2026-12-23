/**
 * A deck on layouts (#2207): `deck.json` and the routes that read and write it.
 *
 * `deck.json` is the source of truth (ADR 20261222_nexus_slides_deck_contract): each slide is a
 * layout and the values of its slots. The editor changes values, never HTML, and every save goes
 * through the one checked write path, on the version it read (`base`):
 *
 *   GET  /api/slides/projects/{slug}/document?workspace_id=      deck.json and its commit_sha
 *   PUT  /api/slides/projects/{slug}/document                    422 {message, report}, 409 conflict
 *   GET  /api/slides/projects/{slug}/deck?editing=true            the render, empty slots drawn
 *   POST /api/slides/projects/{slug}/preview                     a draft rendered, unsaved
 *   GET  /api/slides/projects/{slug}/layouts                     catalogue and sample slides
 *   POST /api/slides/projects/{slug}/slides/change-layout        {preview} what moves, what drops
 *   POST /api/slides/projects/{slug}/assets                      a picture into the deck's drive folder
 *   POST /api/slides/projects/{slug}/publish                     onto the default branch
 *
 * The functions on documents are pure: they return a new document and leave the given one as is.
 */
import { msg } from '@/i18n/message';
import { officeApiError } from '@/components/office/office-page';
import { slidesApiErrorMessage } from '@/lib/create-slides-project';
import { authFetch } from '@/stores/auth';

export type SlotKind =
  | 'title'
  | 'subtitle'
  | 'lead'
  | 'text'
  | 'bullets'
  | 'heading'
  | 'figure'
  | 'caption'
  | 'image'
  | 'table'
  | 'choice'
  | 'items'
  | 'tree';

export type DeckSlide = {
  id: string;
  layout: string;
  slots: Record<string, unknown>;
  notes?: string;
};

export type DeckDocument = {
  version: number;
  theme?: string;
  slides: DeckSlide[];
  [key: string]: unknown;
};

export type DeckPicture = { src: string; alt: string };

/** An item of an `items` slot, or a person of a `tree` (with `children`). */
export type DeckItem = Record<string, unknown> & { children?: DeckItem[] };

export type SlotPreset = {
  id: string;
  arrangement?: string;
  count?: number;
  children?: number;
  grandchildren?: number;
  /** Characters a field takes in this preset. */
  capacities?: Record<string, number>;
};

/** One slot of a layout, as the catalogue gives it (`operations.layout_catalogue`). */
export type SlotView = {
  kind: SlotKind;
  required: boolean;
  capacity?: number;
  min_items?: number;
  max_items?: number;
  /** Where the slot is shown: `tabs` for a section's tab label. Absent: on the slide. */
  shown?: string;
  choices?: string[];
  arranged_by?: string;
  fields?: Record<string, { required: boolean; capacity?: number }>;
  presets?: SlotPreset[];
  description?: string;
};

export type LayoutEntry = {
  id: string;
  name: string;
  role: 'cover' | 'agenda' | 'section' | 'content' | 'closing' | string;
  description: string;
  slots: Record<string, SlotView>;
  tabs?: boolean;
  backdrop?: boolean;
};

/** One violation of the report every check level returns. `item` counts from 1. */
export type DeckViolation = {
  level: string;
  rule: string;
  message: string;
  slide: string | null;
  slot: string | null;
  item: number | null;
  limit: number | null;
  actual: number | null;
};

export type DeckReport = { ok: boolean; violations: DeckViolation[] };

export type DeckRead = { document: DeckDocument; commitSha: string; readOnly: boolean };

/** What changing a slide's layout does to its values. */
export type LayoutChange = { moved: Record<string, string>; dropped: string[] };

/** A save the checks refused: nothing was saved. `report` says why, slide by slide. */
export class DeckRejectedError extends Error {
  constructor(
    message: string,
    readonly report: DeckReport,
  ) {
    super(message);
  }
}

/** A save on a version the deck has moved past (another writer, the agent). */
export class DeckConflictError extends Error {
  constructor(
    message: string,
    readonly current: string | null,
  ) {
    super(message);
  }
}

const KINDS_INLINE = new Set<SlotKind>(['title', 'subtitle', 'lead', 'heading', 'figure', 'caption']);

/** Whether a slot of `kind` takes one line of inline Markdown. */
export function isInlineKind(kind: SlotKind): boolean {
  return KINDS_INLINE.has(kind);
}

/** Whether the editor fills a slot of `kind` by typing in its box. */
export function isTypedKind(kind: SlotKind): boolean {
  return isInlineKind(kind) || kind === 'text' || kind === 'bullets';
}

// --- the routes -----------------------------------------------------------------------------

function base(slug: string): string {
  return `/api/slides/projects/${encodeURIComponent(slug)}`;
}

function query(workspaceId: string, extra: Record<string, string> = {}): string {
  return new URLSearchParams({ workspace_id: workspaceId, ...extra }).toString();
}

type Detail = { detail?: unknown };

async function failure(res: Response, fallback: ReturnType<typeof msg>): Promise<Error> {
  const body = (await res.json().catch(() => ({}))) as Detail;
  const detail = body.detail as { message?: string; report?: DeckReport; base?: string; conflict?: boolean } | undefined;
  if (res.status === 422 && detail && typeof detail === 'object' && detail.report) {
    return new DeckRejectedError(detail.message || '', detail.report);
  }
  if (res.status === 409 && detail && typeof detail === 'object' && detail.conflict) {
    return new DeckConflictError(detail.message || '', detail.base ?? null);
  }
  return officeApiError(slidesApiErrorMessage(body.detail, ''), fallback);
}

function json(body: unknown): RequestInit {
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

export async function readDeckDocument(workspaceId: string, slug: string): Promise<DeckRead> {
  const res = await authFetch(`${base(slug)}/document?${query(workspaceId, { _: String(Date.now()) })}`, {
    cache: 'no-store',
  });
  if (!res.ok) throw await failure(res, msg('documents.office.page.loadFailed', { noun: 'deck' }));
  const body = (await res.json()) as { document: DeckDocument; commit_sha?: string | null; read_only?: boolean };
  return { document: body.document, commitSha: body.commit_sha || '', readOnly: Boolean(body.read_only) };
}

/** Save through the write path, on `base`. Throws `DeckRejectedError` or `DeckConflictError`. */
export async function saveDeckDocument(
  workspaceId: string,
  slug: string,
  document: DeckDocument,
  baseSha: string,
  message = 'chore(slides): edit the deck',
): Promise<{ document: DeckDocument; commitSha: string }> {
  const res = await authFetch(`${base(slug)}/document`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workspace_id: workspaceId, document, base: baseSha, message }),
  });
  if (!res.ok) throw await failure(res, msg('documents.office.page.saveFailed', { status: res.status }));
  const body = (await res.json()) as { document: DeckDocument; commit_sha: string };
  return { document: body.document, commitSha: body.commit_sha };
}

/** The editor's render of the saved deck: every slot drawn, the empty ones as empty boxes. */
export async function readDeckHtml(
  workspaceId: string,
  slug: string,
  editing = true,
): Promise<{ html: string; readOnly: boolean }> {
  const extra: Record<string, string> = { _: String(Date.now()) };
  if (editing) extra.editing = 'true';
  const res = await authFetch(`${base(slug)}/deck?${query(workspaceId, extra)}`, { cache: 'no-store' });
  if (!res.ok) throw await failure(res, msg('documents.office.page.loadFailed', { noun: 'deck' }));
  const body = (await res.json()) as { html: string; read_only?: boolean };
  return { html: body.html, readOnly: Boolean(body.read_only) };
}

/** A draft rendered as it is, nothing checked or saved. */
export async function previewDeckDocument(workspaceId: string, slug: string, document: DeckDocument): Promise<string> {
  const res = await authFetch(`${base(slug)}/preview`, json({ workspace_id: workspaceId, document }));
  if (!res.ok) throw await failure(res, msg('documents.office.page.loadFailed', { noun: 'deck' }));
  return ((await res.json()) as { html: string }).html;
}

/** The layouts of the deck's template, and one sample slide per layout (its id the layout's). */
export async function readLayoutGallery(
  workspaceId: string,
  slug: string,
): Promise<{ layouts: LayoutEntry[]; html: string }> {
  const res = await authFetch(`${base(slug)}/layouts?${query(workspaceId)}`);
  if (!res.ok) throw await failure(res, msg('slides.editor.layoutsFailed'));
  return (await res.json()) as { layouts: LayoutEntry[]; html: string };
}

export type DeckMutation = {
  section_index: number;
  section_count: number;
  html?: string | null;
  commit_sha?: string | null;
  document?: DeckDocument | null;
  change?: LayoutChange | null;
};

/** What putting the slide at `index` on `layout` would move and drop; nothing changes. */
export async function previewLayoutChange(
  workspaceId: string,
  slug: string,
  index: number,
  layout: string,
): Promise<LayoutChange> {
  const res = await authFetch(
    `${base(slug)}/slides/change-layout`,
    json({ workspace_id: workspaceId, index, layout, preview: true }),
  );
  if (!res.ok) throw await failure(res, msg('documents.office.page.changeFailed', { status: res.status }));
  return ((await res.json()) as { change: LayoutChange }).change;
}

/** Put the slide at `index` on `layout`, through the write path. */
export async function changeSlideLayout(
  workspaceId: string,
  slug: string,
  index: number,
  layout: string,
): Promise<DeckMutation> {
  const res = await authFetch(`${base(slug)}/slides/change-layout`, json({ workspace_id: workspaceId, index, layout }));
  if (!res.ok) throw await failure(res, msg('documents.office.page.changeFailed', { status: res.status }));
  return (await res.json()) as DeckMutation;
}

/** Insert a slide on `layout` after `afterIndex` (-1: at the end) with its values. */
export async function insertDeckSlide(
  workspaceId: string,
  slug: string,
  afterIndex: number,
  layout: string,
  slots: Record<string, unknown>,
): Promise<DeckMutation> {
  const res = await authFetch(
    `${base(slug)}/slides/insert`,
    json({ workspace_id: workspaceId, after_index: afterIndex, layout, slots }),
  );
  if (!res.ok) throw await failure(res, msg('documents.office.page.changeFailed', { status: res.status }));
  return (await res.json()) as DeckMutation;
}

/** The deck as saved, onto the default branch of the workspace's repository. */
export async function publishDeck(workspaceId: string, slug: string): Promise<string> {
  const res = await authFetch(`${base(slug)}/publish`, json({ workspace_id: workspaceId }));
  if (!res.ok) throw await failure(res, msg('slides.editor.publishFailed'));
  return ((await res.json()) as { commit_sha: string }).commit_sha;
}

export type DeckAsset = { name: string; path: string };

/** The deck's pictures in the workspace drive (`operations/slides/<deck>/assets/`). */
export async function listDeckPictures(workspaceId: string, slug: string): Promise<DeckAsset[]> {
  const res = await authFetch(`${base(slug)}/tree?${query(workspaceId)}`);
  if (!res.ok) throw await failure(res, msg('slides.editor.picturesFailed'));
  const body = (await res.json()) as { assets?: DeckAsset[] };
  return (body.assets || []).filter((a) => /\.(png|jpe?g|gif|webp|svg|avif)$/i.test(a.name));
}

/** Put a picture in the deck's drive folder; its `path` is an image slot's `src`. */
export async function uploadDeckPicture(workspaceId: string, slug: string, file: File): Promise<DeckAsset> {
  const form = new FormData();
  form.append('workspace_id', workspaceId);
  form.append('file', file);
  const res = await authFetch(`${base(slug)}/assets`, { method: 'POST', body: form });
  if (!res.ok) throw await failure(res, msg('slides.editor.uploadFailed'));
  return (await res.json()) as DeckAsset;
}

/** The URL a deck's picture is read from, by its file name. */
export function deckPictureUrl(workspaceId: string, slug: string, name: string): string {
  return `${base(slug)}/assets/${encodeURIComponent(name)}?${query(workspaceId)}`;
}

// --- reading a document ---------------------------------------------------------------------

export function slideIndexById(document: DeckDocument, slideId: string): number {
  return document.slides.findIndex((s) => s.id === slideId);
}

/** The value a reader sees, as the server counts capacities (`markdown.plain_text`). */
export function plainText(markdown: string): string {
  return markdown
    .replace(/\r\n/g, '\n')
    .split('\n')
    .map((line) => line.trim().replace(/^[-*] +/, ''))
    .filter(Boolean)
    .map((line) =>
      line
        .replace(/\\([\\`*_{}[\]()#+\-.!>|~])/g, '\u0000$1')
        .replace(/\[([^\]]*)\]\(([^)\s]*)\)/g, '$1')
        .replace(/(\*\*|__)(?=\S)(.+?)(?<=\S)\1/g, '$2')
        .replace(/\*(?=\S)(.+?)(?<=\S)\*/g, '$1')
        .replace(/(?<!\w)_(?=\S)(.+?)(?<=\S)_(?!\w)/g, '$1')
        .replace(/\u0000/g, '')
        .split(/\s+/)
        .filter(Boolean)
        .join(' '),
    )
    .join('\n');
}

/** The preset a structured value takes: by its item count, or its tree's shape, and the choice. */
export function presetFor(view: SlotView, value: unknown, choice: string | null): SlotPreset | null {
  const presets = (view.presets || []).filter((p) => !view.arranged_by || !p.arrangement || p.arrangement === choice);
  if (view.kind === 'items') {
    const count = Array.isArray(value) ? value.length : 0;
    return presets.find((p) => p.count === count) ?? null;
  }
  if (view.kind === 'tree') {
    const root = (value && typeof value === 'object' ? value : {}) as DeckItem;
    const children = Array.isArray(root.children) ? root.children : [];
    const most = Math.max(0, ...children.map((c) => (Array.isArray(c.children) ? c.children.length : 0)));
    return presets.find((p) => p.children === children.length && (p.grandchildren ?? 0) >= most) ?? null;
  }
  return null;
}

/** The choice a structured slot is arranged by: the slide's value, else the first. */
export function chosenArrangement(slide: DeckSlide, layout: LayoutEntry, slot: string): string | null {
  const by = layout.slots[slot]?.arranged_by;
  if (!by) return null;
  const value = slide.slots[by];
  return typeof value === 'string' && value ? value : layout.slots[by]?.choices?.[0] ?? null;
}

// --- changing a document --------------------------------------------------------------------

function withSlide(document: DeckDocument, slideId: string, change: (slide: DeckSlide) => DeckSlide): DeckDocument {
  return {
    ...document,
    slides: document.slides.map((slide) => (slide.id === slideId ? change(slide) : slide)),
  };
}

function empty(value: unknown): boolean {
  if (value == null) return true;
  if (typeof value === 'string') return !value.trim();
  if (Array.isArray(value)) return value.length === 0;
  if (typeof value === 'object') return Object.keys(value as object).length === 0;
  return false;
}

/** The document with `value` in the slide's slot; an empty value clears the slot. */
export function setSlot(document: DeckDocument, slideId: string, slot: string, value: unknown): DeckDocument {
  return withSlide(document, slideId, (slide) => {
    const slots = { ...slide.slots };
    if (empty(value)) delete slots[slot];
    else slots[slot] = value;
    return { ...slide, slots };
  });
}

/** An item's path in a structured value: `1`, `2`… for items, `root`, `1`, `1.2` for a tree. */
function itemPath(key: string): number[] {
  if (key === 'root') return [];
  return key.split('.').map((n) => Number(n) - 1);
}

function cloneValue<T>(value: T): T {
  return JSON.parse(JSON.stringify(value ?? null)) as T;
}

/** The structured value with `change` applied to the list holding item `key` (and its index). */
function inList(
  value: unknown,
  kind: SlotKind,
  key: string,
  change: (list: DeckItem[], index: number) => void,
): unknown {
  const next = cloneValue(value);
  const path = itemPath(key);
  if (kind === 'items') {
    const list = Array.isArray(next) ? (next as DeckItem[]) : [];
    change(list, path[0] ?? list.length);
    return list;
  }
  const root = (next && typeof next === 'object' ? next : {}) as DeckItem;
  if (!path.length) return root;
  let parent: DeckItem = root;
  for (const step of path.slice(0, -1)) {
    parent = (parent.children || [])[step] as DeckItem;
    if (!parent) return root;
  }
  parent.children = parent.children || [];
  change(parent.children, path[path.length - 1]);
  if (!parent.children.length) delete parent.children;
  return root;
}

function nodeAt(value: unknown, kind: SlotKind, key: string): DeckItem | null {
  const path = itemPath(key);
  if (kind === 'items') return (Array.isArray(value) ? (value as DeckItem[])[path[0]] : null) ?? null;
  let node = (value && typeof value === 'object' ? value : null) as DeckItem | null;
  for (const step of path) node = (node?.children || [])[step] ?? null;
  return node;
}

/** The document with a field of an item (or of a person of a tree) set; empty clears it. */
export function setItemField(
  document: DeckDocument,
  slideId: string,
  slot: string,
  kind: SlotKind,
  key: string,
  field: string,
  value: string,
): DeckDocument {
  return withSlide(document, slideId, (slide) => {
    const next = cloneValue(slide.slots[slot]) ?? (kind === 'items' ? [] : {});
    const node = nodeAt(next, kind, key);
    if (!node) return slide;
    if (value.trim()) node[field] = value;
    else delete node[field];
    return { ...slide, slots: { ...slide.slots, [slot]: next } };
  });
}

/** The document with a new item after `key` (a tree: a new person beside it, or under it). */
export function addItem(
  document: DeckDocument,
  slideId: string,
  slot: string,
  kind: SlotKind,
  key: string | null,
  item: DeckItem,
  { under = false }: { under?: boolean } = {},
): DeckDocument {
  return withSlide(document, slideId, (slide) => {
    const value = slide.slots[slot];
    let next: unknown;
    if (kind === 'tree' && (under || key === 'root' || key === null)) {
      const root = cloneValue(value) ?? {};
      const parent = key && key !== 'root' ? nodeAt(root, kind, key) : (root as DeckItem);
      if (!parent) return slide;
      parent.children = [...(parent.children || []), item];
      next = root;
    } else if (key === null) {
      next = [...(Array.isArray(value) ? value : []), item];
    } else {
      next = inList(value, kind, key, (list, index) => list.splice(index + 1, 0, item));
    }
    return { ...slide, slots: { ...slide.slots, [slot]: next } };
  });
}

/** The document without item `key` (a tree's person with the people under them). */
export function removeItem(document: DeckDocument, slideId: string, slot: string, kind: SlotKind, key: string): DeckDocument {
  if (kind === 'tree' && key === 'root') return document;
  return withSlide(document, slideId, (slide) => ({
    ...slide,
    slots: { ...slide.slots, [slot]: inList(slide.slots[slot], kind, key, (list, index) => list.splice(index, 1)) },
  }));
}

/** The document with item `key` moved one place earlier (-1) or later (+1) among its siblings. */
export function moveItem(
  document: DeckDocument,
  slideId: string,
  slot: string,
  kind: SlotKind,
  key: string,
  by: -1 | 1,
): DeckDocument {
  return withSlide(document, slideId, (slide) => ({
    ...slide,
    slots: {
      ...slide.slots,
      [slot]: inList(slide.slots[slot], kind, key, (list, index) => {
        const to = index + by;
        if (to < 0 || to >= list.length) return;
        const [moved] = list.splice(index, 1);
        list.splice(to, 0, moved);
      }),
    },
  }));
}

/** Where item `key` sits among its siblings: its place and how many they are. */
export function itemPlace(slide: DeckSlide, slot: string, kind: SlotKind, key: string): { index: number; count: number } {
  const value = slide.slots[slot];
  const path = itemPath(key);
  if (kind === 'items') return { index: path[0] ?? 0, count: Array.isArray(value) ? value.length : 0 };
  if (!path.length) return { index: 0, count: 1 };
  const parentKey = path.length > 1 ? String(path[0] + 1) : 'root';
  const parent = nodeAt(value, kind, parentKey);
  return { index: path[path.length - 1], count: parent?.children?.length ?? 0 };
}

/** The number of items of a structured value (a tree: its people). */
export function itemCount(value: unknown, kind: SlotKind): number {
  if (kind === 'items') return Array.isArray(value) ? value.length : 0;
  const count = (node: DeckItem | null): number =>
    node ? 1 + (node.children || []).reduce((sum, child) => sum + count(child), 0) : 0;
  return count((value && typeof value === 'object' ? value : null) as DeckItem | null);
}

// --- violations, slide by slide -------------------------------------------------------------

/** The ids of the slides a report flags. */
export function failingSlides(report: DeckReport | null): string[] {
  if (!report) return [];
  return [...new Set(report.violations.map((v) => v.slide).filter((id): id is string => Boolean(id)))];
}
