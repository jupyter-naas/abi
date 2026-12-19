'use client';

/**
 * Every orchestration as a Settings table (search, columns that sort and filter, pages, an
 * export), the ones needing attention first. The page holds the table state
 * (`useJobsTable`): its toolbar searches it.
 */
import { CalendarClock, ListTree, Play, Square, Workflow } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import {
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
  type SettingsColumn,
  type SettingsTable,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { useTableScrollFade } from '@/components/database-view/table-scroll';
import { absoluteTime } from '../data/data-model';
import { Hint, StatusPill } from '../data/data-ui';
import {
  FAILED,
  isActive,
  KIND_LABELS,
  TYPE_LABELS,
  attentionValue,
  autoPauseReason,
  isWorkflow,
  jobKind,
  moduleLabel,
  pauseLabel,
  statusLabel,
  triggerClass,
} from './jobs-model';
import type { JobView, RunSummary } from './jobs-types';
import { RunStrip } from './jobs-ui';
import { useTimeZone } from './time-zone';

export type JobColumn = 'name' | 'module' | 'kind' | 'type' | 'recent' | 'last' | 'next' | 'status';

// Module and Status are not columns (the search still finds a module; Stop says it runs).
export const JOB_COLUMNS: SettingsColumn<JobColumn>[] = [
  { id: 'name', label: 'Orchestration' },
  { id: 'kind', label: 'Kind' },
  { id: 'type', label: 'Schedules/Sensors' },
  { id: 'recent', label: 'Recent runs', sortable: false, className: 'jobs-th-plain' },
  { id: 'last', label: 'Last run' },
  { id: 'next', label: 'Next run' },
];

/** "Dec 1, 13:20": a date and time short enough for a table cell (the full one on hover). */
export function shortTime(at: number, timeZone?: string): string {
  return new Date(at).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
    timeZone,
  });
}

/** When an automation ticks next, in ms; null for any other job, or a paused one. */
export function nextRunAt(job: JobView): number | null {
  if (triggerClass(job) !== 'automation' || job.paused || !job.next_at) return null;
  const at = Date.parse(job.next_at);
  return Number.isNaN(at) ? null : at;
}

/** When its last run started (or fired, queued), in ms; null when it never ran. */
export function lastRunAt(job: Pick<JobView, 'last_run'>): number | null {
  const at = job.last_run ? Date.parse(job.last_run.started_at ?? job.last_run.fired_at ?? '') : NaN;
  return Number.isNaN(at) ? null : at;
}

/** What a job is doing now, as the Status column says and filters it. */
export function jobState(job: JobView): string {
  if (job.running > 0) return 'Running';
  if ((job.queued ?? 0) > 0) return 'Queued';
  if (job.last_run && FAILED.includes(job.last_run.status)) return 'Last run failed';
  return 'Idle';
}

export function jobCellValues(job: JobView, column: JobColumn): string[] {
  switch (column) {
    case 'name':
      return [job.name];
    case 'module':
      return [moduleLabel(job.module_id)];
    case 'kind':
      return [KIND_LABELS[jobKind(job)]];
    case 'type':
      // Each schedule (cron, every) and sensor (event) it has, filtered one by one.
      return job.triggers.length ? job.triggers.map((t) => t.summary) : ['None'];
    case 'status':
      return [jobState(job)];
    case 'next': {
      const at = nextRunAt(job);
      return [at === null ? 'None' : new Date(at).toLocaleDateString()];
    }
    case 'last': {
      // Filtered by day (the cell shows the time too).
      const at = lastRunAt(job);
      return [at === null ? 'Never' : new Date(at).toLocaleDateString()];
    }
    default:
      return [];
  }
}

const jobSearchTexts = (job: JobView) => [job.name, job.module_id, job.description];

function jobSortValue(job: JobView, column: JobColumn): string | number {
  // Status sorts as "needs attention first" (failing, running, then by next tick).
  if (column === 'status') return attentionValue(job);
  // Never run sorts as the oldest.
  if (column === 'last') return lastRunAt(job) ?? 0;
  // None ticking sorts after every tick.
  if (column === 'next') return nextRunAt(job) ?? Number.MAX_SAFE_INTEGER;
  return jobCellValues(job, column).join(', ');
}

export function useJobsTable(jobs: JobView[]): SettingsTable<JobView, JobColumn> {
  return useSettingsTable({
    rows: jobs,
    columns: JOB_COLUMNS,
    cellValues: jobCellValues,
    searchTexts: jobSearchTexts,
    sortValue: jobSortValue,
    // The most recently run first.
    initialSort: 'last',
    initialSortDir: 'desc',
  });
}

export const JOB_EXPORT_HEADERS = ['Orchestration', 'Module', 'Kind', 'Type', 'Schedule', 'Next run', 'Status', 'Last run', 'Last run status'];

