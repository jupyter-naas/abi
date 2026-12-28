/**
 * Platform Settings › Language, the pure part (#2193): the rows of the table (one per text of
 * Nexus), what its columns are filtered by, and what an edit becomes when it is saved.
 *
 * An edit is what the administrator typed, kept by language and key. Saved, it goes over the
 * catalog's text; cleared, or typed back to it, the catalog's applies again (`text: null`).
 */
import type { CatalogMessages } from '@/i18n/messages';
import { compareMessages, tidyText, type MessageProblem } from '@/i18n/compare';
import { DEFAULT_LOCALE, type Language } from '@/i18n/config';
import { isBlank, type ColumnFilterState } from '@/lib/graph-query/filters';

/** Where the unsaved texts are kept while other pages are visited (`usePageState`). */
export const PLATFORM_LANGUAGE_DRAFT = { scope: 'platform', page: 'language' };

type Sections = CatalogMessages['settings']['platform']['language']['sections'];

/** A part of Nexus, named by the page: a namespace of the catalog, Settings by its level. */
export type SectionId = Exclude<keyof Sections, 'settings'> | `settings.${keyof Sections['settings']}`;

export function sectionOf(key: string): SectionId {
  const [namespace, level] = key.split('.');
  return (namespace === 'settings' ? `settings.${level}` : namespace) as SectionId;
}

/** A text in one language. */
export interface TextCell {
  /** The catalog's; null for a language without one, or a text it does not have. */
  original: string | null;
  /** What an administrator saved over it; null: nothing. */
  saved: string | null;
}

export interface TextRow {
  key: string;
  section: SectionId;
  /** The English of the catalog: what every translation is checked against. */
  english: string;
  cells: Record<string, TextCell>;
}

/** What the page read: each language's catalog (none for an added one) and its saved texts. */
export interface TextSources {
  languages: readonly Language[];
  catalogs: Readonly<Record<string, ReadonlyMap<string, string>>>;
  saved: Readonly<Record<string, Readonly<Record<string, string>>>>;
}

export function textRows({ languages, catalogs, saved }: TextSources): TextRow[] {
  return [...(catalogs[DEFAULT_LOCALE] ?? [])].map(([key, english]) => ({
    key,
    section: sectionOf(key),
    english,
    cells: Object.fromEntries(
      languages.map(({ code }) => [
        code,
        { original: catalogs[code]?.get(key) ?? null, saved: saved[code]?.[key] ?? null },
      ]),
    ),
  }));
}

/** The text Nexus shows for a cell when nothing is saved over it: the catalog's, else the English. */
export function fallbackText(row: TextRow, code: string): string {
  const english = row.cells[DEFAULT_LOCALE]?.saved ?? row.english;
  return row.cells[code]?.original ?? english;
}

/* ------------------------------------------------------------------------------- Edits */

/** What was typed and not saved, by `editId`. */
export type Edits = Readonly<Record<string, string>>;

export const editId = (code: string, key: string) => `${code}:${key}`;
const splitEditId = (id: string) => [id.slice(0, id.indexOf(':')), id.slice(id.indexOf(':') + 1)] as const;

export interface TextChange {
  language: string;
  key: string;
  text: string | null;
}

/** What saving an edit does; null: nothing (it is what is there already). */
export function changeOf(row: TextRow, code: string, typed: string): TextChange | null {
  const cell = row.cells[code];
  if (!cell) return null;
  const text = tidyText(typed, code);
  const next = text === '' || text === cell.original ? null : text;
  return next === cell.saved ? null : { language: code, key: row.key, text: next };
}

/** The edits that change something, and how many of them cannot be saved. */
export function pendingChanges(rows: ReadonlyMap<string, TextRow>, edits: Edits) {
  const changes: TextChange[] = [];
  let invalid = 0;
  for (const [id, typed] of Object.entries(edits)) {
    const [code, key] = splitEditId(id);
    const row = rows.get(key);
    const change = row && changeOf(row, code, typed);
    if (!change) continue;
    changes.push(change);
    if (textProblems(row, code, typed).length > 0) invalid += 1;
  }
  return { changes, invalid };
}

/** Why a text cannot be shown in place of the English message; empty when it can. */
export function textProblems(row: TextRow, code: string, typed: string): MessageProblem[] {
  const text = tidyText(typed, code);
  return text === '' ? [] : compareMessages(row.english, text, code);
}

/* ----------------------------------------------------------------------------- Filters */

/** Where a text of a language stands, as it is saved: what its column is filtered by. */
export const TEXT_STATUSES = ['original', 'edited', 'missing'] as const;
export type TextStatus = (typeof TEXT_STATUSES)[number];

/** `missing`: the language has no text of its own for the row, the English shows. Null when there
 *  is nothing to translate (the English is empty). */
export function textStatus(row: TextRow, code: string): TextStatus | null {
  const cell = row.cells[code];
  if (cell && cell.saved !== null) return 'edited';
  if (cell && cell.original !== null) return 'original';
  return row.english === '' ? null : 'missing';
}

/** The text a language has for a row; empty when it has none. */
export function ownText(row: TextRow, code: string): string {
  return row.cells[code]?.saved ?? row.cells[code]?.original ?? '';
}

export type ColumnFilters = Partial<Record<string, ColumnFilterState>>;

/** The search and the column filters in the page's address, so the reload after a save finds them. */
export function tableQuery(search: string, filters: ColumnFilters): string {
  const params = new URLSearchParams();
  if (search.trim()) params.set('q', search);
  const active = Object.entries(filters).filter(([, state]) => !isBlank(state));
  if (active.length > 0) params.set('filters', JSON.stringify(Object.fromEntries(active)));
  return params.toString();
}

export function readTableQuery(params: { get: (name: string) => string | null }): {
  search: string;
  filters: ColumnFilters;
} {
  let filters: unknown = null;
  try {
    filters = JSON.parse(params.get('filters') ?? 'null');
  } catch {
    // Not what this page wrote: no filter.
  }
  const valid = typeof filters === 'object' && filters !== null && !Array.isArray(filters);
  return { search: params.get('q') ?? '', filters: valid ? (filters as ColumnFilters) : {} };
}

/* ------------------------------------------------------------------------ A new language */

/** A code as it is written: `DE` → `de`, `pt_br` → `pt-BR`; null when it is not one. */
export function canonicalCode(typed: string): string | null {
  try {
    return Intl.getCanonicalLocales(typed.trim().replace(/_/g, '-'))[0] ?? null;
  } catch {
    return null;
  }
}

/** A language's own name, as the browser knows it: `de` → `Deutsch`; empty when it does not. */
export function ownName(code: string): string {
  try {
    const name = new Intl.DisplayNames([code], { type: 'language', fallback: 'none' }).of(code) ?? '';
    return name.charAt(0).toLocaleUpperCase(code) + name.slice(1);
  } catch {
    return '';
  }
}
