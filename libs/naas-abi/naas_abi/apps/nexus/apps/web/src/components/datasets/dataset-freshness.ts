/**
 * Is a table fresh? Its last change against the schedule of the module that publishes it:
 * **stale** when the change is older than 2 × the shortest schedule interval among the
 * module's scheduled jobs (#1687). No schedule, or no last change: unknown (no badge).
 *
 * The intervals come from the Orchestrations triggers: an `every` is a Go duration ("1h30m");
 * a cron (6 fields, seconds first, as the engine's; 5 fields read as minute-first; or an
 * alias such as "@daily") is the longest gap among its next occurrences, so a weekday cron's
 * weekend does not make its tables stale on Monday morning. The occurrences are computed in
 * UTC: a gap only differs from the trigger's own timezone across a DST change.
 */
import type { DatasetInfo } from './datasets-types';
import type { Formatter } from '@/i18n/format';
import { msg, type Message } from '@/i18n/message';

export type Freshness = 'fresh' | 'stale' | 'unknown';

/** A trigger as Orchestrations lists it (`JobTrigger`): only what an interval needs. */
export interface ScheduleTrigger {
  kind: string;
  spec: string;
}

// --- Go durations ("10m", "1h30m", "90s") --------------------------------------------------

const DURATION = /^(?:\d+(?:\.\d+)?(?:ns|us|µs|ms|s|m|h))+$/;
const DURATION_PART = /(\d+(?:\.\d+)?)(ns|us|µs|ms|s|m|h)/g;
const UNIT_MS: Record<string, number> = { ns: 1e-6, us: 1e-3, µs: 1e-3, ms: 1, s: 1000, m: 60_000, h: 3_600_000 };

/** A Go duration in milliseconds; null when it is not one (or is zero). */
export function parseGoDuration(spec: string): number | null {
  const text = (spec ?? '').trim();
  if (!DURATION.test(text)) return null;
  let total = 0;
  for (const [, value, unit] of text.matchAll(DURATION_PART)) total += Number(value) * UNIT_MS[unit];
  return total > 0 ? total : null;
}

// --- Cron ------------------------------------------------------------------------------------

const ALIASES: Record<string, string> = {
  '@yearly': '0 0 0 1 1 *',
  '@annually': '0 0 0 1 1 *',
  '@monthly': '0 0 0 1 * *',
  '@weekly': '0 0 0 * * 0',
  '@daily': '0 0 0 * * *',
  '@midnight': '0 0 0 * * *',
  '@hourly': '0 0 * * * *',
};

const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
const DAYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'];

// (low, high, names) per field: second minute hour day-of-month month day-of-week.
const FIELDS: [number, number, string[] | null][] = [
  [0, 59, null],
  [0, 59, null],
  [0, 23, null],
  [1, 31, null],
  [1, 12, MONTHS],
  [0, 7, DAYS],
];

interface CronField {
  values: number[];
  restricted: boolean;
}

function fieldValue(token: string, low: number, names: string[] | null): number {
  const lower = token.toLowerCase();
  if (names && names.includes(lower)) return names.indexOf(lower) + (names === MONTHS ? low : 0);
  if (!/^\d+$/.test(token)) throw new Error(token);
  return Number(token);
}

function parseField(text: string, low: number, high: number, names: string[] | null): CronField {
  if (text === '*' || text === '?') return { values: range(low, high, 1), restricted: false };
  const values = new Set<number>();
  for (const part of text.split(',')) {
    const [base, stepText] = part.split('/');
    if (stepText !== undefined && !/^[1-9]\d*$/.test(stepText)) throw new Error(part);
    const step = stepText ? Number(stepText) : 1;
    let start: number;
    let end: number;
    if (base === '*' || base === '?') [start, end] = [low, high];
    else if (base.includes('-')) {
      const [first, last] = base.split('-');
      [start, end] = [fieldValue(first, low, names), fieldValue(last, low, names)];
    } else {
      start = fieldValue(base, low, names);
      end = stepText ? high : start;
    }
    if (start < low || end > high || start > end) throw new Error(part);
    for (const value of range(start, end, step)) values.add(value);
  }
  return { values: [...values].sort((a, b) => a - b), restricted: true };
}

function range(start: number, end: number, step: number): number[] {
  const out: number[] = [];
  for (let value = start; value <= end; value += step) out.push(value);
  return out;
}

/** The six fields of a cron (seconds first), or null when it is not one. */
function parseCron(spec: string): CronField[] | null {
  const trimmed = (spec ?? '').trim();
  const text = ALIASES[trimmed.toLowerCase()] ?? trimmed;
  if (text.startsWith('@')) return null;
  let parts = text.split(/\s+/).filter(Boolean);
  if (parts.length === 5) parts = ['0', ...parts];
  if (parts.length !== 6) return null;
  try {
    const fields = parts.map((part, i) => parseField(part, ...FIELDS[i]));
    // 7 is Sunday too.
    fields[5] = { ...fields[5], values: [...new Set(fields[5].values.map((d) => (d === 7 ? 0 : d)))] };
    return fields;
  } catch {
    return null;
  }
}

const DAY_MS = 86_400_000;
const SEARCH_DAYS = 366 * 5;

