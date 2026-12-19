'use client';

/**
 * One orchestration, under the page's header (its name, a way back and Run now): its
 * schedule and next ticks, its health and what runs now, its configuration, and its runs.
 */
import { AlertTriangle, ChevronRight, Clock, Hand, Radio, type LucideIcon } from 'lucide-react';
import { Card as KitCard } from '@/components/ui/card';
import { Notice } from '@/components/ui/notice';
import { RelativeTime } from '../data/data-ui';
import { JsonTree } from '../data/viewers/json-tree';
import { FAILED, autoPauseReason, formatMs, health, isWorkflow, statusLabel } from './jobs-model';
import type { JobView, RunSummary } from './jobs-types';
import { Countdown, RunStrip } from './jobs-ui';
import { RunsTable } from './runs-table';
import { useTimeZone } from './time-zone';

const KIND_ICONS: Record<string, LucideIcon> = { cron: Clock, every: Clock, event: Radio };

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <KitCard title={title} bodyClassName="flex flex-col gap-2.5">
      {children}
    </KitCard>
  );
}

function Stat({ label, value, title }: { label: string; value: React.ReactNode; title?: string }) {
  return (
    <div title={title}>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

export function JobDetail({
  job,
  runs,
  selectedRun,
  onOpenRun,
}: {
  job: JobView;
  runs: RunSummary[] | null;
  selectedRun: string | null;
  onOpenRun: (run: RunSummary) => void;
}) {
  const h = health(job.recent);
  const tz = useTimeZone();
  return (
    <div className="job-detail">
      {job.last_run && FAILED.includes(job.last_run.status) && (
        <Notice tone="error" icon={<AlertTriangle size={14} aria-hidden="true" />}>
          <div className="flex items-start gap-2">
            <span className="job-last-failure">
              Last run {statusLabel(job.last_run.status).toLowerCase()} <RelativeTime iso={job.last_run.started_at} />
              {job.last_run.error && <code className="data-mono">{job.last_run.error}</code>}
            </span>
            <button type="button" className="data-text-button" onClick={() => job.last_run && onOpenRun(job.last_run)}>
              Open the run
            </button>
          </div>
        </Notice>
      )}

      {job.paused && job.pause?.automatic && (
        <p className="job-last-skipped" data-auto-paused="">
          Paused automatically after {autoPauseReason(job.pause, tz)}. A test run every few hours resumes it once it
          succeeds.
        </p>
      )}

      {job.last_skipped && (
        <p className="job-last-skipped">
          Last had nothing to do <RelativeTime iso={job.last_skipped.finished_at ?? job.last_skipped.started_at} />
          {job.last_skipped.skip_reason && <>: {job.last_skipped.skip_reason}</>}
        </p>
      )}

      <div className="job-cards">
        <Card title="Schedule">
          {job.triggers.length ? (
            <ul className="job-triggers">
              {job.triggers.map((t, i) => {
                const Icon = KIND_ICONS[t.kind] ?? Clock;
                return (
                  <li key={i} className="job-trigger">
                    <Icon size={14} aria-hidden="true" className="job-trigger-icon" />
                    <div className="job-trigger-body">
                      <p className="job-trigger-summary">{t.summary}</p>
                      <p className="job-trigger-spec">
                        <code className="data-mono">{t.spec}</code>
                        {t.time_zone && <span className="data-muted"> · {t.time_zone}</span>}
                      </p>
                      {t.input && (
                        <p className="job-trigger-input" title="Each tick starts the run with this input">
                          <span className="data-muted">input </span>
                          <code className="data-mono">{JSON.stringify(t.input)}</code>
                        </p>
                      )}
                    </div>
                    {t.kind !== 'event' && (
                      <span className="job-trigger-next">
                        <span className="data-muted">next</span>
                        <Countdown iso={t.next_at} />
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="job-card-empty">
              <Hand size={14} aria-hidden="true" /> No trigger: runs only when started (Run now, the SDK, or another job).
            </p>
          )}
        </Card>
        <Card title="Health">
          <div className="job-health">
            <span className={`job-health-rate${h.rate !== null && h.rate < 0.8 ? ' job-health-bad' : ''}`}>
              {h.rate === null ? '—' : `${Math.round(h.rate * 100)}%`}
            </span>
            <span className="data-muted">
              {h.total ? `success over the last ${h.total} finished` : 'no finished run yet'}
            </span>
          </div>
          <RunStrip runs={job.recent} onOpen={onOpenRun} />
          <dl className="job-stats">
            <Stat label="Failures" value={h.failed} />
            <Stat label="Avg duration" value={formatMs(h.averageMs)} />
            <Stat label="Running" value={job.running} />
            <Stat label="Queued" value={job.queued ?? '—'} />
            <Stat
              label="Picked up"
              value={job.in_flight ?? '—'}
              title="Triggers a host took and has not finished or acknowledged yet"
            />
          </dl>
        </Card>
      </div>

      <details className="job-config">
        <summary>
          <ChevronRight size={14} aria-hidden="true" className="job-config-chevron" />
          Configuration
        </summary>
        <dl className="job-stats">
          <Stat label="Runs at once" value={job.max_concurrency} />
          <Stat label="Attempts" value={job.max_attempts} />
          <Stat label="Timeout" value={job.timeout_seconds ? formatMs(job.timeout_seconds * 1000) : 'none'} />
          <Stat
            label="Runs on"
            value={job.location === 'remote' ? `remote · ${job.instances} instance${job.instances === 1 ? '' : 's'}` : 'engine'}
          />
        </dl>
      </details>

      {isWorkflow(job) && (
        <div className="job-cards job-schemas">
          <Card title="Input schema">
            {job.input_schema ? (
              <JsonTree value={job.input_schema} depth={1} toolbar={false} />
            ) : (
              <p className="job-card-empty">Declares none: the input is any JSON object.</p>
            )}
          </Card>
          <Card title="Output schema">
            {job.output_schema ? (
              <JsonTree value={job.output_schema} depth={1} toolbar={false} />
            ) : (
              <p className="job-card-empty">Declares none.</p>
            )}
          </Card>
        </div>
      )}

      <section className="job-runs" aria-label="Runs">
        <div className="job-runs-head">
          <h3 className="job-card-title">Runs</h3>
        </div>
        <RunsTable runs={runs} selected={selectedRun} showJob={false} onOpen={onOpenRun} />
      </section>
    </div>
  );
}
