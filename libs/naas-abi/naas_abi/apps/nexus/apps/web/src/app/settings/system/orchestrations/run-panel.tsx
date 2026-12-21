'use client';

/** One run: how it was triggered, when it started and ended, its logs, data and trace. */
import { useEffect, useState } from 'react';
import { AlertTriangle, Hourglass, Play, ScrollText, Square, Waypoints, X } from 'lucide-react';
import type { Failure } from '../data/data-api';
import { absoluteTime } from '../data/data-model';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import { Hint, RelativeTime } from '../data/data-ui';
import { CopyButton } from '@/components/ui/copy-button';
import { JsonTree } from '../data/viewers/json-tree';
import type { TracesApi } from '../traces/traces-api';
import { TraceView } from '../traces/trace-view';
import { formatMs, isActive, moduleLabel, startDelay, truncatedResult, type TruncatedResult } from './jobs-model';
import type { RunDetail, RunSummary } from './jobs-types';
import { StepTimeline } from './run-steps';
import { RunDuration, RunStatus, TriggerTag } from './jobs-ui';
import { useTimeZone } from './time-zone';

type Tab = 'steps' | 'logs' | 'payload' | 'result' | 'trace';

function isEmpty(value: unknown): boolean {
  if (value === null || value === undefined || value === '') return true;
  if (typeof value === 'object') return Object.keys(value as object).length === 0;
  return false;
}

function Timeline({ run }: { run: RunSummary }) {
  const tz = useTimeZone();
  const delay = startDelay(run);
  const live = isActive(run.status);
  return (
    <ol className="run-timeline">
      <li className="run-step run-step-done">
        <span className="run-step-dot" aria-hidden="true" />
        <div>
          <p className="run-step-title">
            Triggered <TriggerTag kind={run.trigger.kind} />
          </p>
          <p className="run-step-meta">
            {run.fired_at ? (
              <>
                {absoluteTime(run.fired_at, tz)} · <RelativeTime iso={run.fired_at} />
              </>
            ) : (
              'Time not recorded'
            )}
            {run.trigger.scheduler && (
              <span className="data-mono run-step-scheduler" title={run.trigger.scheduler}>
                {run.trigger.scheduler}
              </span>
            )}
          </p>
        </div>
      </li>
      <li className={`run-step${run.started_at ? ' run-step-done' : ''}`}>
        <span className="run-step-dot" aria-hidden="true" />
        <div>
          <p className="run-step-title">
            Started{run.attempt > 1 ? ` · attempt ${run.attempt} of ${run.max_attempts}` : ''}
          </p>
          <p className="run-step-meta">
            {run.started_at ? absoluteTime(run.started_at, tz) : 'Waiting for a host'}
            {delay !== null && <> · waited {formatMs(delay)}</>}
            {run.instance && (
              <span className="data-mono run-step-scheduler" title={run.instance}>
                on {run.instance}
              </span>
            )}
          </p>
        </div>
      </li>
      <li className={`run-step${live ? ' run-step-live' : ' run-step-done'}`}>
        <span className="run-step-dot" aria-hidden="true" />
        <div>
          <p className="run-step-title">
            {live ? 'Running for ' : 'Finished · '}
            <RunDuration run={run} />
          </p>
          <p className="run-step-meta">{run.finished_at ? absoluteTime(run.finished_at, tz) : live ? 'Still running' : '—'}</p>
        </div>
      </li>
    </ol>
  );
}

