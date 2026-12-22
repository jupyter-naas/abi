/**
 * Platform Settings › Language, the pure part (#2193): the rows of the table (one per text of
 * Nexus), its filters, and what an edit becomes when it is saved.
 *
 * An edit is what the administrator typed, kept by language and key. Saved, it goes over the
 * catalog's text; cleared, or typed back to it, the catalog's applies again (`text: null`).
 */
import type { CatalogMessages } from '@/i18n/messages';
import { compareMessages, tidyText, type MessageProblem } from '@/i18n/compare';
import { DEFAULT_LOCALE, type Language } from '@/i18n/config';
import { matchesSearch } from '../lib/search';

/** Who opens the page and changes the texts (`POST /api/languages`, `PUT /api/languages/texts`). */
export const UPDATE_PLATFORM_LANGUAGES = 'nexus:UpdatePlatformLanguages';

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

/** The edits that change something, in the table's order, and those that cannot be saved. */
export function pendingChanges(rows: readonly TextRow[], codes: readonly string[], edits: Edits) {
  const changes: TextChange[] = [];
  let invalid = 0;
  if (Object.keys(edits).length === 0) return { changes, invalid };
  for (const row of rows) {
    for (const code of codes) {
      const typed = edits[editId(code, row.key)];
      const change = typed === undefined ? null : changeOf(row, code, typed);
      if (!change) continue;
      changes.push(change);
      if (textProblems(row, code, typed).length > 0) invalid += 1;
    }
  }
  return { changes, invalid };
}

/** Why a text cannot be shown in place of the English message; empty when it can. */
export function textProblems(row: TextRow, code: string, typed: string): MessageProblem[] {
  const text = tidyText(typed, code);
  return text === '' ? [] : compareMessages(row.english, text, code);
}

/* ----------------------------------------------------------------------------- Filters */

export const TEXT_STATUSES = ['all', 'missing', 'edited', 'changed'] as const;
export type TextStatus = (typeof TEXT_STATUSES)[number];

export interface TextFilters {
  search: string;
  section: SectionId | '';
  status: TextStatus;
}

/** The filters in the page's address, so the reload that follows a save finds them again. */
export function readFilters(params: { get: (name: string) => string | null }): TextFilters {
  const status = TEXT_STATUSES.find((value) => value === params.get('show')) ?? 'all';
  return {
    search: params.get('q') ?? '',
    section: (params.get('section') ?? '') as SectionId | '',
    status: status === 'changed' ? 'all' : status,
  };
}

export function filterQuery({ search, section, status }: TextFilters): string {
  const params = new URLSearchParams();
  if (search.trim()) params.set('q', search);
  if (section) params.set('section', section);
  if (status !== 'all' && status !== 'changed') params.set('show', status);
  return params.toString();
}

/** Whether a language has no text of its own for a row, as it is saved (the English shows). */
export function isMissing(row: TextRow, code: string): boolean {
  const cell = row.cells[code];
  return row.english !== '' && cell?.original === null && cell.saved === null;
}

/**
 * The rows the filters keep. "Not translated" and "Edited" read what is saved, so a row does not
 * leave the table while its text is typed; "Unsaved changes" reads the edits.
 */
export function filterRows(
  rows: readonly TextRow[],
  codes: readonly string[],
  { search, section, status }: TextFilters,
  edits: Edits,
): TextRow[] {
  return rows.filter((row) => {
    if (section && row.section !== section) return false;
    if (status === 'missing' && !codes.some((code) => isMissing(row, code))) return false;
    if (status === 'edited' && !codes.some((code) => row.cells[code]?.saved !== null)) return false;
    if (status === 'changed' && !codes.some((code) => editId(code, row.key) in edits)) return false;
    if (!search.trim()) return true;
    const texts = codes.flatMap((code) => [row.cells[code]?.original ?? '', row.cells[code]?.saved ?? '']);
    return matchesSearch([row.key, ...texts], search);
  });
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