export function jobExportRow(job: JobView, tz?: string): string[] {
  return [
    job.name,
    job.module_id,
    KIND_LABELS[jobKind(job)],
    TYPE_LABELS[triggerClass(job)],
    job.triggers.map((t) => t.summary).join('; '),
    job.next_at ? absoluteTime(job.next_at, tz) : '',
    jobState(job),
    job.last_run ? absoluteTime(job.last_run.started_at ?? job.last_run.fired_at, tz) : '',
    job.last_run ? statusLabel(job.last_run.status) : '',
  ];
}

/** What starts it on its own: its schedules ("Every 2 minutes", "Cron 0 0 11,23 * * *") and
 *  sensors (an event it listens to), one a line; none (started by hand or by another job): —.
 *  The whole of each (its spec, its time zone) on hover. */
function TriggersCell({ job }: { job: JobView }) {
  if (!job.triggers.length) return <span className="data-muted">—</span>;
  const shown = job.triggers.slice(0, 2);
  const more = job.triggers.length - shown.length;
  return (
    <span className="jobs-schedule" data-triggers="">
      {shown.map((t, i) => (
        <span
          key={`${t.kind}-${i}`}
          className={i === 0 ? 'jobs-schedule-summary' : 'jobs-schedule-detail data-muted'}
          title={[t.spec, t.time_zone].filter(Boolean).join(' · ')}
        >
          {t.summary}
          {i === shown.length - 1 && more > 0 && <span className="data-muted"> +{more}</span>}
        </span>
      ))}
    </span>
  );
}

/** An automation's schedule: on (it ticks) or paused, for the whole platform. Paused because its
 *  runs kept failing, it says so and why; a test run resumes it once it succeeds. */
function ScheduleSwitch({ job, disabled, onChange }: { job: JobView; disabled: boolean; onChange: () => void }) {
  const tz = useTimeZone();
  const on = !job.paused;
  const automatic = !on && !!job.pause?.automatic;
  const label = on ? `Pause ${job.name}'s schedule` : `Resume ${job.name}'s schedule`;
  const hint = disabled ? (on ? 'Active: a platform admin pauses it' : 'Paused: a platform admin resumes it') : label;
  return (
    <Hint
      label={
        automatic && job.pause
          ? `${autoPauseReason(job.pause, tz)}. A test run every few hours resumes it once it succeeds. ${hint}`
          : hint
      }
    >
      <span className="jobs-switch-cell">
        <button
          type="button"
          role="switch"
          aria-checked={on}
          aria-label={label}
          disabled={disabled}
          className="jobs-switch"
          data-on={on ? '' : undefined}
          data-schedule-switch={job.key}
          onClick={onChange}
        >
          <span className="jobs-switch-knob" />
        </button>
        {automatic ? (
          <span className="jobs-switch-label" data-auto-paused="">
            <StatusPill tone="warning" label={pauseLabel(job) ?? 'Paused'} />
          </span>
        ) : (
          <span className={on ? 'jobs-switch-label' : 'jobs-switch-label data-muted'}>{on ? 'Active' : 'Paused'}</span>
        )}
      </span>
    </Hint>
  );
}

/** The newest run of `job` in progress (running or retrying), if any. */
export function activeRun(job: Pick<JobView, 'recent' | 'last_run'>): RunSummary | null {
  const recent = job.recent.find((r) => isActive(r.status));
  if (recent) return recent;
  return job.last_run && isActive(job.last_run.status) ? job.last_run : null;
}

/** A workflow or a pipeline: steps (the workflow icon); an automation: a calendar and a clock;
 *  another job: a list. */
export function JobIcon({ job, size = 15 }: { job: JobView; size?: number }) {
  if (isWorkflow(job)) return <Workflow size={size} />;
  return triggerClass(job) === 'automation' ? <CalendarClock size={size} /> : <ListTree size={size} />;
}

/** The icon of an orchestration's kind, in its box (timeline, up next). */
export function KindIcon({ job }: { job: JobView }) {
  return (
    <span className="orch-kind-icon" aria-hidden="true" title={jobKind(job)}>
      <JobIcon job={job} size={12} />
    </span>
  );
}

