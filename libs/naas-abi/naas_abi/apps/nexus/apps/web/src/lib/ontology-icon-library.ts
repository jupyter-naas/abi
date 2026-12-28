import type { KeyboardEvent } from 'react';
import { ONTOLOGY_TOPIC_GLYPHS } from './ontology-topic-glyphs';
import { ICON_LIBRARY_PATH } from './ontology-icon-library-version';
import type { OntologyTopicSubject } from './ontology-topic-icon';
import { inlineStep } from '@/i18n/bidi';
import { msg, UserError } from '@/i18n/message';

export const ICON_PREFIX = 'material-symbols-light:';
export const SUGGESTED_ICONS = Object.keys(ONTOLOGY_TOPIC_GLYPHS);
export type IconTarget = { kind: string; resource_id: string };
export function iconTarget(subject: OntologyTopicSubject): IconTarget | null {
  if (subject.id && subject.type) return { kind: subject.type, resource_id: subject.id };
  return subject.path ? { kind: 'file', resource_id: subject.path } : null;
}
export const iconTargetKey = (target: IconTarget) => JSON.stringify([target.kind, target.resource_id]);
export const iconLabel = (name: string) => name.replaceAll('-', ' ');
export function searchIconNames(names: string[], query: string) {
  const words = query.toLowerCase().trim().split(/[\s_-]+/).filter(Boolean);
  return words.length ? names.filter(name => words.every(word => name.includes(word))) : names;
}
export function validIconPaths(value: unknown): value is string[] {
  return Array.isArray(value) && value.length > 0 && value.length <= 64 && value.every(path =>
    typeof path === 'string' && path.length <= 60000 && /^[MmLlHhVvCcSsQqTtAaZz0-9eE+.,\s-]+$/.test(path));
}
/** Under the trigger, from its start: its left edge left to right, its right edge right to left (#2241). */
export function pickerPosition(rect: { left: number; right: number; bottom: number }, viewport: { width: number; height: number }, rtl = false) {
  const width = Math.min(360, Math.max(0, viewport.width - 24));
  const maxHeight = Math.min(480, Math.max(0, viewport.height - 24));
  const start = rtl ? rect.right - width : rect.left;
  return { width, maxHeight, left: Math.max(12, Math.min(start, viewport.width - width - 12)),
    top: Math.max(12, Math.min(rect.bottom + 8, viewport.height - maxHeight - 12)) };
}

/** The arrow keys, Home and End in a picker's grid of icons (eight to a row). */
export function moveInIconGrid(event: KeyboardEvent<HTMLElement>) {
  const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('button:not(:disabled)'));
  const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
  if (index < 0) return;
  const step = inlineStep(event.key, event.currentTarget);
  const next = step ? index + step : { ArrowDown: index + 8, ArrowUp: index - 8, Home: 0, End: buttons.length - 1 }[event.key];
  if (next === undefined) return;
  event.preventDefault(); event.stopPropagation(); buttons[Math.max(0, Math.min(buttons.length - 1, next))]?.focus();
}

type Catalog = { names: string[]; chunkSize: number; index: Map<string, number> };
let catalogPromise: Promise<Catalog> | null = null;
const paths = new Map<string, readonly string[]>(Object.entries(ONTOLOGY_TOPIC_GLYPHS));
const batches = new Map<number, Promise<void>>();
export const cachedIconPaths = (name: string) => paths.get(name);
export function loadIconCatalog(): Promise<Catalog> {
  if (!catalogPromise) catalogPromise = (async () => {
    const response = await fetch(`${ICON_LIBRARY_PATH}/index.json`);
    if (!response.ok) throw new UserError(msg('ontology.iconLibrary.loadFailed'));
    const data: { names?: unknown; chunkSize?: unknown } = await response.json();
    if (!Array.isArray(data.names) || data.names.length > 50000 || data.names.some(name => typeof name !== 'string' || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(name)) || data.chunkSize !== 128) throw new UserError(msg('ontology.iconLibrary.invalidLibrary'));
    const names = data.names as string[];
    return { names, chunkSize: 128, index: new Map(names.map((name, index) => [name, Math.floor(index / 128)])) };
  })().catch(error => { catalogPromise = null; throw error; });
  return catalogPromise;
}
export async function loadIconPaths(names: string[]) {
  const missing = [...new Set(names)].filter(name => !paths.has(name));
  if (!missing.length) return;
  const catalog = await loadIconCatalog();
  if (missing.some(name => !catalog.index.has(name))) throw new UserError(msg('ontology.iconLibrary.iconUnavailable'));
  const ids = [...new Set(missing.map(name => catalog.index.get(name)!))];
  await Promise.all(ids.map(id => {
    let pending = batches.get(id);
    if (!pending) {
      pending = (async () => {
        const response = await fetch(`${ICON_LIBRARY_PATH}/${id}.json`);
        if (!response.ok) throw new UserError(msg('ontology.iconLibrary.iconsLoadFailed'));
        const data: unknown = await response.json();
        if (!data || typeof data !== 'object' || Array.isArray(data)) throw new UserError(msg('ontology.iconLibrary.invalidIcons'));
        const expected = catalog.names.slice(id * catalog.chunkSize, (id + 1) * catalog.chunkSize);
        for (const name of expected) if (!validIconPaths((data as Record<string, unknown>)[name])) throw new UserError(msg('ontology.iconLibrary.invalidIcons'));
        for (const name of expected) paths.set(name, (data as Record<string, string[]>)[name]);
      })().catch(error => { batches.delete(id); throw error; });
      batches.set(id, pending);
    }
    return pending;
  }));
}
