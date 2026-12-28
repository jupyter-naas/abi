'use client';

/**
 * One orchestration, under the page's header (its name, a way back and Run now): its
 * schedule and next ticks, its health and what runs now, its configuration, and its runs.
 */
import { AlertTriangle, ChevronRight, Clock, Hand, Radio, type LucideIcon } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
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
  const t = useTranslations('settings.platform.system.orchestrations.detail');
  const text = useText();
  const format = useFormatter();
  const h = health(job.recent);
  const tz = useTimeZone();
  return (
    <div className="job-detail">
      {job.last_run && FAILED.includes(job.last_run.status) && (
        <Notice tone="error" icon={<AlertTriangle size={14} aria-hidden="true" />}>
          <div className="flex items-start gap-2">
            <span className="job-last-failure">
              {t('lastRun', { status: text(statusLabel(job.last_run.status)).toLowerCase() })} <RelativeTime iso={job.last_run.started_at} />
              {job.last_run.error && <code className="data-mono">{job.last_run.error}</code>}
            </span>
            <button type="button" className="data-text-button" onClick={() => job.last_run && onOpenRun(job.last_run)}>
              {t('openRun')}
            </button>
          </div>
        </Notice>
      )}

      {job.paused && job.pause?.automatic && (
        <p className="job-last-skipped" data-auto-paused="">
          {t('autoPaused', { reason: text(autoPauseReason(job.pause, tz)) })}
        </p>
      )}

      {job.last_skipped && (
        <p className="job-last-skipped">
          {t('lastSkipped')} <RelativeTime iso={job.last_skipped.finished_at ?? job.last_skipped.started_at} />
          {job.last_skipped.skip_reason && <>: {job.last_skipped.skip_reason}</>}
        </p>
      )}

      <div className="job-cards">
        <Card title={t('schedule')}>
          {job.triggers.length ? (
            <ul className="job-triggers">
              {job.triggers.map((trigger, i) => {
                const Icon = KIND_ICONS[trigger.kind] ?? Clock;
                return (
                  <li key={i} className="job-trigger">
                    <Icon size={14} aria-hidden="true" className="job-trigger-icon" />
                    <div className="job-trigger-body">
                      <p dir="auto" className="job-trigger-summary own-direction">{trigger.summary}</p>
                      <p className="job-trigger-spec">
                        <code className="data-mono">{trigger.spec}</code>
                        {trigger.time_zone && <span className="data-muted"> · {trigger.time_zone}</span>}
                      </p>
                      {trigger.input && (
                        <p className="job-trigger-input" title={t('tickInput')}>
                          <span className="data-muted">{t('input')} </span>
                          <code className="data-mono">{JSON.stringify(trigger.input)}</code>
                        </p>
                      )}
                    </div>
                    {trigger.kind !== 'event' && (
                      <span className="job-trigger-next">
                        <span className="data-muted">{t('next')}</span>
                        <Countdown iso={trigger.next_at} />
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="job-card-empty">
              <Hand size={14} aria-hidden="true" /> {t('noTrigger')}
            </p>
          )}
        </Card>
        <Card title={t('health')}>
          <div className="job-health">
            <span className={`job-health-rate${h.rate !== null && h.rate < 0.8 ? ' job-health-bad' : ''}`}>
              {h.rate === null ? '—' : format.number(h.rate, { style: 'percent', maximumFractionDigits: 0 })}
            </span>
            <span className="data-muted">
              {h.total ? t('successOver', { count: h.total }) : t('noFinished')}
            </span>
          </div>
          <RunStrip runs={job.recent} onOpen={onOpenRun} />
          <dl className="job-stats">
            <Stat label={t('failures')} value={h.failed} />
            <Stat label={t('avgDuration')} value={formatMs(h.averageMs)} />
            <Stat label={t('running')} value={job.running} />
            <Stat label={t('queued')} value={job.queued ?? '—'} />
            <Stat
              label={t('pickedUp')}
              value={job.in_flight ?? '—'}
              title={t('pickedUpTitle')}
            />
          </dl>
        </Card>
      </div>

      <details className="job-config">
        <summary>
          <ChevronRight size={14} aria-hidden="true" className="job-config-chevron" />
          {t('configuration')}
        </summary>
        <dl className="job-stats">
          <Stat label={t('runsAtOnce')} value={job.max_concurrency} />
          <Stat label={t('attempts')} value={job.max_attempts} />
          <Stat label={t('timeout')} value={job.timeout_seconds ? formatMs(job.timeout_seconds * 1000) : t('none')} />
          <Stat
            label={t('runsOn')}
            value={job.location === 'remote' ? t('remote', { count: job.instances }) : t('engine')}
          />
        </dl>
      </details>

      {isWorkflow(job) && (
        <div className="job-cards job-schemas">
          <Card title={t('inputSchema')}>
            {job.input_schema ? (
              <JsonTree value={job.input_schema} depth={1} toolbar={false} />
            ) : (
              <p className="job-card-empty">{t('inputNone')}</p>
            )}
          </Card>
          <Card title={t('outputSchema')}>
            {job.output_schema ? (
              <JsonTree value={job.output_schema} depth={1} toolbar={false} />
            ) : (
              <p className="job-card-empty">{t('outputNone')}</p>
            )}
          </Card>
        </div>
      )}

      <section className="job-runs" aria-label={t('runs')}>
        <div className="job-runs-head">
          <h3 className="job-card-title">{t('runs')}</h3>
        </div>
        <RunsTable runs={runs} selected={selectedRun} showJob={false} onOpen={onOpenRun} />
      </section>
    </div>
  );
}