export function JobsTable({
  table,
  total,
  onSelect,
  onRun,
  onOpenRun,
  canRun = true,
  canPause,
  pausing = null,
  onPause,
  onStop,
}: {
  table: SettingsTable<JobView, JobColumn>;
  /** How many orchestrations there are before the pickers: none at all is not "no match". */
  total: number;
  onSelect: (job: JobView) => void;
  onRun: (job: JobView) => void;
  onOpenRun: (run: RunSummary) => void;
  /** Whether Run now is offered (a workspace user may only read). */
  canRun?: boolean | ((job: JobView) => boolean);
  /** Whether the person may pause or resume a job's schedules (an automation's alone). */
  canPause?: (job: JobView) => boolean;
  /** The job being paused or resumed (its switch waits). */
  pausing?: string | null;
  onPause?: (job: JobView) => void;
  /** Stop its run in progress (Run turns into Stop while it runs). */
  onStop?: (run: RunSummary) => void;
}) {
  const tz = useTimeZone();
  const scroll = useTableScrollFade(total > 0);
  if (!total) {
    return (
      <EmptyState
        framed
        icon={<Workflow size={22} strokeWidth={1.5} />}
        title="No orchestrations yet"
        description="Modules declare jobs with JobDescriptor or the @job decorator, and workflows with @workflow; they show up here with their schedules and runs."
      />
    );
  }
  const runnable = (job: JobView) => (typeof canRun === 'function' ? canRun(job) : canRun);
  return (
    <div className="space-y-4">
      <div ref={scroll.ref} className="org-settings-users-table-wrap table-scroll-fade table-scroll-fade-end" {...scroll.fadeProps}>
        <table className="org-settings-users-table jobs-table" aria-label="Orchestrations">
          <SettingsTableHead
            table={table}
            trailing={
              <>
                <th className="jobs-th-plain">Schedule</th>
                <th className="jobs-th-plain text-right">Run</th>
              </>
            }
          />
          <tbody>
            {table.shown.length === 0 && <SettingsTableNoMatch colSpan={JOB_COLUMNS.length + 2} noun="orchestrations" />}
            {table.paged.pageRows.map((job) => (
              <tr key={job.key} data-job={job.key} className="jobs-row group" onClick={() => onSelect(job)}>
                <td className="jobs-name-cell">
                  <span className="jobs-name">
                    <span className="jobs-name-icon" aria-hidden="true">
                      <JobIcon job={job} />
                    </span>
                    <span className="jobs-name-text">
                      {/* The row opens on a click; the name is its keyboard way in. */}
                      {/* The name alone: the description shows on its page (and on hover). */}
                      <button
                        type="button"
                        className="jobs-name-title"
                        title={job.description ? `${job.name}\n${job.description}` : job.name}
                        onClick={(event) => {
                          event.stopPropagation();
                          onSelect(job);
                        }}
                      >
                        {job.name}
                      </button>
                    </span>
                  </span>
                </td>
                <td>
                  <span className="flex flex-wrap items-center gap-1">
                    <Badge>{KIND_LABELS[jobKind(job)]}</Badge>
                    {job.location === 'remote' && (
                      <Badge variant="info" title={`${job.instances} live instance(s)`}>
                        remote{job.instances > 1 ? ` ×${job.instances}` : ''}
                      </Badge>
                    )}
                  </span>
                </td>
                <td>
                  <TriggersCell job={job} />
                </td>
                <td>
                  <RunStrip runs={job.recent} slots={10} onOpen={onOpenRun} />
                </td>
                <td className="jobs-last-run" title={lastRunAt(job) === null ? undefined : absoluteTime(job.last_run?.started_at ?? job.last_run?.fired_at, tz)}>
                  {lastRunAt(job) === null ? (
                    <span className="data-muted">Never</span>
                  ) : (
                    shortTime(lastRunAt(job)!, tz)
                  )}
                </td>
                <td className="jobs-last-run" data-next-run="" title={nextRunAt(job) === null ? undefined : absoluteTime(job.next_at, tz)}>
                  {nextRunAt(job) === null ? '' : shortTime(nextRunAt(job)!, tz)}
                </td>
                <td onClick={(event) => event.stopPropagation()}>
                  {triggerClass(job) === 'automation' ? (
                    <ScheduleSwitch
                      job={job}
                      disabled={!onPause || !(canPause?.(job) ?? false) || pausing === job.key}
                      onChange={() => onPause?.(job)}
                    />
                  ) : (
                    <span className="data-muted">—</span>
                  )}
                </td>
                <td className="text-right" onClick={(event) => event.stopPropagation()}>
                  {runnable(job) && onStop && activeRun(job) ? (
                    <Button
                      variant="destructive"
                      size="sm"
                      onClick={() => onStop(activeRun(job)!)}
                      aria-label={`Stop ${job.name}`}
                      data-stop={job.key}
                    >
                      <Square size={12} aria-hidden="true" /> Stop
                    </Button>
                  ) : runnable(job) ? (
                    <Button variant="secondary" size="sm" onClick={() => onRun(job)} aria-label={`Run ${job.name} now`}>
                      <Play size={13} aria-hidden="true" /> Run
                    </Button>
                  ) : (
                    <span className="data-muted" title="You may not start it here">—</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <TablePager total={table.shown.length} paged={table.paged} />
    </div>
  );
}