function Logs({ lines }: { lines: string[] }) {
  if (!lines.length) {
    return (
      <EmptyState
        icon={<ScrollText size={22} strokeWidth={1.5} />}
        title="No log lines"
        description={
          <>
            Lines a job writes with <code className="data-mono">ctx.log(...)</code> show up here (up to 200 per run).
          </>
        }
      />
    );
  }
  return (
    <div className="run-logs">
      <div className="run-logs-toolbar">
        <span className="data-muted">{lines.length} lines</span>
        <span className="data-spacer" />
        <CopyButton value={lines.join('\n')} label="Copy logs" />
      </div>
      <ol className="run-logs-lines">
        {lines.map((line, i) => (
          <li key={i}>
            <span className="run-logs-number" aria-hidden="true">
              {i + 1}
            </span>
            <span className="run-logs-text">{line}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

/** A workflow's large result, cut by the API: its start, and what to do about it. */
function TruncatedResultView({ bytes, preview }: TruncatedResult) {
  return (
    <div className="run-result-cut">
      <Notice tone="warning">
        {bytes === undefined ? 'The result is too large to keep' : `The result is ${formatBytes(bytes)}`}: the first{' '}
        {formatBytes(preview.length)} are shown. A workflow should store large data in object storage and return a
        reference to it.
      </Notice>
      <pre className="data-text">{preview}</pre>
    </div>
  );
}

const formatBytes = (n: number) => (n >= 1024 ? `${(n / 1024).toFixed(n >= 10240 ? 0 : 1)} KB` : `${n} bytes`);

export function RunPanel({
  summary,
  detail,
  pending,
  failure,
  onClose,
  onCancel,
  onRerun,
  onOpenJob,
  onOpenChild,
  tracesApi,
  onOpenTrace,
  showTrace = true,
  canRun = true,
}: {
  summary: RunSummary | null;
  detail: RunDetail | null;
  /** Triggered from here and not picked up by a host yet. */
  pending: boolean;
  failure: Failure | null;
  onClose: () => void;
  onCancel: (run: RunSummary) => void;
  onRerun: (run: RunSummary, payload: unknown) => void;
  onOpenJob: (run: RunSummary) => void;
  /** Open a child run of a workflow step (its ``<module>/<run id>`` key). */
  onOpenChild: (key: string) => void;
  tracesApi: TracesApi;
  onOpenTrace: (traceId: string) => void;
  /** The Trace tab (the platform's traces: Platform Settings only). */
  showTrace?: boolean;
  /** Re-run and Cancel (a workspace user who may start the job). */
  canRun?: boolean;
}) {
  const run = detail ?? summary;
  // The tab the person picked; until then a workflow shows its steps and a job its logs.
  const [picked, setTab] = useState<Tab | null>(null);
  useEffect(() => setTab(null), [run?.key]);
  const workflow = detail?.workflow ?? null;
  const tab: Tab = picked ?? (workflow ? 'steps' : 'logs');

  if (pending && !run) {
    return (
      <aside className="data-inspector run-panel" aria-label="Selected run">
        <div className="data-inspector-loading">
          <EmptyState
            icon={<Hourglass size={22} strokeWidth={1.5} />}
            title="Queued"
            description="The trigger is on the bus; the run appears as soon as a host picks it up."
          />
        </div>
      </aside>
    );
  }
  if (!run) {
    return (
      <aside className="data-inspector run-panel" aria-label="Selected run">
        <div className="data-inspector-loading">
          {failure ? (
            <EmptyState
              icon={<AlertTriangle size={22} strokeWidth={1.5} />}
              title={failure.status === 404 ? 'Run not found' : 'Could not open the run'}
              description={failure.reason}
            />
          ) : (
            <Loading />
          )}
        </div>
      </aside>
    );
  }

  const tabs: { id: Tab; label: string; count?: number }[] = [
    ...(workflow ? [{ id: 'steps' as const, label: 'Steps', count: workflow.steps.length || undefined }] : []),
    { id: 'logs', label: 'Logs', count: detail?.logs.length || undefined },
    { id: 'payload', label: workflow ? 'Input' : 'Payload' },
    { id: 'result', label: run.status === 'SUCCEEDED' ? 'Result' : 'Output' },
    ...(showTrace ? [{ id: 'trace' as const, label: 'Trace' }] : []),
  ];
  const restricted = Boolean(detail?.restricted);

  return (
    <aside className={tab === 'trace' ? 'data-inspector run-panel run-panel-wide' : 'data-inspector run-panel'} aria-label="Selected run">
      <header className="data-inspector-header">
        <div className="data-inspector-top">
          <span className="data-inspector-icon">
            <Play size={17} aria-hidden="true" />
          </span>
          <div className="data-inspector-heading">
            <h3 className="data-inspector-title">
              <button type="button" className="data-link run-panel-job" onClick={() => onOpenJob(run)}>
                {run.job}
              </button>
            </h3>
            <div className="data-inspector-id">
              <code className="data-mono">{run.run_id}</code>
              <CopyButton value={run.key} label="Copy run key" />
            </div>
          </div>
          <Hint label="Close" shortcut="Esc">
            <Button variant="ghost" size="icon" aria-label="Close" className="run-panel-close" onClick={onClose}>
              <X size={16} aria-hidden="true" />
            </Button>
          </Hint>
        </div>
        <div className="data-inspector-facts">
          <RunStatus status={run.status} />
          <span className="data-fact">
            <span className="data-fact-label">Module</span>
            <span className="data-fact-value" title={run.module_id}>
              {moduleLabel(run.module_id)}
            </span>
          </span>
          <span className="data-fact">
            <span className="data-fact-label">Attempt</span>
            <span className="data-fact-value">
              {run.attempt}/{run.max_attempts}
            </span>
          </span>
          {run.attempt > 1 && <Badge variant="warning">retried</Badge>}
        </div>
        <Timeline run={run} />
        {run.status === 'SKIPPED' && (
          <Notice tone="info">Nothing to do{run.skip_reason ? `: ${run.skip_reason}` : ''}</Notice>
        )}
        {run.error && (
          <Notice tone="error" icon={<AlertTriangle size={14} aria-hidden="true" />}>
            <span className="run-error">{run.error}</span>
          </Notice>
        )}
        {restricted ? (
          <Notice tone="info" className="mt-3">
            Its input, result and logs are shown to whoever started it, and to whoever may read every run of it.
          </Notice>
        ) : (
          <Tabs label="Run views" className="mt-3" value={tab} onChange={setTab} items={tabs} />
        )}
      </header>
      <div className="data-inspector-body">
        {restricted ? null : !detail ? (
          <Loading />
        ) : tab === 'steps' && workflow ? (
          <StepTimeline run={run} workflow={workflow} onOpenChild={onOpenChild} />
        ) : tab === 'logs' ? (
          <Logs lines={detail.logs} />
        ) : tab === 'payload' ? (
          isEmpty(detail.payload) ? (
            <EmptyState
              icon={<ScrollText size={22} strokeWidth={1.5} />}
              title={workflow ? 'Empty input' : 'Empty payload'}
              description={workflow ? 'This run was started with no input.' : 'Schedules send none; Run now and events may.'}
            />
          ) : (
            <JsonTree value={detail.payload} />
          )
        ) : tab === 'result' ? (
          isEmpty(detail.result) ? (
            <EmptyState
              icon={<ScrollText size={22} strokeWidth={1.5} />}
              title={run.status === 'SUCCEEDED' ? 'No result returned' : 'No output'}
              description={
                run.status === 'SUCCEEDED'
                  ? 'The handler returned nothing (or None).'
                  : 'Only successful runs record what the handler returned.'
              }
            />
          ) : truncatedResult(detail.result) ? (
            <TruncatedResultView {...(truncatedResult(detail.result) as TruncatedResult)} />
          ) : typeof detail.result === 'object' ? (
            <JsonTree value={detail.result} />
          ) : (
            <pre className="data-text">{String(detail.result)}</pre>
          )
        ) : run.trace_id ? (
          <TraceView
            api={tracesApi}
            traceId={run.trace_id}
            compact
            uiUrl={detail.trace_url ? detail.trace_url.replace(/\/trace\/[^/]+$/, '') : null}
            onExpand={() => onOpenTrace(run.trace_id)}
            onOpenTrace={onOpenTrace}
          />
        ) : (
          <EmptyState
            icon={<Waypoints size={22} strokeWidth={1.5} />}
            title="No trace"
            description="Tracing was off when this run started, or its host predates trace recording."
          />
        )}
      </div>
      {canRun && (
      <footer className="data-inspector-actions">
        {!restricted && (
          <Hint label="Run the job again with the same payload">
            <Button variant="secondary" size="sm" onClick={() => onRerun(run, detail?.payload ?? {})}>
              <Play size={14} aria-hidden="true" /> Re-run
            </Button>
          </Hint>
        )}
        <span className="data-spacer" />
        {isActive(run.status) && !restricted && (
          <Hint label="Ask the host to stop it; the job sees ctx.cancelled">
            <Button variant="destructive-ghost" size="sm" onClick={() => onCancel(run)}>
              <Square size={13} aria-hidden="true" /> Cancel
            </Button>
          </Hint>
        )}
      </footer>
      )}
    </aside>
  );
}
