'use client';

/**
 * The Runs tab's timeline: one row per orchestration (jobs and automations alike) with its runs
 * of the frame as bars coloured by their status, its next tick, and a mark for now. The frame
 * (`axis`) is the page's: its window and where it was moved to (`RunsFrameBar`).
 */
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Tabs } from '@/components/ui/tabs';
import { useViewport } from '@/lib/use-viewport';
import { absoluteTime } from '../data/data-model';
import { Hint } from '../data/data-ui';
import { TYPE_FILTERS, formatMs, runDuration, statusLabel, type TypeFilter } from './jobs-model';
import { KindIcon } from './jobs-table';
import type { JobView, RunSummary } from './jobs-types';
import {
  GANTT_WINDOWS,
  DAYS_FROM_HOURS,
  ganttDays,
  ganttRows,
  markLabel,
  type GanttAxis,
  type GanttWindow,
} from './jobs-gantt-model';
import { useTimeZone } from './time-zone';

/**
 * Above the timeline: which runs (All jobs, Automations, Events, Manual: the sidebar's Type) on the left; on the right, the frame's
 * width, then back a window, Now, forward a window (never past now).
 */
export function RunsFrameBar({
  kind,
  onKind,
  window,
  onWindow,
  offset,
  onOffset,
}: {
  /** The Type facet, the sidebar's own (`?type=`): both pick the same. */
  kind: TypeFilter;
  onKind: (kind: TypeFilter) => void;
  window: GanttWindow;
  onWindow: (window: GanttWindow) => void;
  /** How many windows back the frame is (0: it ends now). */
  offset: number;
  onOffset: (offset: number) => void;
}) {
  // A phone: the bar takes two lines, each switch the width of its line (jobs.css).
  const fill = useViewport().size === 'phone';
  return (
    <div className="orch-frame-bar" role="toolbar" aria-label="Runs frame">
      <Tabs
        variant="segmented"
        fill={fill}
        label="Runs kind"
        value={kind}
        onChange={onKind}
        items={TYPE_FILTERS.map((f) => ({ id: f.value, label: f.label }))}
      />
      <span className="orch-frame-controls">
        <Tabs
          variant="segmented"
          fill={fill}
          label="Timeline window"
          value={window}
          onChange={onWindow}
          items={GANTT_WINDOWS.map((w) => ({ id: w.value, label: w.label }))}
        />
        <Hint label="Back one window">
          <Button variant="secondary" size="icon" aria-label="Back one window" onClick={() => onOffset(offset + 1)}>
            <ChevronLeft size={15} aria-hidden="true" />
          </Button>
        </Hint>
        <Button variant="secondary" size="sm" aria-pressed={offset === 0} disabled={offset === 0} onClick={() => onOffset(0)}>
          Now
        </Button>
        <Hint label="Forward one window">
          <Button
            variant="secondary"
            size="icon"
            aria-label="Forward one window"
            disabled={offset === 0}
            onClick={() => onOffset(Math.max(0, offset - 1))}
          >
            <ChevronRight size={15} aria-hidden="true" />
          </Button>
        </Hint>
      </span>
    </div>
  );
}

export function JobsGantt({
  jobs,
  runs,
  axis,
  hours,
  now,
  loading,
  onOpenJob,
  onOpenRun,
}: {
  jobs: JobView[];
  /** The runs read for the frame (any orchestration's). */
  runs: RunSummary[];
  axis: GanttAxis;
  hours: number;
  now: number;
  loading: boolean;
  onOpenJob: (job: JobView) => void;
  onOpenRun: (run: RunSummary) => void;
}) {
  const tz = useTimeZone();
  const rows = ganttRows(jobs, runs, axis, now);
  const nowShown = axis.now >= 0 && axis.now <= 100;
  // A day or more: a row of days above the hours, as Dagster's.
  const days = hours >= DAYS_FROM_HOURS ? ganttDays(axis, tz) : null;
  return (
    <section className="orch-gantt" aria-label="Timeline">
      <header className="orch-gantt-head">
        <h3 className="job-card-title">Timeline</h3>
      </header>
      <div className="orch-gantt-grid">
        <div className={`orch-gantt-axis${days ? ' orch-gantt-axis-days' : ''}`}>
          <span className="orch-gantt-label orch-gantt-col-title">Runs</span>
          <span className="orch-gantt-scale" aria-hidden="true">
            {days && (
              <span className="orch-gantt-days">
                {days.map((day) => (
                  <span key={day.at} className="orch-gantt-day" style={{ left: `${day.left}%`, width: `${day.width}%` }}>
                    {day.width > 6 ? day.label : ''}
                  </span>
                ))}
              </span>
            )}
          <span className="orch-gantt-track orch-gantt-hours">
            {/* An hour's label right by now's would overlap it: now's is shown. */}
            {axis.marks
              .filter((mark) => !nowShown || Math.abs(mark.left - axis.now) >= 4)
              .map((mark) => (
                <span key={mark.at} className="orch-gantt-mark" style={{ left: `${mark.left}%` }}>
                  {markLabel(mark.at, hours, tz)}
                </span>
              ))}
            {nowShown && (
              <span className="orch-gantt-mark orch-gantt-mark-now" style={{ left: `${axis.now}%` }}>
                now
              </span>
            )}
          </span>
          </span>
        </div>
        {rows.length === 0 && (
          <p className="orch-gantt-empty">{loading ? 'Loading the runs…' : 'No run and no tick in this frame.'}</p>
        )}
        {rows.map(({ job, bars, next }) => (
          <div key={job.key} className="orch-gantt-row" data-gantt-row={job.key}>
            <button type="button" className="orch-gantt-label orch-list-name" title={`${job.name} · ${job.module_id}`} onClick={() => onOpenJob(job)}>
              <KindIcon job={job} />
              <span className="orch-gantt-name">{job.name}</span>
              {job.paused && <span className="orch-gantt-paused">paused</span>}
            </button>
            <span className="orch-gantt-track">
              {axis.marks.map((mark) => (
                <span key={mark.at} className="orch-gantt-rule" style={{ left: `${mark.left}%` }} aria-hidden="true" />
              ))}
              {nowShown && <span className="orch-gantt-now" style={{ left: `${axis.now}%` }} aria-hidden="true" />}
              {bars.map(({ run, left, width }) => (
                <Hint
                  key={run.key}
                  label={`${statusLabel(run.status)} · ${absoluteTime(run.started_at ?? run.fired_at, tz)} · ${formatMs(runDuration(run))}`}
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
                <Hint label={`Next tick · ${absoluteTime(job.next_at, tz)}`}>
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
