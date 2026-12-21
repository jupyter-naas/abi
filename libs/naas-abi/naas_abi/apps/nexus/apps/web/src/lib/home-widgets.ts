import { authFetch } from '@/stores/auth';
import type { FeatureKey } from '@/lib/feature-access';

/**
 * Home desk widgets (#2078): one layout per workspace, kept by the API
 * (`/api/workspaces/{id}/home-widgets`). Owners and admins of the workspace (and so its
 * organization's admins and the platform admin) edit it; every member sees the widgets
 * of the features they may use. The API checks the same rules; this file draws them.
 */

export type HomeWidgetType = 'clock' | 'note' | 'links' | 'conversations' | 'starred' | 'apps';
export type HomeWidgetSize = 'small' | 'medium' | 'large';

export interface HomeWidgetLink {
  label: string;
  url: string;
}

export interface HomeWidgetConfig {
  title?: string;
  text?: string;
  links?: HomeWidgetLink[];
}

export interface HomeWidget {
  id: string;
  type: HomeWidgetType;
  size: HomeWidgetSize;
  config: HomeWidgetConfig;
  /** Its cell on the desk grid (column, row), where it was dragged; none: the first free cell. */
  x?: number;
  y?: number;
}

export interface HomeWidgetKind {
  type: HomeWidgetType;
  label: string;
  description: string;
  /** The feature the widget needs; none: always offered. */
  feature?: FeatureKey;
  defaultSize: HomeWidgetSize;
  /** Its content is written by an admin (a dialog opens when it is added). */
  configurable?: boolean;
}

export const HOME_WIDGET_SIZES: HomeWidgetSize[] = ['small', 'medium', 'large'];
export const MAX_HOME_WIDGETS = 24;
export const MAX_NOTE_LENGTH = 2000;
export const MAX_LINKS = 8;

export const HOME_WIDGET_CATALOG: HomeWidgetKind[] = [
  { type: 'clock', label: 'Clock', description: 'The time and the date.', defaultSize: 'small' },
  {
    type: 'note',
    label: 'Note',
    description: 'A message for everyone: a welcome, an announcement.',
    defaultSize: 'medium',
    configurable: true,
  },
  {
    type: 'links',
    label: 'Links',
    description: 'Bookmarks the team uses every day.',
    defaultSize: 'medium',
    configurable: true,
  },
  {
    type: 'conversations',
    label: 'Recent conversations',
    description: 'Your latest chats in this workspace.',
    feature: 'chat',
    defaultSize: 'medium',
  },
  {
    type: 'starred',
    label: 'Starred',
    description: 'Your starred files and folders.',
    feature: 'files',
    defaultSize: 'medium',
  },
  { type: 'apps', label: 'Apps', description: 'The apps of this workspace.', feature: 'apps', defaultSize: 'medium' },
];

export function widgetKind(type: HomeWidgetType): HomeWidgetKind | undefined {
  return HOME_WIDGET_CATALOG.find((kind) => kind.type === type);
}

/** The kinds someone may add or see, given whether each feature is usable. */
export function availableWidgetKinds(canUse: (feature: FeatureKey) => boolean): HomeWidgetKind[] {
  return HOME_WIDGET_CATALOG.filter((kind) => !kind.feature || canUse(kind.feature));
}

/** The widgets someone sees: those of a known kind whose feature they may use. */
export function visibleWidgets(widgets: HomeWidget[], canUse: (feature: FeatureKey) => boolean): HomeWidget[] {
  const kinds = new Set(availableWidgetKinds(canUse).map((kind) => kind.type));
  return widgets.filter((widget) => kinds.has(widget.type));
}

