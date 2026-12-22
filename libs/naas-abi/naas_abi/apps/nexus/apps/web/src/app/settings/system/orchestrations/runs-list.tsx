'use client';

/** Runs, newest first: status, job, trigger, when, how long. */
import { useMemo } from 'react';
import { ListChecks } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { absoluteTime } from '../data/data-model';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { SettingsFilterSelect } from '@/components/settings/settings-ui';
import { RelativeTime } from '../data/data-ui';
import { moduleLabel, startDelay, formatMs } from './jobs-model';
import type { RunSummary } from './jobs-types';
import { RunDuration, RunStatus, TriggerTag } from './jobs-ui';
import { useTimeZone } from './time-zone';

/** Each is named by `settings.platform.system.orchestrations.runsList.filters.<id>`. */
export const STATUS_FILTERS: { id: 'all' | 'active' | 'failed' | 'succeeded' | 'cancelled' | 'skipped'; statuses: string[] }[] = [
  { id: 'all', statuses: [] },
  { id: 'active', statuses: ['RUNNING', 'RETRYING'] },
  { id: 'failed', statuses: ['FAILED', 'TIMED_OUT'] },
  { id: 'succeeded', statuses: ['SUCCEEDED'] },
  { id: 'cancelled', statuses: ['CANCELLED'] },
  // "All" leaves these out (the API hides SKIPPED without a status filter).
  { id: 'skipped', statuses: ['SKIPPED'] },
];

/** The runs' status picker, a dropdown as the other Settings filters. */
export function StatusSelect({ value, onChange }: { value: string[]; onChange: (statuses: string[]) => void }) {
  const t = useTranslations('settings.platform.system.orchestrations.runsList');
  const tc = useTranslations('common');
  const active = STATUS_FILTERS.find((f) => f.statuses.join(',') === value.join(','))?.id ?? 'all';
  const options = useMemo(() => STATUS_FILTERS.map((f) => ({ value: f.id, label: t(`filters.${f.id}`) })), [t]);
  return (
    <SettingsFilterSelect
      label={tc('status')}
      value={active}
      onChange={(id) => onChange(STATUS_FILTERS.find((f) => f.id === id)?.statuses ?? [])}
      options={options}
    />
  );
}

export function RunsList({
  runs,
  selected,
  showJob,
  loading,
  onOpen,
}: {
  runs: RunSummary[] | null;
  selected: string | null;
  showJob: boolean;
  loading?: boolean;
  onOpen: (run: RunSummary) => void;
}) {
  const t = useTranslations('settings.platform.system.orchestrations.runsList');
  const tCommon = useTranslations('common');
  const tz = useTimeZone();
  if (runs === null) return <Loading />;
  if (!runs.length) {
    return (
      <EmptyState
        icon={<ListChecks size={22} strokeWidth={1.5} />}
        title={loading ? t('loading') : t('noMatch')}
        description={t('description')}
      />
    );
  }
  return (
    <div className={`runs-list${showJob ? ' runs-list-with-job' : ''}`} role="listbox" aria-label={t('label')}>
      <div className="runs-head" aria-hidden="true">
        <span>{tCommon('status')}</span>
        {showJob && <span>{t('job')}</span>}
        <span>{t('run')}</span>
        <span>{t('trigger')}</span>
        <span>{t('started')}</span>
        <span className="data-align-end">{tCommon('duration')}</span>
        <span className="data-align-end">{t('attempt')}</span>
      </div>
      {runs.map((run) => {
        const delay = startDelay(run);
        return (
          <div
            key={run.key}
            role="option"
            aria-selected={selected === run.key}
            tabIndex={-1}
            data-run={run.key}
            className={`runs-row${selected === run.key ? ' runs-row-selected' : ''}`}
            onClick={() => onOpen(run)}
          >
            <span>
              <RunStatus status={run.status} />
            </span>
            {showJob && (
              <span className="runs-job">
                <span className="runs-job-name">{run.job}</span>
                <span className="data-muted" title={run.module_id}>
                  {moduleLabel(run.module_id)}
                </span>
              </span>
            )}
            <span className="data-mono runs-id" title={run.run_id}>
              {run.run_id}
            </span>
            <span>
              <TriggerTag kind={run.trigger.kind} />
            </span>
            <span className="runs-when" title={absoluteTime(run.started_at ?? run.fired_at, tz)}>
              <RelativeTime iso={run.started_at ?? run.fired_at} />
              {delay !== null && delay >= 1000 && <span className="data-muted">{t('waited', { delay: formatMs(delay) })}</span>}
            </span>
            <span className="data-align-end">
              <RunDuration run={run} />
            </span>
            <span className={`data-align-end data-num${run.attempt > 1 ? ' runs-retried' : ''}`}>
              {run.attempt}/{run.max_attempts}
            </span>
          </div>
        );
      })}
    </div>
  );
}
