'use client';

/**
 * The Overview tab of a workspace's Orchestrations: what runs now, what fails, how the runs go,
 * what runs next; then the timeline (`timeline`) and the next ticks. It reads what the page
 * shows (the sidebar's pickers applied).
 */
import type { ReactNode } from 'react';
import { AlertTriangle, Activity, CalendarClock, CheckCircle2 } from 'lucide-react';
import { KpiCard } from '@/components/ui/kpi-card';
import { useNow } from '../data/data-ui';
import { FAILED, formatMs, health, moduleLabel, triggerClass } from './jobs-model';
import type { JobFailures, JobView } from './jobs-types';
import { Countdown } from './jobs-ui';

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

export function JobsDashboard({
  jobs,
  failures,
  onOpenJob,
  onShowFailures,
  timeline,
}: {
  jobs: JobView[];
  failures: JobFailures | null;
  onOpenJob: (job: JobView) => void;
  onShowFailures: () => void;
  /** The timeline, between the figures and the next ticks. */
  timeline?: ReactNode;
}) {
  const now = useNow(30_000);
  const f = dashboardFigures(jobs);
  const unseen = failures?.count ?? 0;
  return (
    <section className="orch-dashboard" aria-label="Dashboard">
      <div className="orch-kpis">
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
      </div>
      {timeline}
      {f.upNext.length > 0 && (
        <div className="orch-list" data-up-next="">
          <h3 className="job-card-title">Up next</h3>
          <ul>
            {f.upNext.map((job) => (
              <li key={job.key}>
                <button type="button" className="orch-list-name" onClick={() => onOpenJob(job)}>
                  {job.name}
                </button>
                <span className="data-muted">{job.triggers[0]?.summary}</span>
                <span className="orch-list-end">
                  <Countdown iso={job.next_at} />
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
