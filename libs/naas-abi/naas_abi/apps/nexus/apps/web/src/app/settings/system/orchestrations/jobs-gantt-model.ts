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

/** The axis of a window of `hours` ending at `now`, with a little of what comes next. */
export function ganttAxis(hours: number, now: number, marks = 6): GanttAxis {
  const start = now - hours * HOUR;
  const end = now + hours * HOUR * AHEAD;
  const span = end - start;
  const step = (hours * HOUR) / marks;
  return {
    start,
    end,
    now: ((now - start) / span) * 100,
    marks: Array.from({ length: marks }, (_, i) => {
      const at = start + i * step;
      return { left: ((at - start) / span) * 100, at };
    }),
  };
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

/** The runs a timeline needs: those started since `since` (the feed is newest first). */
export function runsSince(runs: RunSummary[], since: number): RunSummary[] {
  return runs.filter((run) => {
    const at = ms(run.started_at ?? run.fired_at);
    return Number.isNaN(at) || at >= since - HOUR;
  });
}

/** "14:00", or "Mon 14:00" for a window over a day. */
export function markLabel(at: number, hours: number): string {
  const date = new Date(at);
  const time = date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
  return hours > 24 ? `${date.toLocaleDateString(undefined, { weekday: 'short' })} ${time}` : time;
}