/**
 * The next `count` times (UTC milliseconds) the cron fires strictly after `after`; fewer when
 * it fires less within five years, none when `spec` is not a cron.
 */
export function cronOccurrences(spec: string, after: number, count: number): number[] {
  const fields = parseCron(spec);
  if (!fields || count <= 0) return [];
  const [seconds, minutes, hours, doms, months, dows] = fields;
  const domSet = new Set(doms.values);
  const dowSet = new Set(dows.values);
  const monthSet = new Set(months.values);
  const dayOk = (date: Date) => {
    const dom = domSet.has(date.getUTCDate());
    const dow = dowSet.has(date.getUTCDay());
    // Cron's rule: both restricted, either matches.
    return doms.restricted && dows.restricted ? dom || dow : dom && dow;
  };
  const found: number[] = [];
  const startDay = Math.floor(after / DAY_MS) * DAY_MS;
  for (let day = startDay; day < startDay + SEARCH_DAYS * DAY_MS && found.length < count; day += DAY_MS) {
    const date = new Date(day);
    if (!monthSet.has(date.getUTCMonth() + 1) || !dayOk(date)) continue;
    for (const h of hours.values) {
      for (const m of minutes.values) {
        for (const s of seconds.values) {
          const at = day + h * 3_600_000 + m * 60_000 + s * 1000;
          if (at <= after) continue;
          found.push(at);
          if (found.length >= count) return found;
        }
      }
    }
  }
  return found;
}

/** How many occurrences a cron's interval looks at. */
const CRON_SAMPLE = 8;

/** A cron's interval: the longest gap among its next occurrences; null when it has none. */
export function cronIntervalMs(spec: string, now: number): number | null {
  const times = cronOccurrences(spec, now, CRON_SAMPLE);
  if (times.length < 2) return null;
  let longest = 0;
  for (let i = 1; i < times.length; i += 1) longest = Math.max(longest, times[i] - times[i - 1]);
  return longest > 0 ? longest : null;
}

/** A trigger's interval in milliseconds: cron and every; null for an event or a bad spec. */
export function triggerIntervalMs(trigger: ScheduleTrigger, now: number): number | null {
  if (trigger.kind === 'every') return parseGoDuration(trigger.spec);
  if (trigger.kind === 'cron') return cronIntervalMs(trigger.spec, now);
  return null;
}

/** The intervals of every scheduled trigger of `jobs` (events and bad specs left out). */
export function scheduleIntervals(jobs: readonly { triggers: readonly ScheduleTrigger[] }[], now: number): number[] {
  const out: number[] = [];
  for (const job of jobs)
    for (const trigger of job.triggers) {
      const interval = triggerIntervalMs(trigger, now);
      if (interval !== null) out.push(interval);
    }
  return out;
}

// --- The rule ----------------------------------------------------------------------------------

/**
 * 'stale' when `updatedAt` is older than 2 × the shortest of `intervals` (milliseconds),
 * 'fresh' otherwise; 'unknown' with no last change or no schedule.
 */
export function freshness(
  updatedAt: string | null | undefined,
  intervals: readonly number[] | null | undefined,
  now: number,
): Freshness {
  if (!updatedAt) return 'unknown';
  const at = Date.parse(updatedAt);
  const known = (intervals ?? []).filter((ms) => Number.isFinite(ms) && ms > 0);
  if (Number.isNaN(at) || known.length === 0) return 'unknown';
  return now - at > 2 * Math.min(...known) ? 'stale' : 'fresh';
}

export interface NamespaceFreshness {
  fresh: number;
  stale: number;
  unknown: number;
}

/** How many of a namespace's tables are fresh, stale or unknown. */
export function namespaceFreshness(
  tables: readonly Pick<DatasetInfo, 'updated_at'>[],
  intervals: readonly number[] | null | undefined,
  now: number,
): NamespaceFreshness {
  const counts: NamespaceFreshness = { fresh: 0, stale: 0, unknown: 0 };
  for (const table of tables) counts[freshness(table.updated_at, intervals, now)] += 1;
  return counts;
}

/** A namespace card's badge: "N stale", "Fresh" when every known table is, null when none is known. */
export function namespaceFreshnessLabel(counts: NamespaceFreshness): { label: Message; stale: boolean } | null {
  if (counts.stale > 0) return { label: msg('datasets.freshness.staleCount', { count: counts.stale }), stale: true };
  if (counts.fresh > 0) return { label: msg('datasets.freshness.fresh'), stale: false };
  return null;
}

/** "2 hr" or "3 days" ("2 h", "3 j"): an interval as a badge's tooltip says it. */
export function formatInterval(format: Formatter, ms: number): string {
  const unit = (value: number, name: 'minute' | 'hour' | 'day') =>
    format.number(value, { style: 'unit', unit: name, unitDisplay: 'short', maximumFractionDigits: 1 });
  const minutes = Math.round(ms / 60_000);
  if (minutes < 60) return unit(Math.max(1, minutes), 'minute');
  const hours = ms / 3_600_000;
  if (hours < 48) return unit(hours, 'hour');
  return unit(ms / DAY_MS, 'day');
}
