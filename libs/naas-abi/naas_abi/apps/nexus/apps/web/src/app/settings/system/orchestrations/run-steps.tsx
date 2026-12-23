'use client';

/** A workflow run's steps on one time axis: status, attempts, timing, errors, child runs. */
import { ArrowUpRight, ListOrdered, Waypoints } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { ltrText } from '@/i18n/bidi';
import { absoluteTime } from '../data/data-model';
import { Badge } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { useNow } from '../data/data-ui';
import { durationText, formatMs, isActive, stepBars } from './jobs-model';
import type { RunSummary, WorkflowDetail } from './jobs-types';
import { RunStatus } from './jobs-ui';
import { useTimeZone } from './time-zone';

export function StepTimeline({
  run,
  workflow,
  onOpenChild,
}: {
  run: RunSummary;
  workflow: WorkflowDetail;
  /** Open a child run (its ``<module>/<run id>`` key). */
  onOpenChild: (key: string) => void;
}) {
  const t = useTranslations('settings.platform.system.orchestrations.steps');
  const tz = useTimeZone();
  const live = isActive(run.status) || workflow.steps.some((s) => s.status === 'RUNNING');
  const now = useNow(live ? 1000 : 60_000);
  if (!workflow.steps.length) {
    return (
      <EmptyState
        icon={<ListOrdered size={22} strokeWidth={1.5} />}
        title={t('none')}
        description={isActive(run.status) ? t('noneActive') : t('noneDone')}
      />
    );
  }
  return (
    <div className="steps">
      {workflow.truncated && (
        <Notice tone="warning">{t('truncated', { count: workflow.steps.length })}</Notice>
      )}
      <ol className="steps-list" aria-label={t('label')}>
        {stepBars(workflow.steps, now).map(({ step, offsetMs, durationMs, left, width }) => (
          <li key={step.key} className="step-row" data-step={step.key}>
            <div className="step-head">
              <RunStatus status={step.status} />
              <code className="step-key data-mono" title={step.key}>
                {step.key}
              </code>
              {step.kind === 'call' && (
                <Badge variant="info" title={t('callTitle')}>
                  {t('call')}
                </Badge>
              )}
              {step.attempt > 1 && <Badge variant="warning">{t('attempt', { attempt: step.attempt })}</Badge>}
              <span className="step-time data-num" title={step.started_at ? absoluteTime(step.started_at, tz) : undefined}>
                {offsetMs === null ? '—' : ltrText(`+${durationText(offsetMs)}`)} · {formatMs(durationMs)}
              </span>
            </div>
            {/* A waterfall on a time axis: left to right in every language (#2241, D4). */}
            <div className="step-bar" dir="ltr" aria-hidden="true">
              <span className={`step-bar-fill step-bar-${step.status.toLowerCase()}`} style={{ left: `${left}%`, width: `${width}%` }} />
            </div>
            {step.child && (
              <button type="button" className="data-link step-child" onClick={() => step.child && onOpenChild(step.child.key)}>
                <Waypoints size={12} aria-hidden="true" /> {step.child.workflow}
                <span className="data-mono"> {step.child.run_id}</span>
                <ArrowUpRight size={12} aria-hidden="true" />
              </button>
            )}
            {step.error && <p className="step-error">{step.error}</p>}
          </li>
        ))}
      </ol>
    </div>
  );
}
