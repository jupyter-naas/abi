'use client';

/**
 * Runs as a Settings table: a search, columns that sort and filter (the values found as facets),
 * pages of 20; newest first, the status last. A row opens its run. The table holds the runs read
 * so far (Load older runs reads more from the server).
 */
import { useCallback, useEffect } from 'react';
import { ListChecks } from 'lucide-react';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { SettingsTableToolbar } from '@/components/settings/settings-ui';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
  type SettingsColumn,
  type SettingsTable,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { useTableScrollFade } from '@/components/database-view/table-scroll';
import '@/app/organizations/[orgId]/settings/users/users.css';
import { absoluteTime } from '../data/data-model';
import { formatMs, moduleLabel, runDuration, startDelay, statusLabel, triggerLabel } from './jobs-model';
import { JobIcon, shortTime } from './jobs-table';
import type { JobView, RunSummary } from './jobs-types';
import { RunDuration, RunStatus } from './jobs-ui';
import { useTimeZone } from './time-zone';

export type RunColumn = 'job' | 'module' | 'run' | 'trigger' | 'started' | 'duration' | 'attempt' | 'status';

// Starting widths (the table's layout is fixed: a column is widened by dragging its header).
// No Module nor Run (id) column: the search still finds both, a run opens on a click.
const ALL_COLUMNS: SettingsColumn<RunColumn>[] = [
  { id: 'job', label: 'Orchestration', className: 'w-[36%]' },
  { id: 'trigger', label: 'Type', className: 'w-[12%]' },
  { id: 'started', label: 'Started', className: 'w-[16%]' },
  { id: 'duration', label: 'Duration', className: 'w-[12%]' },
  { id: 'attempt', label: 'Attempt', className: 'w-[10%]' },
  { id: 'status', label: 'Status', className: 'w-[14%]' },
];

/** The columns: the orchestration's only where runs of several are listed. */
export function runColumns(showJob: boolean): SettingsColumn<RunColumn>[] {
  return showJob ? ALL_COLUMNS : ALL_COLUMNS.filter((c) => c.id !== 'job');
}

const at = (run: RunSummary) => Date.parse(run.started_at ?? run.fired_at ?? '') || 0;

/** When it started (or fired, queued), as a date and time ("Dec 1, 13:20"); — before. */
function startedText(run: RunSummary, tz?: string): string {
  const when = at(run);
  return when ? shortTime(when, tz) : '—';
}

export function runCellValues(run: RunSummary, column: RunColumn, tz?: string): string[] {
  switch (column) {
    case 'job':
      return [run.job];
    case 'module':
      return [moduleLabel(run.module_id)];
    case 'run':
      return [run.run_id];
    case 'trigger':
      return [triggerLabel(run.trigger.kind)];
    case 'started':
      return [absoluteTime(run.started_at ?? run.fired_at, tz)];
    case 'duration':
      return [formatMs(runDuration(run))];
    case 'attempt':
      return [`${run.attempt}/${run.max_attempts}`];
    case 'status':
      return [statusLabel(run.status)];
  }
}

function runSortValue(run: RunSummary, column: RunColumn): string | number {
  if (column === 'started') return at(run);
  if (column === 'duration') return runDuration(run) ?? -1;
  if (column === 'attempt') return run.attempt;
  return runCellValues(run, column).join(', ');
}

const runSearchTexts = (run: RunSummary) => [run.job, run.module_id, run.run_id, statusLabel(run.status), run.error];

/** The table state over the runs read: the newest first. */
export function useRunsTable(
  runs: RunSummary[] | null,
  showJob: boolean,
  tz?: string,
): SettingsTable<RunSummary, RunColumn> {
  // Facets in the page's timezone (the Started column's dates).
  const cellValues = useCallback((run: RunSummary, column: RunColumn) => runCellValues(run, column, tz), [tz]);
  return useSettingsTable({
    rows: runs ?? [],
    columns: runColumns(showJob),
    cellValues,
    searchTexts: runSearchTexts,
    sortValue: runSortValue,
    initialSort: 'started',
    initialSortDir: 'desc',
  });
}

