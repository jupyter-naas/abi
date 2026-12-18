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

/** Move the widget `id` to the place of `targetId` (drag and drop), or by `offset` (keys). */
export function moveWidget(widgets: HomeWidget[], id: string, to: { targetId: string } | { offset: number }) {
  const from = widgets.findIndex((widget) => widget.id === id);
  if (from < 0) return widgets;
  const index = 'targetId' in to ? widgets.findIndex((widget) => widget.id === to.targetId) : from + to.offset;
  if (index < 0 || index >= widgets.length || index === from) return widgets;
  const next = [...widgets];
  const [moved] = next.splice(from, 1);
  next.splice(index, 0, moved);
  return next;
}

/** How many rows a list widget shows at each size. */
export function widgetRows(size: HomeWidgetSize): number {
  return size === 'large' ? 8 : 3;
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
