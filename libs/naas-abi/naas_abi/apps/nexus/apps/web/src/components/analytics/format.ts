import { relativeTime, type Formatter } from '@/i18n/format';
import type { AnalyticsGranularity } from './types';

/**
 * Analytics' figures in the page's language: every helper takes the page's formatter
 * (`useFormatter()`), so a French page reads "1 h 5 min" and "19 nov., 14:05".
 */

const unit = (format: Formatter, value: number, name: string) =>
  format.number(value, { style: 'unit', unit: name, unitDisplay: 'narrow' });

/** "1h 5m", "5m 9s", "9s" (in the page's units); an em dash without a duration. */
export function formatDuration(format: Formatter, seconds: number): string {
  if (!seconds || seconds < 0) return '—';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.round(seconds % 60);
  if (h > 0) return `${unit(format, h, 'hour')} ${unit(format, m, 'minute')}`;
  if (m > 0) return `${unit(format, m, 'minute')} ${unit(format, s, 'second')}`;
  return unit(format, s, 'second');
}

/** "3 minutes ago"; an em dash for an unreadable date. */
export function formatRelative(format: Formatter, iso: string, now: number = Date.now()): string {
  const at = new Date(iso).getTime();
  if (Number.isNaN(at)) return '—';
  return relativeTime(format, Math.min(at, now), now);
}

/** A valid IANA timezone, or undefined (the browser's) when the name is unknown here. */
export function safeTimeZone(timeZone: string | null | undefined): string | undefined {
  if (!timeZone) return undefined;
  try {
    new Intl.DateTimeFormat(undefined, { timeZone });
    return timeZone;
  } catch {
    return undefined;
  }
}

/** A timestamp as "Nov 19, 14:05", in the organization's timezone. */
export function formatDateTime(format: Formatter, iso: string, timeZone?: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return format.dateTime(d, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: safeTimeZone(timeZone),
  });
}

/** A timestamp's time of day ("14:05:09"), in the organization's timezone. */
export function formatTime(format: Formatter, iso: string, timeZone?: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return format.dateTime(d, {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    timeZone: safeTimeZone(timeZone),
  });
}

/** "950", "1.2K", "3.4M": a count, compact from a thousand. */
export function formatNumber(format: Formatter, n: number): string {
  return format.number(n, { notation: 'compact', maximumFractionDigits: 1 });
}

/**
 * A time-series bucket's label. Buckets are already local to the organization's timezone
 * (`YYYY-MM-DDTHH` hourly, `YYYY-MM-DD` daily), so they are read as wall-clock values and
 * never shifted to the browser's timezone. `full` is the tooltip's longer form.
 */
export function formatBucket(format: Formatter, bucket: string, granularity: AnalyticsGranularity, full = false): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}))?/.exec(bucket);
  if (!match) return bucket;
  const [, y, mo, d, h] = match;
  const hour = h === undefined ? null : Number(h);
  const day = new Date(Date.UTC(Number(y), Number(mo) - 1, Number(d), hour ?? 0));
  if (granularity === 'hour' && hour !== null) {
    return format.dateTime(
      day,
      full
        ? { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'UTC' }
        : { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' },
    );
  }
  return format.dateTime(
    day,
    full
      ? { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' }
      : { month: 'short', day: 'numeric', timeZone: 'UTC' },
  );
}

/** A row's workspace, with its organization where the scope has several (the platform). */
export function workspaceLabel(row: { workspace_name?: string | null; organization_name?: string | null }): string {
  return [row.workspace_name, row.organization_name].filter(Boolean).join(' · ') || '—';
}