export function RunsTable({
  runs,
  selected,
  showJob,
  onOpen,
  jobs = [],
  onCount,
}: {
  runs: RunSummary[] | null;
  selected: string | null;
  showJob: boolean;
  onOpen: (run: RunSummary) => void;
  /** The orchestrations the runs are of: each name wears its kind's icon, as in Jobs. */
  jobs?: JobView[];
  /** Told the rows the table shows (search and filters applied) and how many runs there are. */
  onCount?: (shown: number, total: number) => void;
}) {
  const tz = useTimeZone();
  const table = useRunsTable(runs, showJob, tz);
  // The page's count: the rows the search and the column filters keep, of all the runs.
  const shown = table.shown.length;
  const total = runs?.length ?? 0;
  useEffect(() => {
    if (runs !== null) onCount?.(shown, total);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a callback the page remakes each render
  }, [shown, total, runs === null]);
  const scroll = useTableScrollFade(Boolean(runs?.length));
  const byKey = new Map(jobs.map((j) => [j.key, j]));
  if (runs === null) return <Loading />;
  if (!runs.length) {
    return (
      <EmptyState
        framed
        icon={<ListChecks size={22} strokeWidth={1.5} />}
        title="No runs yet"
        description="Runs appear here as soon as a host picks up a trigger: a schedule tick, an event, or Run now."
      />
    );
  }
  const columns = table.columns;
  return (
    <div className="space-y-4">
      <SettingsTableToolbar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search runs..."
        meta={<SettingsTableClear table={table} />}
      />
      <div ref={scroll.ref} className={`org-settings-users-table-wrap table-scroll-fade${showJob ? ' table-scroll-fade-end' : ''}`} {...scroll.fadeProps}>
        <table className={`org-settings-users-table jobs-table runs-table${showJob ? ' runs-table-by-job' : ''}`} aria-label="Runs">
          <SettingsTableHead table={table} />
          <tbody>
            {table.shown.length === 0 && <SettingsTableNoMatch colSpan={columns.length} noun="runs" />}
            {table.paged.pageRows.map((run) => {
              const delay = startDelay(run);
              const isSelected = selected === run.key;
              return (
                <tr
                  key={run.key}
                  data-run={run.key}
                  aria-selected={isSelected}
                  className={`jobs-row${isSelected ? ' runs-table-selected' : ''}`}
                  onClick={() => onOpen(run)}
                >
                  {showJob && (
                    <td>
                      <span className="jobs-name runs-name">
                        {byKey.has(`${run.module_id}/${run.job}`) && (
                          <span className="jobs-name-icon" aria-hidden="true" data-run-icon="">
                            <JobIcon job={byKey.get(`${run.module_id}/${run.job}`)!} />
                          </span>
                        )}
                        <button
                          type="button"
                          className="jobs-name-title runs-cell-text"
                          title={run.job}
                          onClick={(event) => {
                            event.stopPropagation();
                            onOpen(run);
                          }}
                        >
                          {run.job}
                        </button>
                      </span>
                    </td>
                  )}
                  <td>{triggerLabel(run.trigger.kind)}</td>
                  <td
                    className="runs-when"
                    title={`${absoluteTime(run.started_at ?? run.fired_at, tz)}${delay !== null && delay >= 1000 ? ` · waited ${formatMs(delay)}` : ''}`}
                  >
                    {startedText(run, tz)}
                  </td>
                  <td>
                    <RunDuration run={run} />
                  </td>
                  <td className={`data-num${run.attempt > 1 ? ' runs-retried' : ''}`}>
                    {run.attempt}/{run.max_attempts}
                  </td>
                  <td>
                    <RunStatus status={run.status} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <TablePager total={table.shown.length} paged={table.paged} />
    </div>
  );
}
