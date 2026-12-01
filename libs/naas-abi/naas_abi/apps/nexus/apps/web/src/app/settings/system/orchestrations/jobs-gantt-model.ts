/**
 * The Overview's timeline, pure: each orchestration's runs over the last hours as bars on one
 * time axis (the status their colour), its next tick ahead of now, and the axis' marks.
 */
import { isActive } from './jobs-model';
import type { JobView, RunSummary } from './jobs-types';

/** The windows the timeline shows, in hours; 24 by default. */
export const GANTT_WINDOWS: { value: GanttWindow; label: string }[] = [
  { value: '1', label: '1 h' },
  { value: '6', label: '6 h' },
  { value: '12', label: '12 h' },
  { value: '24', label: '24 h' },
  { value: '48', label: '48 h' },
];
export type GanttWindow = '1' | '6' | '12' | '24' | '48';
export const DEFAULT_GANTT_WINDOW: GanttWindow = '24';

const HOUR = 3_600_000;
/** How far ahead of now the axis runs, as a share of the window: the next ticks show there. */
const AHEAD = 0.25;
/** A bar narrower than this (percent of the axis) is drawn this wide: a short run still shows. */
const MIN_WIDTH = 0.6;

export function parseGanttWindow(value: string | null | undefined): GanttWindow {
  return GANTT_WINDOWS.some((w) => w.value === value) ? (value as GanttWindow) : DEFAULT_GANTT_WINDOW;
}

export interface GanttBar {
  run: RunSummary;
  /** Percent of the axis. */
  left: number;
  width: number;
}

export interface GanttRow {
  job: JobView;
  bars: GanttBar[];
  /** Where its next tick falls on the axis (percent), when it falls on it. */
  next: number | null;
}

export interface GanttAxis {
  start: number;
  end: number;
  /** Where now is (percent). */
  now: number;
  /** Time marks: their position (percent) and time (ms). */
  marks: { left: number; at: number }[];
}

const ms = (iso: string | null | undefined) => (iso ? Date.parse(iso) : NaN);
const QUARTER = 15 * 60_000;

/** The hour and minute of ``at`` in ``timeZone`` (an IANA name; the browser's when left out). */
export function zonedTime(at: number, timeZone?: string): { hour: number; minute: number } {
  const parts = new Intl.DateTimeFormat('en-US', {
    hour: 'numeric',
    minute: 'numeric',
    hourCycle: 'h23',
    timeZone,
  }).formatToParts(new Date(at));
  const part = (type: string) => Number(parts.find((p) => p.type === type)?.value ?? 0);
  return { hour: part('hour') % 24, minute: part('minute') };
}

/** Hours between two marks of a window: full hours only, a handful of them. */
export function markStep(hours: number): number {
  if (hours <= 6) return 1;
  if (hours <= 12) return 2;
  if (hours <= 24) return 4;
  return 8;
}

/**
 * The axis of a window of `hours` ending at `anchor` (now, unless the frame was moved back by
 * `frameAnchor`), with a little of what comes after it. Its marks fall on full hours.
 */
export function ganttAxis(
  hours: number,
  now: number,
  _marks = 6,
  anchor: number = now,
  timeZone?: string,
): GanttAxis {
  const start = anchor - hours * HOUR;
  const end = anchor + hours * HOUR * AHEAD;
  const span = end - start;
  const every = markStep(hours);
  // Every full hour of ``timeZone`` on a step boundary (an offset may be a half or a quarter
  // of an hour, and a change of offset moves the hours: each quarter is asked).
  const marks: { left: number; at: number }[] = [];
  for (let at = Math.ceil(start / QUARTER) * QUARTER; at <= end; at += QUARTER) {
    const { hour, minute } = zonedTime(at, timeZone);
    if (minute === 0 && hour % every === 0) marks.push({ left: ((at - start) / span) * 100, at });
  }
  return { start, end, now: ((now - start) / span) * 100, marks };
}

/** Where `run` spans on `axis`, or null when it ended before the window opened. */
export function ganttBar(run: RunSummary, axis: GanttAxis, now: number): GanttBar | null {
  const began = ms(run.started_at ?? run.fired_at);
  if (Number.isNaN(began)) return null;
  let ended = ms(run.finished_at);
  if (Number.isNaN(ended)) {
    ended = isActive(run.status) ? now : began + (run.duration_ms ?? 0);
  }
  if (ended < axis.start || began > axis.end) return null;
  const span = axis.end - axis.start;
  const from = Math.max(began, axis.start);
  const to = Math.min(Math.max(ended, from), axis.end);
  return {
    run,
    left: ((from - axis.start) / span) * 100,
    width: Math.max(MIN_WIDTH, ((to - from) / span) * 100),
  };
}

/**
 * One row per orchestration that ran in the window or ticks ahead on it, those that ran most
 * recently first. `runs` are every run read (any orchestration): each lands on its own row.
 */
