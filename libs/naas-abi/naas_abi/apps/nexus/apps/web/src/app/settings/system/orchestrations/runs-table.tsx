'use client';

/**
 * Runs, newest first, as a Settings table: status, orchestration, run, trigger, when, how long,
 * attempts. A row opens its run. The feed pages from the server (Load older runs), so its order
 * is the feed's: no column sorts it.
 */
import { ListChecks } from 'lucide-react';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import '@/app/organizations/[orgId]/settings/users/users.css';
import { absoluteTime } from '../data/data-model';
import { RelativeTime } from '../data/data-ui';
import { formatMs, moduleLabel, startDelay } from './jobs-model';
import type { RunSummary } from './jobs-types';
import { RunDuration, RunStatus, TriggerTag } from './jobs-ui';

export function RunsTable({
  runs,
  selected,
  showJob,
  onOpen,
}: {
  runs: RunSummary[] | null;
  selected: string | null;
  showJob: boolean;
  onOpen: (run: RunSummary) => void;
}) {
  if (runs === null) return <Loading />;
  if (!runs.length) {
    return (
      <EmptyState
        framed
        icon={<ListChecks size={22} strokeWidth={1.5} />}
        title="No runs match"
        description="Runs appear here as soon as a host picks up a trigger: a schedule tick, an event, or Run now."
      />
    );
  }
  return (
    <div className="org-settings-users-table-wrap">
      <table className="org-settings-users-table jobs-table runs-table" aria-label="Runs">
        <thead>
          <tr>
            <th className="jobs-th-plain">Status</th>
            {showJob && <th className="jobs-th-plain">Orchestration</th>}
            <th className="jobs-th-plain">Run</th>
            <th className="jobs-th-plain">Trigger</th>
            <th className="jobs-th-plain">Started</th>
            <th className="jobs-th-plain text-right">Duration</th>
            <th className="jobs-th-plain text-right">Attempt</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => {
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
                <td>
                  <RunStatus status={run.status} />
                </td>
                {showJob && (
                  <td>
                    <span className="jobs-name-text">
                      <button
                        type="button"
                        className="jobs-name-title"
                        onClick={(event) => {
                          event.stopPropagation();
                          onOpen(run);
                        }}
                      >
                        {run.job}
                      </button>
                      <span className="jobs-name-description" title={run.module_id}>
                        {moduleLabel(run.module_id)}
                      </span>
                    </span>
                  </td>
                )}
                <td className="data-mono runs-id" title={run.run_id}>
                  {run.run_id}
                </td>
                <td>
                  <TriggerTag kind={run.trigger.kind} />
                </td>
                <td className="runs-when" title={absoluteTime(run.started_at ?? run.fired_at)}>
                  <RelativeTime iso={run.started_at ?? run.fired_at} />
                  {delay !== null && delay >= 1000 && <span className="data-muted"> · waited {formatMs(delay)}</span>}
                </td>
                <td className="text-right">
                  <RunDuration run={run} />
                </td>
                <td className={`text-right data-num${run.attempt > 1 ? ' runs-retried' : ''}`}>
                  {run.attempt}/{run.max_attempts}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
