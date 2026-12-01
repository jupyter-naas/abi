'use client';

/**
 * The Overview's timeline: one row per orchestration (jobs and automations alike) with its runs
 * of the window as bars coloured by their status, its next tick ahead of now, and a mark for
 * now. The window: the last 1, 6, 12, 24 (default) or 48 hours.
 */
import { Tabs } from '@/components/ui/tabs';
import { absoluteTime } from '../data/data-model';
import { Hint, useNow } from '../data/data-ui';
import { formatMs, runDuration, statusLabel } from './jobs-model';
import type { JobView, RunSummary } from './jobs-types';
import {
  GANTT_WINDOWS,
  ganttAxis,
  ganttRows,
  markLabel,
  type GanttWindow,
} from './jobs-gantt-model';

export function JobsGantt({
  jobs,
  runs,
  window,
  loading,
  onWindow,
  onOpenJob,
  onOpenRun,
}: {
  jobs: JobView[];
  /** The runs read for the window (any orchestration's). */
  runs: RunSummary[];
  window: GanttWindow;
  loading: boolean;
  onWindow: (window: GanttWindow) => void;
  onOpenJob: (job: JobView) => void;
  onOpenRun: (run: RunSummary) => void;
}) {
  const now = useNow(30_000);
  const hours = Number(window);
  const axis = ganttAxis(hours, now);
  const rows = ganttRows(jobs, runs, axis, now);
  return (
    <section className="orch-gantt" aria-label="Timeline">
      <header className="orch-gantt-head">
        <h3 className="job-card-title">Timeline</h3>
        <Tabs variant="segmented" label="Timeline window" value={window} onChange={onWindow} items={GANTT_WINDOWS.map((w) => ({ id: w.value, label: w.label }))} />
      </header>
      <div className="orch-gantt-grid">
        <div className="orch-gantt-axis" aria-hidden="true">
          <span className="orch-gantt-label" />
          <span className="orch-gantt-track">
            {axis.marks.map((mark) => (
              <span key={mark.at} className="orch-gantt-mark" style={{ left: `${mark.left}%` }}>
                {markLabel(mark.at, hours)}
              </span>
            ))}
            <span className="orch-gantt-mark orch-gantt-mark-now" style={{ left: `${axis.now}%` }}>
              now
            </span>
          </span>
        </div>
        {rows.length === 0 && (
          <p className="orch-gantt-empty">{loading ? 'Loading the runs…' : 'No run and no tick in this window.'}</p>
        )}
        {rows.map(({ job, bars, next }) => (
          <div key={job.key} className="orch-gantt-row" data-gantt-row={job.key}>
            <button type="button" className="orch-gantt-label orch-list-name" title={job.module_id} onClick={() => onOpenJob(job)}>
              {job.name}
              {job.paused && <span className="orch-gantt-paused">paused</span>}
            </button>
            <span className="orch-gantt-track">
              {axis.marks.map((mark) => (
                <span key={mark.at} className="orch-gantt-rule" style={{ left: `${mark.left}%` }} aria-hidden="true" />
              ))}
              <span className="orch-gantt-now" style={{ left: `${axis.now}%` }} aria-hidden="true" />
              {bars.map(({ run, left, width }) => (
                <Hint
                  key={run.key}
                  label={`${statusLabel(run.status)} · ${absoluteTime(run.started_at ?? run.fired_at)} · ${formatMs(runDuration(run))}`}
                >
                  <button
                    type="button"
                    className={`orch-gantt-bar jobs-strip-${run.status.toLowerCase()}`}
                    style={{ left: `${left}%`, width: `${width}%` }}
                    aria-label={`${statusLabel(run.status)} run ${run.run_id}`}
                    data-gantt-run={run.key}
                    onClick={() => onOpenRun(run)}
                  />
                </Hint>
              ))}
              {next !== null && (
                <Hint label={`Next tick · ${absoluteTime(job.next_at)}`}>
                  <span className="orch-gantt-tick" style={{ left: `${next}%` }} data-gantt-next={job.key} />
                </Hint>
              )}
            </span>
          </div>
        ))}
      </div>
    </section>
  );
}
