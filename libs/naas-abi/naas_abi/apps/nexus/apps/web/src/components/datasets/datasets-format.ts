/**
 * How Datasets writes its figures, dates and card lines, in the page's language: counts and
 * sizes through next-intl's formatter, words from the `datasets.format` messages. Pure functions
 * over a `DatasetsFormat` (testable with the English catalog); components take one from
 * `useDatasetsFormat()`.
 */
import { useMemo } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import type { Formatter } from '@/i18n/format';
import { namespaceAbout, sumKnown } from './datasets-model';
import type { DatasetInfo, DatasetsFilters } from './datasets-types';

export type DatasetsFormatT = ReturnType<typeof useTranslations<'datasets.format'>>;

export interface DatasetsFormat {
  format: Formatter;
  t: DatasetsFormatT;
}

/** The formatter and the words of the page. */
export function useDatasetsFormat(): DatasetsFormat {
  const format = useFormatter();
  const t = useTranslations('datasets.format');
  return useMemo(() => ({ format, t }), [format, t]);
}

/** A known count, or null for null, undefined, NaN or a negative. */
function known(value: number | null | undefined): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

const UNKNOWN = '—';

/** "12,480" / "12 480", or "—" when unknown. */
export function formatRows({ format }: DatasetsFormat, value: number | null | undefined): string {
  const k = known(value);
  return k === null ? UNKNOWN : format.number(k);
}

/** Bytes in decimal megabytes, one decimal: "184.2 MB" / "184,2 Mo"; "—" when unknown. */
export function formatMo({ format }: DatasetsFormat, bytes: number | null | undefined): string {
  const k = known(bytes);
  if (k === null) return UNKNOWN;
  return format.number(k / 1_000_000, {
    style: 'unit',
    unit: 'megabyte',
    unitDisplay: 'short',
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });
}

function validDate(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  return Number.isNaN(at) ? null : at;
}

/** A date format in `timeZone` (the organization's), the browser's when that zone is unknown. */
function inZone(timeZone: string | undefined): { timeZone?: string } {
  if (!timeZone) return {};
  try {
    new Intl.DateTimeFormat(undefined, { timeZone });
    return { timeZone };
  } catch {
    return {};
  }
}

/**
 * "just now", "5 min. ago", "3 hr. ago", "2 days ago", then the date (in `timeZone`, the
 * organization's: the browser's when undefined); "—" when unknown.
 */
export function formatUpdated(
  { format, t }: DatasetsFormat,
  iso: string | null | undefined,
  now: number = Date.now(),
  timeZone?: string,
): string {
  const at = validDate(iso);
  if (at === null) return UNKNOWN;
  const minutes = Math.floor((now - at) / 60_000);
  if (minutes < 1) return t('justNow');
  const relative = (unit: Intl.RelativeTimeFormatUnit) => format.relativeTime(at, { now, unit, style: 'short' });
  if (minutes < 60) return relative('minute');
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return relative('hour');
  const days = Math.floor(hours / 24);
  if (days < 7) return relative('day');
  return format.dateTime(at, { day: 'numeric', month: 'short', year: 'numeric', ...inZone(timeZone) });
}

/** "1 Dec 2026, 14:05" in `timeZone` (the organization's; the browser's when undefined); "" when unknown. */
export function formatAbsolute({ format }: DatasetsFormat, iso: string | null | undefined, timeZone?: string): string {
  const at = validDate(iso);
  if (at === null) return '';
  return format.dateTime(at, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    ...inZone(timeZone),
  });
}

/** "3 tables · 12,480 rows" (a namespace card's subtitle); rows unknown: "3 tables". */
export function namespaceSubtitle({ t }: DatasetsFormat, tables: DatasetInfo[]): string {
  const rows = sumKnown(tables.map((table) => table.rows)).total;
  const count = t('tables', { count: tables.length });
  return rows === null ? count : `${count} · ${t('rows', { count: rows })}`;
}

/** A namespace's description: the deployment's, else its tables and rows. */
export function namespaceDescription(text: DatasetsFormat, tables: DatasetInfo[]): string {
  return namespaceAbout(tables).description ?? namespaceSubtitle(text, tables);
}

/**
 * "12,480 rows · 6 cols · updated 2 hr. ago" (a table card's subtitle); what is unknown is left
 * out ("6 cols"). An old change reads as its date, in `timeZone` (the organization's).
 */
export function tableSubtitle(text: DatasetsFormat, table: DatasetInfo, now: number = Date.now(), timeZone?: string): string {
  const { t } = text;
  const parts: string[] = [];
  const rows = known(table.rows);
  if (rows !== null) parts.push(t('rows', { count: rows }));
  parts.push(t('columns', { count: table.columns.length }));
  const updated = formatUpdated(text, table.updated_at, now, timeZone);
  if (updated !== UNKNOWN) parts.push(t('updated', { when: updated }));
  return parts.join(' · ');
}

/** The active filters in words, e.g. ["2 namespaces", "'invoice'"]; empty when none is. */
export function filterParts({ t }: DatasetsFormat, filters: DatasetsFilters): string[] {
  const parts: string[] = [];
  if (filters.namespaces.length === 1) parts.push(filters.namespaces[0]);
  else if (filters.namespaces.length > 1) parts.push(t('namespaces', { count: filters.namespaces.length }));
  const query = filters.query.trim();
  if (query) parts.push(t('quoted', { query }));
  return parts;
}

/** A namespace card's chips: the first `max` table names and "+N more". */
export function tableChips({ t }: DatasetsFormat, names: string[], max = 6): { names: string[]; more: string | null } {
  if (names.length <= max) return { names, more: null };
  return { names: names.slice(0, max), more: t('moreChips', { count: names.length - max }) };
}
