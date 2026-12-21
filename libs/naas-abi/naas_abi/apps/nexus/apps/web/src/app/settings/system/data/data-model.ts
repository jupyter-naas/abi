/** Pure helpers for the data explorer (no React, no fetch). */
import { formatter } from '@/i18n/format';
import { msg, type Text } from '@/i18n/message';
import type { ResourceEntry } from './data-types';

export interface Crumb {
  id: string;
  label: string;
}

/** The service's root: the page names it (its label), never this crumb. */
export const ROOT_CRUMB: Crumb = { id: '', label: '' };

/**
 * The path after opening ``next`` from where ``path`` ends. Ids are opaque (a graph
 * IRI, ``owner/repo/dir``), so crumbs record the containers opened rather than
 * splitting ids; opening a crumb already on the path cuts back to it.
 */
export function openOnPath(path: Crumb[], next: Crumb): Crumb[] {
  const at = path.findIndex((c) => c.id === next.id);
  if (at >= 0) return path.slice(0, at + 1);
  return [...path, next];
}

export function childId(parent: string, name: string): string {
  const clean = name.trim().replace(/^\/+/, '');
  return parent ? `${parent}/${clean}` : clean;
}

/** Destructive changes go through only when the id is typed back exactly. */
export function confirmed(typed: string, id: string): boolean {
  return id !== '' && typed === id;
}

/** Next page appended, without duplicates if the listing moved underneath. */
export function appendPage(current: ResourceEntry[], next: ResourceEntry[]): ResourceEntry[] {
  const seen = new Set(current.map((e) => e.id));
  return [...current, ...next.filter((e) => !seen.has(e.id))];
}

/** Case-insensitive match on name, id and summary (client-side search). */
export function filterEntries(entries: ResourceEntry[], text: string): ResourceEntry[] {
  const needle = text.trim().toLowerCase();
  if (!needle) return entries;
  return entries.filter(
    (e) =>
      e.name.toLowerCase().includes(needle) ||
      e.id.toLowerCase().includes(needle) ||
      (e.attributes.summary ?? '').toLowerCase().includes(needle),
  );
}

const BYTE_UNITS = ['kilobyte', 'megabyte', 'gigabyte', 'terabyte'] as const;

/** "1.5 kB", "1,5 ko": a size in bytes, in binary steps, in the page's language. */
export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return '';
  const format = formatter();
  if (bytes < 1024) return format.number(bytes, { style: 'unit', unit: 'byte', unitDisplay: 'short' });
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < BYTE_UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return format.number(value >= 10 ? Math.round(value) : Math.round(value * 10) / 10, {
    style: 'unit',
    unit: BYTE_UNITS[unit],
    unitDisplay: 'short',
    maximumFractionDigits: 1,
  });
}

/** A count in the page's language ("1,234", "1 234"). */
export function formatCount(value: number): string {
  return formatter().number(value);
}

/**
 * "3 files": a count and an English noun. Kept for System pages that still glue English nouns
 * (the System fork of #2154 moves them to ICU plurals); the data browsers use the catalog.
 */
export function plural(count: number, one: string, many: string): string {
  return `${formatCount(count)} ${count === 1 ? one : many}`;
}

/** "just now", "5 minutes ago", "in 3 hours", "yesterday", then a short date, in the page's language. */
export function relativeTime(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return '';
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return iso;
  const format = formatter();
  const date = new Date(at);
  const abs = Math.abs(at - now) / 1000;
  const future = at > now;
  const options = { now: new Date(now) };
  if (abs < 45) return format.relativeTime(date, { ...options, unit: 'second' });
  if (abs < 3600) return format.relativeTime(date, { ...options, unit: 'minute' });
  if (abs < 86_400) return format.relativeTime(date, { ...options, unit: 'hour' });
  if (abs < 7 * 86_400 && (future || abs >= 86_400)) return format.relativeTime(date, { ...options, unit: 'day' });
  const sameYear = date.getFullYear() === new Date(now).getFullYear();
  return format.dateTime(date, { month: 'short', day: 'numeric', ...(sameYear ? {} : { year: 'numeric' }) });
}

