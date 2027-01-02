import { createFormatter, type useFormatter } from 'next-intl';
import { registeredLocale } from './registry';
import { baseLocale } from './resolve';

/**
 * Dates, times, relative times, numbers and sizes in the page's language (D6). Never
 * `toLocaleString('en-US')` or the browser's locale (a French browser showed French dates inside an
 * English interface).
 *
 * In a component, `const format = useFormatter()` (next-intl); on the server, `await getFormatter()`.
 * Code outside components takes the formatter as an argument (testable, the component passes its
 * own), or, when nothing can pass one (a store), calls `formatter()`.
 *
 *   const format = useFormatter();
 *   format.dateTime(date, { dateStyle: 'medium' });   // 21 déc. 2026
 *   format.number(0.42, { style: 'percent' });         // 42 %
 *   relativeTime(format, row.updated_at);              // il y a 3 minutes
 *   fileSize(format, 1_250_000);                       // 1,3 Mo
 */
export type Formatter = ReturnType<typeof useFormatter>;

/** A date the API sends: ISO, with or without its `Z` (naive timestamps are UTC). */
export function parseDate(value: string | number | Date | null | undefined): Date | null {
  if (value == null || value === '') return null;
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;
  if (typeof value === 'number') return new Date(value);
  const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(value) || !value.includes('T') ? value : `${value}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** "3 minutes ago", "il y a 3 minutes", "yesterday": the unit follows the distance. */
export function relativeTime(
  format: Formatter,
  value: string | number | Date | null | undefined,
  now: number | Date = Date.now(),
): string {
  const date = parseDate(value);
  if (!date) return '';
  return format.relativeTime(date, { now: typeof now === 'number' ? new Date(now) : now });
}

/** "Dec 21", "21 déc.": a short day of the year. */
export function shortDate(format: Formatter, value: string | number | Date | null | undefined): string {
  const date = parseDate(value);
  return date ? format.dateTime(date, { month: 'short', day: 'numeric' }) : '';
}

/** "Dec 21, 2026", "21 déc. 2026". */
export function mediumDate(format: Formatter, value: string | number | Date | null | undefined): string {
  const date = parseDate(value);
  return date ? format.dateTime(date, { dateStyle: 'medium' }) : '';
}

/** "Dec 21, 2026, 3:04 PM", "21 déc. 2026, 15:04". */
export function dateTime(format: Formatter, value: string | number | Date | null | undefined): string {
  const date = parseDate(value);
  return date ? format.dateTime(date, { dateStyle: 'medium', timeStyle: 'short' }) : '';
}

/**
 * "2026-12-21 15:04": ISO 8601 to the minute, the same in every language, in the reader's time zone.
 * Inside right-to-left text it needs `<Ltr>`, or the time is drawn before the date.
 */
export function isoDateTime(value: string | number | Date | null | undefined): string {
  const date = parseDate(value);
  if (!date) return '';
  const two = (n: number) => String(n).padStart(2, '0');
  const day = `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
  return `${day} ${two(date.getHours())}:${two(date.getMinutes())}`;
}

const SIZE_UNITS = ['byte', 'kilobyte', 'megabyte', 'gigabyte', 'terabyte'] as const;

/** "1.3 MB", "1,3 Mo": a size in bytes, in the largest unit under 1,000 (decimal, as the API counts). */
export function fileSize(format: Formatter, bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes)) return '';
  let value = Math.max(0, bytes);
  let unit = 0;
  while (value >= 1000 && unit < SIZE_UNITS.length - 1) {
    value /= 1000;
    unit += 1;
  }
  return format.number(value, {
    style: 'unit',
    unit: SIZE_UNITS[unit],
    unitDisplay: 'short',
    maximumFractionDigits: unit === 0 ? 0 : 1,
  });
}

/** "350 ms", "1.2 s", "3 min", "2 h": a duration in milliseconds, in one unit. */
export function duration(format: Formatter, ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms)) return '';
  const unit = (value: number, name: string, digits = 0) =>
    format.number(value, { style: 'unit', unit: name, unitDisplay: 'narrow', maximumFractionDigits: digits });
  if (ms < 1000) return unit(Math.round(ms), 'millisecond');
  if (ms < 60_000) return unit(ms / 1000, 'second', ms < 10_000 ? 1 : 0);
  if (ms < 3_600_000) return unit(Math.round(ms / 60_000), 'minute');
  return unit(ms / 3_600_000, 'hour', ms < 36_000_000 ? 1 : 0);
}

const formatters = new Map<string, Formatter>();

/**
 * The page's formatter, for code no component can pass one to (a store, a module-level helper).
 * In the browser, the language of the page; on the server, English.
 */
export function formatter(locale: string = registeredLocale()): Formatter {
  const base = baseLocale(locale);
  let format = formatters.get(base);
  if (!format) {
    format = createFormatter({
      locale: base,
      timeZone: typeof window !== 'undefined' ? Intl.DateTimeFormat().resolvedOptions().timeZone : 'UTC',
    }) as Formatter;
    formatters.set(base, format);
  }
  return format;
}
