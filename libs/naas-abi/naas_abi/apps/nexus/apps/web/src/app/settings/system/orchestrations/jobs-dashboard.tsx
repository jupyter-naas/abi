/**
 * Orchestrations' figures over the jobs the page shows (the sidebar's pickers applied): what
 * runs and what runs next (`dashboardFigures`, the Overview's Up next), and how long until a
 * tick (`untilText`).
 */
import { ltrText } from '@/i18n/bidi';
import { msg, type Text } from '@/i18n/message';
import { FAILED, durationText, health, triggerClass } from './jobs-model';
import type { JobView } from './jobs-types';

const UP_NEXT = 5;

/** "in 4 min", "in 2 h 10 min", "due now": how long until `iso`. */
export function untilText(iso: string | null, now: number): Text {
  if (!iso) return '—';
  const ms = Date.parse(iso) - now;
  if (Number.isNaN(ms)) return '—';
  return ms <= 0
    ? msg('settings.platform.system.orchestrations.dueNow')
    : msg('settings.platform.system.orchestrations.inDuration', {
        duration: ltrText(durationText(Math.max(ms, 60_000)).replace(/ \d+ s$/, '')),
      });
}

export interface DashboardFigures {
  running: number;
  queued: number;
  failing: JobView[];
  rate: number | null;
  finished: number;
  next: JobView | null;
  upNext: JobView[];
}

/** The dashboard's figures over `jobs`. */
export function dashboardFigures(jobs: JobView[]): DashboardFigures {
  const scheduled = jobs
    .filter((j) => triggerClass(j) === 'automation' && !j.paused && j.next_at && !Number.isNaN(Date.parse(j.next_at)))
    .sort((a, b) => Date.parse(a.next_at as string) - Date.parse(b.next_at as string));
  const overall = health(jobs.flatMap((j) => j.recent));
  return {
    running: jobs.reduce((n, j) => n + j.running, 0),
    queued: jobs.reduce((n, j) => n + (j.queued ?? 0), 0),
    failing: jobs.filter((j) => j.last_run && FAILED.includes(j.last_run.status)),
    rate: overall.rate,
    finished: overall.total,
    next: scheduled[0] ?? null,
    upNext: scheduled.slice(0, UP_NEXT),
  };
}