/** ``timeZone``: an IANA name (an organization's); the browser's when left out. In the page's language. */
export function absoluteTime(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return '';
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return iso;
  return formatter().dateTime(new Date(at), {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    ...(timeZone ? { timeZone } : {}),
  });
}

/** Seconds as "45 s", "12 min", "3 h 5 min", "2 d". */
export const TTL_UNITS = { seconds: 1, minutes: 60, hours: 3600, days: 86400 } as const;
export type TtlUnit = keyof typeof TTL_UNITS;

/** An expiry typed as an amount and a unit: ``undefined`` when empty (no
 * expiry), ``null`` when not a positive whole number, else seconds. */
export function ttlSeconds(amount: string, unit: TtlUnit): number | null | undefined {
  const text = amount.trim();
  if (!text) return undefined;
  if (!/^\d+$/.test(text) || Number(text) <= 0) return null;
  return Number(text) * TTL_UNITS[unit];
}

export function formatDuration(seconds: number): string {
  const format = formatter();
  const unit = (value: number, name: string) => format.number(value, { style: 'unit', unit: name, unitDisplay: 'short' });
  if (seconds < 60) return unit(Math.max(0, Math.round(seconds)), 'second');
  if (seconds < 3600) return unit(Math.round(seconds / 60), 'minute');
  if (seconds < 86_400) {
    const h = Math.floor(seconds / 3600);
    const m = Math.round((seconds % 3600) / 60);
    return m ? `${unit(h, 'hour')} ${unit(m, 'minute')}` : unit(h, 'hour');
  }
  return unit(Math.round(seconds / 86_400), 'day');
}

/** The parsed value when ``text`` is a JSON object or array, else ``undefined``. */
export function parseJson(text: string | null | undefined): unknown {
  if (!text) return undefined;
  const trimmed = text.trim();
  if (!(trimmed.startsWith('{') || trimmed.startsWith('['))) return undefined;
  try {
    return JSON.parse(trimmed);
  } catch {
    return undefined;
  }
}

const LANGUAGES: Record<string, string> = {
  json: 'json',
  jsonl: 'json',
  ttl: 'turtle',
  turtle: 'turtle',
  nt: 'turtle',
  csv: 'plaintext',
  tsv: 'plaintext',
  md: 'markdown',
  markdown: 'markdown',
  yaml: 'yaml',
  yml: 'yaml',
  py: 'python',
  ts: 'typescript',
  tsx: 'typescript',
  js: 'javascript',
  jsx: 'javascript',
  mjs: 'javascript',
  html: 'html',
  htm: 'html',
  css: 'css',
  xml: 'xml',
  svg: 'xml',
  sql: 'sql',
  sh: 'shell',
  bash: 'shell',
  toml: 'ini',
  ini: 'ini',
  go: 'go',
  rs: 'rust',
  java: 'java',
  dockerfile: 'dockerfile',
};

/** A Monaco language id from a file name, a media type or the text itself. */
export function detectLanguage(name: string, mediaType?: string, text?: string | null): string {
  const lower = name.toLowerCase();
  const base = lower.split('/').pop() ?? lower;
  if (base === 'dockerfile') return 'dockerfile';
  const ext = base.includes('.') ? base.split('.').pop() ?? '' : '';
  if (ext && LANGUAGES[ext]) return LANGUAGES[ext];
  if (mediaType) {
    if (mediaType.includes('json')) return 'json';
    if (mediaType.includes('html')) return 'html';
    if (mediaType.includes('xml')) return 'xml';
    if (mediaType.includes('yaml')) return 'yaml';
    if (mediaType.includes('markdown')) return 'markdown';
  }
  if (parseJson(text) !== undefined) return 'json';
  return 'plaintext';
}

export function isImage(name: string, mediaType?: string): boolean {
  if (mediaType?.startsWith('image/')) return true;
  return /\.(png|jpe?g|gif|webp|svg|avif|bmp|ico)$/i.test(name);
}