export function newWidgetId(): string {
  return `w${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
}

export function addWidget(widgets: HomeWidget[], kind: HomeWidgetKind, id = newWidgetId()): HomeWidget[] {
  if (widgets.length >= MAX_HOME_WIDGETS) return widgets;
  const config: HomeWidgetConfig =
    kind.type === 'note' ? { text: '' } : kind.type === 'links' ? { links: [] } : {};
  return [...widgets, { id, type: kind.type, size: kind.defaultSize, config }];
}

export function removeWidget(widgets: HomeWidget[], id: string): HomeWidget[] {
  return widgets.filter((widget) => widget.id !== id);
}

export function updateWidget(widgets: HomeWidget[], id: string, change: Partial<Omit<HomeWidget, 'id' | 'type'>>) {
  return widgets.map((widget) => (widget.id === id ? { ...widget, ...change } : widget));
}

/**
 * The desk grid, shared by the icons and the widgets: square cells of CELL px, GAP px
 * apart. An icon takes one cell; a widget takes a block of cells and starts on one.
 */
export const DESK_CELL = 96;
export const DESK_GAP = 16;
export const DESK_PITCH = DESK_CELL + DESK_GAP;
export const MAX_DESK_CELL = 63;

/** Columns and rows a widget takes. */
export function widgetSpan(size: HomeWidgetSize): { w: number; h: number } {
  return size === 'small' ? { w: 2, h: 2 } : size === 'medium' ? { w: 4, h: 2 } : { w: 4, h: 4 };
}

/** How many cells fit in a length of `px` (at least the widest widget). */
export function deskCells(px: number): number {
  return Math.max(4, Math.floor((px + DESK_GAP) / DESK_PITCH));
}

/**
 * The pitch (cell and gap, px) of a desk `px` wide: its `deskCells` columns stretched to
 * fill the whole width, so the last column reaches the right edge. Never below DESK_PITCH.
 */
export function deskPitch(px: number): number {
  // One px short: the measured width is rounded, and a grid wider than the desk would scroll.
  return Math.max(DESK_PITCH, (px - 1 + DESK_GAP) / deskCells(px));
}

export interface PlacedWidget extends HomeWidget {
  x: number;
  y: number;
}

/** A block of desk cells: its first column and row, and how many it spans. */
export interface DeskBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

function overlaps(a: DeskBox, b: DeskBox) {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

/**
 * Every widget with a cell on a desk `columns` wide. A widget keeps the cell it was
 * dragged to (pulled left when the desk is narrower); the others, and one that would
 * cover a placed one, take the first free cell, scanning from the right edge down, so
 * they sit away from the icons.
 */
export function placeWidgets(widgets: HomeWidget[], columns: number): PlacedWidget[] {
  const taken: { x: number; y: number; w: number; h: number }[] = [];
  const fits = (box: { x: number; y: number; w: number; h: number }) => !taken.some((t) => overlaps(t, box));
  const placed = new Map<string, PlacedWidget>();
  const later: HomeWidget[] = [];
  for (const widget of widgets) {
    const { w, h } = widgetSpan(widget.size);
    if (widget.x === undefined || widget.y === undefined) {
      later.push(widget);
      continue;
    }
    const box = { x: Math.max(0, Math.min(widget.x, columns - w)), y: widget.y, w, h };
    if (fits(box)) {
      taken.push(box);
      placed.set(widget.id, { ...widget, x: box.x, y: box.y });
    } else {
      later.push(widget);
    }
  }
  for (const widget of later) {
    const { w, h } = widgetSpan(widget.size);
    let spot: { x: number; y: number } | null = null;
    for (let y = 0; y <= MAX_DESK_CELL && !spot; y += 1) {
      for (let x = columns - w; x >= 0 && !spot; x -= 1) {
        if (fits({ x, y, w, h })) spot = { x, y };
      }
    }
    const box = { ...(spot ?? { x: 0, y: 0 }), w, h };
    taken.push(box);
    placed.set(widget.id, { ...widget, x: box.x, y: box.y });
  }
  return widgets.map((widget) => placed.get(widget.id)!);
}

/**
 * Drop the widget `id` on the cell (x, y) of a desk `columns` wide: every widget then
 * keeps the cell it shows. Refused (the layout comes back unchanged) off the grid, over
 * another widget, or over a `blocked` cell (under the floating corner buttons).
 */
export function dropWidget(
  widgets: HomeWidget[],
  id: string,
  x: number,
  y: number,
  columns: number,
  blocked: DeskBox[] = [],
): HomeWidget[] {
  const placed = placeWidgets(widgets, columns);
  const moving = placed.find((widget) => widget.id === id);
  if (!moving) return widgets;
  const { w, h } = widgetSpan(moving.size);
  if (x < 0 || y < 0 || x + w > columns || y > MAX_DESK_CELL) return widgets;
  const box = { x, y, w, h };
  if (blocked.some((cells) => overlaps(box, cells))) return widgets;
  const covers = placed.some((other) => other.id !== id && overlaps(box, { x: other.x, y: other.y, ...widgetSpan(other.size) }));
  if (covers) return widgets;
  return placed.map((widget) => (widget.id === id ? { ...widget, x, y } : widget));
}

/**
 * The cells of `count` icons, row by row from the top left, around the widgets: an icon
 * never sits under a widget, it moves to the next free cell.
 */
export function placeIcons(count: number, widgets: PlacedWidget[], columns: number): { x: number; y: number }[] {
  const taken = new Set<string>();
  for (const widget of widgets) {
    const { w, h } = widgetSpan(widget.size);
    for (let dx = 0; dx < w; dx += 1) for (let dy = 0; dy < h; dy += 1) taken.add(`${widget.x + dx}:${widget.y + dy}`);
  }
  const cells: { x: number; y: number }[] = [];
  for (let index = 0; cells.length < count; index += 1) {
    const cell = { x: index % columns, y: Math.floor(index / columns) };
    if (!taken.has(`${cell.x}:${cell.y}`)) cells.push(cell);
  }
  return cells;
}

/** How many rows of `pitch` px fit in a height of `px` (at least one). */
export function deskRows(px: number, pitch = DESK_PITCH): number {
  return Math.max(1, Math.floor((px + DESK_GAP) / pitch));
}

/**
 * Where a widget being dragged shows (top-left corner, px from the grid's origin): the
 * pointer's spot, held inside a desk `columns` wide and `rows` high (cells `pitch` px
 * apart), so the card stops at every edge of the page instead of leaving it.
 */
export function clampToDesk(
  left: number,
  top: number,
  size: HomeWidgetSize,
  columns: number,
  rows: number,
  pitch = DESK_PITCH,
): { left: number; top: number } {
  const { w, h } = widgetSpan(size);
  const maxLeft = Math.max(0, columns - w) * pitch;
  const maxTop = Math.max(0, Math.min(rows - h, MAX_DESK_CELL)) * pitch;
  return { left: Math.min(Math.max(0, left), maxLeft), top: Math.min(Math.max(0, top), maxTop) };
}

/** The cell a widget shown at (left, top) px lands on: the nearest one. */
export function nearestCell(left: number, top: number, pitch = DESK_PITCH): { x: number; y: number } {
  return { x: Math.round(left / pitch), y: Math.round(top / pitch) };
}

/** Whether the widget `id` may be dropped on (x, y): on the grid, over no other widget and no blocked cell. */
export function canDropWidget(
  widgets: HomeWidget[],
  id: string,
  x: number,
  y: number,
  columns: number,
  blocked: DeskBox[] = [],
): boolean {
  return dropWidget(widgets, id, x, y, columns, blocked) !== widgets;
}

/**
 * The cells a rectangle covers, even partly (px from the grid's origin; the gaps between
 * cells do not count), or null when it lies in a gap or above or left of the grid.
 */
export function cellsUnder(
  left: number,
  top: number,
  width: number,
  height: number,
  pitch = DESK_PITCH,
): DeskBox | null {
  const span = (start: number, length: number) => {
    const first = Math.max(0, Math.floor((start - (pitch - DESK_GAP)) / pitch) + 1);
    const last = Math.ceil((start + length) / pitch) - 1;
    return last >= first ? { first, count: last - first + 1 } : null;
  };
  const columns = span(left, width);
  const rows = span(top, height);
  return columns && rows ? { x: columns.first, y: rows.first, w: columns.count, h: rows.count } : null;
}

/** How many rows a list widget shows at each size. */
export function widgetRows(size: HomeWidgetSize): number {
  return size === 'large' ? 12 : 5;
}

/** A link's text: its label, else its host. */
export function linkLabel(link: HomeWidgetLink): string {
  if (link.label.trim()) return link.label.trim();
  try {
    return new URL(link.url).host;
  } catch {
    return link.url;
  }
}

export function isHttpUrl(value: string): boolean {
  try {
    const url = new URL(value.trim());
    return (url.protocol === 'http:' || url.protocol === 'https:') && Boolean(url.host);
  } catch {
    return false;
  }
}

const base = (workspaceId: string) => `/api/workspaces/${encodeURIComponent(workspaceId)}/home-widgets`;

async function errorDetail(response: Response, fallback: string): Promise<string> {
  try {
    const data = (await response.json()) as { detail?: unknown };
    if (typeof data.detail === 'string') return data.detail;
  } catch {
    // not JSON
  }
  return fallback;
}

export async function fetchHomeWidgets(workspaceId: string): Promise<HomeWidget[]> {
  const response = await authFetch(base(workspaceId));
  if (!response.ok) throw new Error(await errorDetail(response, 'Could not load the widgets'));
  const data = (await response.json()) as { widgets?: HomeWidget[] };
  return data.widgets ?? [];
}

export async function saveHomeWidgets(workspaceId: string, widgets: HomeWidget[]): Promise<HomeWidget[]> {
  const response = await authFetch(base(workspaceId), {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ widgets }),
  });
  if (!response.ok) throw new Error(await errorDetail(response, 'Could not save the widgets'));
  const data = (await response.json()) as { widgets?: HomeWidget[] };
  return data.widgets ?? [];
}
