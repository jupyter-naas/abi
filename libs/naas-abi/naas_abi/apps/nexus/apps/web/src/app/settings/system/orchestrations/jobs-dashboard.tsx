'use client';

/**
 * A workspace's Orchestrations at a glance: the figures above its table (`JobsKpis`), read from
 * what the page shows (the sidebar's pickers applied). What runs next shows on the Runs tab's
 * timeline (each orchestration's next tick).
 */
import { AlertTriangle, Activity, CalendarClock, CheckCircle2 } from 'lucide-react';
import { KpiCard } from '@/components/ui/kpi-card';
import { useNow } from '../data/data-ui';
import { FAILED, formatMs, health, triggerClass } from './jobs-model';
import type { JobFailures, JobView } from './jobs-types';

const UP_NEXT = 5;

/** "in 4 min", "in 2 h 10 min", "due now": how long until `iso`. */
export function untilText(iso: string | null, now: number): string {
  if (!iso) return '—';
  const ms = Date.parse(iso) - now;
  if (Number.isNaN(ms)) return '—';
  return ms <= 0 ? 'due now' : `in ${formatMs(Math.max(ms, 60_000)).replace(/ \d+ s$/, '')}`;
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

/** The figures, above the Orchestrations table: running, failing, success rate, next run. */
export function JobsKpis({
  jobs,
  failures,
  onShowFailures,
}: {
  jobs: JobView[];
  failures: JobFailures | null;
  onShowFailures: () => void;
}) {
  const now = useNow(30_000);
  const f = dashboardFigures(jobs);
  const unseen = failures?.count ?? 0;
  return (
    <section className="orch-kpis" aria-label="Figures">
      <KpiCard label="Running now" value={f.running} icon={Activity} hint={f.queued ? `${f.queued} queued` : 'Nothing queued'} />
      <KpiCard
        label="Failing"
        value={f.failing.length}
        icon={AlertTriangle}
        hint={
          unseen ? (
            <button type="button" className="data-text-button" onClick={onShowFailures}>
              {unseen}
              {failures?.more ? '+' : ''} failed runs not seen
            </button>
          ) : (
            'Last run failed'
          )
        }
      />
      <KpiCard
        label="Success rate"
        value={f.rate === null ? '—' : `${Math.round(f.rate * 100)}%`}
        icon={CheckCircle2}
        hint={f.finished ? `Over the last ${f.finished} finished runs` : 'No finished run yet'}
      />
      <KpiCard
        label="Next run"
        value={untilText(f.next?.next_at ?? null, now)}
        icon={CalendarClock}
        hint={f.next ? f.next.name : 'Nothing scheduled'}
      />
    </section>
  );
}