const WELL_KNOWN_PREFIXES: Record<string, string> = {
  rdf: 'http://www.w3.org/1999/02/22-rdf-syntax-ns#',
  rdfs: 'http://www.w3.org/2000/01/rdf-schema#',
  owl: 'http://www.w3.org/2002/07/owl#',
  xsd: 'http://www.w3.org/2001/XMLSchema#',
  skos: 'http://www.w3.org/2004/02/skos/core#',
  dcterms: 'http://purl.org/dc/terms/',
  foaf: 'http://xmlns.com/foaf/0.1/',
  bfo: 'http://purl.obolibrary.org/obo/BFO_',
  cco: 'https://www.commoncoreontologies.org/',
  abi: 'http://ontology.naas.ai/abi/',
};

/** ``prefix:local`` for an IRI when a prefix matches, else the IRI unchanged. */
export function compactIri(iri: string, prefixes: Record<string, string> = {}): string {
  const all = { ...WELL_KNOWN_PREFIXES, ...prefixes };
  let best: [string, string] | null = null;
  for (const [prefix, namespace] of Object.entries(all)) {
    if (namespace && iri.startsWith(namespace) && (!best || namespace.length > best[1].length)) {
      best = [prefix, namespace];
    }
  }
  return best ? `${best[0]}:${iri.slice(best[1].length)}` : iri;
}

/** The last meaningful segment of an IRI or path, for compact labels. */
export function tail(value: string): string {
  const trimmed = value.replace(/[/#]+$/, '');
  const cut = Math.max(trimmed.lastIndexOf('/'), trimmed.lastIndexOf('#'), trimmed.lastIndexOf(':'));
  return cut >= 0 && cut < trimmed.length - 1 ? trimmed.slice(cut + 1) : trimmed;
}

export function initials(name: string): string {
  const parts = name.replace(/[@._-]+/g, ' ').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return '?';
  return (parts[0][0] + (parts[1]?.[0] ?? '')).toUpperCase();
}

/**
 * Where the explorer is in its service, as query parameters (deep links survive a
 * refresh). The service is the page's; a ``service`` parameter left by an old link goes.
 */
export interface Location {
  path: Crumb[];
  item: string | null;
}

export function encodeLocation(location: Location, params: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(params.toString());
  for (const key of ['service', 'in', 'item']) next.delete(key);
  const inner = location.path.slice(1);
  if (inner.length) next.set('in', JSON.stringify(inner.map((c) => [c.id, c.label])));
  if (location.item) next.set('item', location.item);
  return next;
}

export function decodeLocation(params: URLSearchParams): Location {
  let path: Crumb[] = [ROOT_CRUMB];
  const raw = params.get('in');
  if (raw) {
    try {
      const pairs = JSON.parse(raw) as unknown;
      if (Array.isArray(pairs)) {
        path = [
          ROOT_CRUMB,
          ...pairs
            .filter((p): p is [string, string] => Array.isArray(p) && typeof p[0] === 'string')
            .map(([id, label]) => ({ id, label: typeof label === 'string' ? label : tail(id) })),
        ];
      }
    } catch {
      path = [ROOT_CRUMB];
    }
  }
  return { path, item: params.get('item') };
}

/** "Today", "Yesterday", or a short date: day separators in log lists. */
export function dayLabel(iso: string | null | undefined, now: number = Date.now()): Text {
  const unknown = msg('settings.platform.system.data.model.unknownTime');
  if (!iso) return unknown;
  const at = new Date(Date.parse(iso));
  if (Number.isNaN(at.getTime())) return unknown;
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const diff = Math.round((day(new Date(now)) - day(at)) / 86_400_000);
  if (diff === 0) return msg('common.today');
  if (diff === 1) return msg('common.yesterday');
  return formatter().dateTime(at, {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    ...(at.getFullYear() === new Date(now).getFullYear() ? {} : { year: 'numeric' }),
  });
}
