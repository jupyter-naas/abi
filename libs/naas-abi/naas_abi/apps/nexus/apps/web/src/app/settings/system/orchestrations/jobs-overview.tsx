'use client';

/**
 * The Overview tab (a design under test): the frame's bar, its figures (`OverviewKpis`), the
 * timeline, then the last runs and what runs next in two columns. The bar and the timeline are
 * the Runs tab's (`RunsFrameBar`, `JobsGantt`).
 */
import { AlertTriangle, CheckCircle2, CircleCheck, Timer } from 'lucide-react';
import { KpiCard } from '@/components/ui/kpi-card';
import { RelativeTime } from '../data/data-ui';
import { dashboardFigures } from './jobs-dashboard';
import { FAILED, formatMs, runDuration } from './jobs-model';
import { KindIcon } from './jobs-table';
import type { JobView, RunSummary } from './jobs-types';
import { Countdown, RunDuration, RunStatus } from './jobs-ui';

/** How many past runs the Overview lists. */
export const LAST_RUNS = 5;

/** The newest `count` runs that started (or fired), newest first. */
export function lastRuns(runs: RunSummary[], count = LAST_RUNS): RunSummary[] {
  const at = (r: RunSummary) => Date.parse(r.started_at ?? r.fired_at ?? '') || 0;
  return [...runs].sort((a, b) => at(b) - at(a)).slice(0, count);
}

export interface FrameFigures {
  succeeded: number;
  failed: number;
  /** Successes among the runs that succeeded or failed; null with neither. */
  rate: number | null;
  /** The time its runs took, together (a run in progress: so far), in ms. */
  runTime: number;
  /** The median and the longest of their durations; null without a timed run. */
  median: number | null;
  longest: number | null;
}

/** A frame's figures: its runs that succeeded, that failed (or timed out), their success rate,
 *  and the time they took. */
export function frameFigures(runs: RunSummary[], now: number = Date.now()): FrameFigures {
  const succeeded = runs.filter((r) => r.status === 'SUCCEEDED').length;
  const failed = runs.filter((r) => FAILED.includes(r.status)).length;
  const finished = succeeded + failed;
  const durations = runs
    .map((r) => runDuration(r, now))
    .filter((d): d is number => d !== null)
    .sort((a, b) => a - b);
  const mid = durations.length >> 1;
  const median = !durations.length
    ? null
    : durations.length % 2
      ? durations[mid]
      : (durations[mid - 1] + durations[mid]) / 2;
  return {
    succeeded,
    failed,
    rate: finished ? succeeded / finished : null,
    runTime: durations.reduce((sum, d) => sum + d, 0),
    median,
    longest: durations.length ? durations[durations.length - 1] : null,
  };
}

/**
 * The Overview's figures, above its timeline, all of the frame (`period` says which: "in the
 * last 24 h"): Succeeded, Failing, Success rate, and Run time (the median and longest run).
 */
export function OverviewKpis({ runs, period }: { runs: RunSummary[]; period: string }) {
  const f = frameFigures(runs);
  return (
    <section className="orch-kpis" aria-label="Figures">
      <KpiCard label="Succeeded" value={f.succeeded} icon={CircleCheck} hint={`Runs ${period}`} />
      <KpiCard label="Failing" value={f.failed} icon={AlertTriangle} hint={`Failed or timed out ${period}`} />
      <KpiCard
        label="Success rate"
        value={f.rate === null ? '—' : `${Math.round(f.rate * 100)}%`}
        icon={CheckCircle2}
        hint={f.rate === null ? `No finished run ${period}` : `Of ${f.succeeded + f.failed} finished runs ${period}`}
      />
      <KpiCard
        label="Run time"
        value={f.median === null ? '—' : formatMs(f.runTime)}
        icon={Timer}
        hint={
          f.median === null
            ? `No timed run ${period}`
            : `Median ${formatMs(f.median)} · longest ${formatMs(f.longest)}`
        }
      />
    </section>
  );
}

/** What runs next: each orchestration's next tick, soonest first. */
export function JobsUpNext({ jobs, onOpenJob }: { jobs: JobView[]; onOpenJob: (job: JobView) => void }) {
  const { upNext } = dashboardFigures(jobs);
  return (
    <div className="orch-list" data-up-next="">
      <h3 className="job-card-title">Up next</h3>
      {upNext.length ? (
        <ul>
          {upNext.map((job) => (
            <li key={job.key}>
              <KindIcon job={job} />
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
      ) : (
        <p className="data-muted text-xs">Nothing scheduled.</p>
      )}
    </div>
  );
}

/** The last runs (of the frame read), newest first: each opens its run. */
export function JobsLastRuns({
  runs,
  jobs,
  onOpenRun,
}: {
  runs: RunSummary[];
  jobs: JobView[];
  onOpenRun: (run: RunSummary) => void;
}) {
  const shown = lastRuns(runs);
  const byKey = new Map(jobs.map((j) => [j.key, j]));
  return (
    <div className="orch-list" data-last-runs="">
      <h3 className="job-card-title">Last runs</h3>
      {shown.length ? (
        <ul>
          {shown.map((run) => {
            const job = byKey.get(`${run.module_id}/${run.job}`);
            return (
              <li key={run.key} data-last-run={run.key}>
                {job && <KindIcon job={job} />}
                <button type="button" className="orch-list-name" onClick={() => onOpenRun(run)}>
                  {run.job}
                </button>
                <span className="data-muted">
                  <RelativeTime iso={run.started_at ?? run.fired_at} /> · <RunDuration run={run} />
                </span>
                <span className="orch-list-end">
                  <RunStatus status={run.status} />
                </span>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="data-muted text-xs">No run in this frame.</p>
      )}
    </div>
  );
}