export function ganttRows(jobs: JobView[], runs: RunSummary[], axis: GanttAxis, now: number): GanttRow[] {
  const byJob = new Map<string, GanttBar[]>();
  for (const run of runs) {
    const bar = ganttBar(run, axis, now);
    if (!bar) continue;
    const key = `${run.module_id}/${run.job}`;
    const bars = byJob.get(key) ?? [];
    if (!bars.some((b) => b.run.key === run.key)) bars.push(bar);
    byJob.set(key, bars);
  }
  const span = axis.end - axis.start;
  const rows: GanttRow[] = [];
  for (const job of jobs) {
    const bars = (byJob.get(job.key) ?? []).sort((a, b) => a.left - b.left);
    const tick = ms(job.next_at);
    const next = !job.paused && tick > now && tick <= axis.end ? ((tick - axis.start) / span) * 100 : null;
    if (bars.length || next !== null) rows.push({ job, bars, next });
  }
  const last = (row: GanttRow) => (row.bars.length ? row.bars[row.bars.length - 1].left : -1);
  return rows.sort((a, b) => last(b) - last(a) || a.job.name.localeCompare(b.job.name));
}

/** The runs of a frame: those that started before its end and had not ended by its start. */
export function runsWithin(runs: RunSummary[], start: number, end: number): RunSummary[] {
  const seen = new Set<string>();
  return runs.filter((run) => {
    if (seen.has(run.key)) return false;
    seen.add(run.key);
    const began = ms(run.started_at ?? run.fired_at);
    if (Number.isNaN(began)) return true;
    const ended = ms(run.finished_at);
    return began <= end && (Number.isNaN(ended) ? began >= start - HOUR : ended >= start);
  });
}

/** "14:00": a full hour (a window of a day or more names its days in a row above). */
export function markLabel(at: number, _hours?: number, timeZone?: string): string {
  return new Date(at).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', hour12: false, timeZone });
}

/** Where a frame moved `offset` windows back from now ends (0: now; a later frame is not shown). */
export function frameAnchor(hours: number, offset: number, now: number): number {
  return now - Math.max(0, offset) * hours * HOUR;
}

/** The time span the runs of a frame are read for: its window, and what comes after it. */
export function frameSpan(hours: number, offset: number, now: number): { start: number; end: number } {
  const anchor = frameAnchor(hours, offset, now);
  return { start: anchor - hours * HOUR, end: anchor + hours * HOUR * AHEAD };
}

/**
 * The runs read so far for the Runs tab, kept between reads: each run once (by key), and the time
 * back to which every run was read (`from`). A run that ended does not change any more, so a new
 * read only goes back to the oldest run still in progress (or the newest known), not to the
 * frame's start again. `filters` (status, module asked) name what was read: other filters, a new
 * cache.
 */
export interface RunsCache {
  filters: string;
  runs: Map<string, RunSummary>;
  /** Every run that started since this time (ms) was read; null: nothing yet. */
  from: number | null;
}

export function emptyRunsCache(filters: string): RunsCache {
  return { filters, runs: new Map(), from: null };
}

/**
 * How far back a read for `span` must go with `cache`: its start when the cache does not cover
 * it; else the oldest run still in progress, or the newest run known (a minute earlier, for the
 * runs that started meanwhile); null when the frame ended in the past and is read already.
 */
export function readBackTo(cache: RunsCache, span: { start: number; end: number }, now: number): number | null {
  if (cache.from === null || cache.from > span.start) return span.start;
  let cutoff = -Infinity;
  let pending = Infinity;
  for (const run of cache.runs.values()) {
    const at = ms(run.started_at ?? run.fired_at);
    if (Number.isNaN(at)) continue;
    cutoff = Math.max(cutoff, at);
    if (isActive(run.status)) pending = Math.min(pending, at);
  }
  if (span.end < now - HOUR && pending === Infinity) return null;
  const back = Math.min(pending, cutoff === -Infinity ? span.start : cutoff) - 60_000;
  return Math.max(back, span.start);
}

/**
 * The cache with `runs` read back to `to` merged in (a run read again replaces its old copy);
 * `to` null: a read that stopped short, which covers nothing more.
 */
export function mergeRuns(cache: RunsCache, runs: RunSummary[], to: number | null): RunsCache {
  const merged = new Map(cache.runs);
  for (const run of runs) merged.set(run.key, run);
  const from = to === null ? cache.from : cache.from === null ? to : Math.min(cache.from, to);
  return { ...cache, runs: merged, from };
}

/** A day of the axis: where it starts and how wide it is (percent), and its name. */
export interface GanttDay {
  at: number;
  left: number;
  width: number;
  label: string;
}

/** Windows this long or longer get a row of days above their hours. */
export const DAYS_FROM_HOURS = 24;

/**
 * The days `axis` crosses (the midnights of ``timeZone``), each clipped to the axis:
 * "Mon, Dec 1". The header row above the hours of a 24 or 48 h window.
 */
export function ganttDays(axis: GanttAxis, timeZone?: string): GanttDay[] {
  const span = axis.end - axis.start;
  const label = (at: number) =>
    new Date(at).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', timeZone });
  // Where each day starts: the axis' start, then each midnight on it.
  const starts = [axis.start];
  for (let at = Math.ceil(axis.start / QUARTER) * QUARTER; at < axis.end; at += QUARTER) {
    const { hour, minute } = zonedTime(at, timeZone);
    if (hour === 0 && minute === 0 && at > axis.start) starts.push(at);
  }
  return starts.map((from, i) => {
    const to = starts[i + 1] ?? axis.end;
    return {
      at: from,
      left: ((from - axis.start) / span) * 100,
      width: ((to - from) / span) * 100,
      label: label(from),
    };
  });
}
