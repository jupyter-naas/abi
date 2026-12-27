'use client';

/**
 * The table page's Lineage tab (#1688): the module that publishes the table's namespace and
 * its Orchestrations jobs, each with how it starts, its last run and a link to it. The link
 * is namespace → module → jobs (`dataset-lineage-model`): nothing records which job wrote
 * which table. Both pages add it with `useLineageTab`, over the jobs they already read for
 * the freshness badge (`useNamespaceJobs`). In a workspace those are the jobs IAM lets the
 * person see there (the server filters them).
 */
import { useMemo, type MouseEvent } from 'react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { CalendarClock, ListTree, Network, Workflow } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { useOrgTimeZone } from '@/app/settings/system/orchestrations/time-zone';
import { formatMs } from '@/app/settings/system/orchestrations/jobs-model';
import { RunStatus } from '@/app/settings/system/orchestrations/jobs-ui';
import { useText } from '@/i18n/message';
import { formatAbsolute, formatUpdated, useDatasetsFormat } from './datasets-format';
import {
  isScheduledJob,
  jobNextAt,
  orchestrationsModuleHref,
  readableModule,
  triggersSummary,
  type DatasetJob,
  type NamespaceLineage,
} from './dataset-lineage-model';
import type { DatasetTableTab } from './dataset-table-page';
import type { NamespaceJobs } from './use-namespace-jobs';
import type { DatasetsScope } from './datasets-types';
import './dataset-lineage.css';

/** What the Lineage tab shows: loading, Orchestrations unavailable, or the namespace's lineage. */
export type LineageState =
  | { status: 'loading' }
  | { status: 'unavailable' }
  | { status: 'ready'; lineage: NamespaceLineage };

/** The Lineage tab's state from the page's jobs: no jobs read (refused, feature off) is unavailable. */
export function lineageState(jobs: Pick<NamespaceJobs, 'jobs' | 'loading' | 'lineageFor'>, namespace: string): LineageState {
  if (jobs.loading) return { status: 'loading' };
  if (jobs.jobs === null) return { status: 'unavailable' };
  return { status: 'ready', lineage: jobs.lineageFor(namespace) };
}

/** A module's readable name, the whole id on hover when shortened. */
export function ModuleName({ moduleId }: { moduleId: string }) {
  const { label, full } = readableModule(moduleId);
  return (
    <span className="dataset-lineage-module" title={full ?? undefined} data-module={moduleId}>
      {label}
    </span>
  );
}

/** Client-side navigation for an in-app link, the browser's own on a modified click. */
function useNavigate() {
  const router = useRouter();
  return (event: MouseEvent<HTMLAnchorElement>, href: string) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
    event.preventDefault();
    router.push(href);
  };
}

function JobKindIcon({ job }: { job: DatasetJob }) {
  const t = useTranslations('datasets.lineage');
  if (job.kind === 'workflow') return <Workflow size={15} aria-label={t('workflow')} />;
  if (isScheduledJob(job)) return <CalendarClock size={15} aria-label={t('scheduledJob')} />;
  return <ListTree size={15} aria-label={t('job')} />;
}

function JobRow({ job, now, timeZone }: { job: DatasetJob; now?: number; timeZone?: string }) {
  const t = useTranslations('datasets.lineage');
  const text = useText();
  const format = useDatasetsFormat();
  const navigate = useNavigate();
  const next = jobNextAt(job);
  const run = job.lastRun;
  return (
    <li className="dataset-lineage-job" data-job={job.key}>
      <span className="dataset-lineage-job-icon">
        <JobKindIcon job={job} />
      </span>
      <span className="dataset-lineage-job-main">
        <a
          className="dataset-lineage-job-name"
          href={job.href}
          title={job.description ? `${job.name}\n${job.description}` : job.name}
          onClick={(event) => navigate(event, job.href)}
        >
          {job.name}
        </a>
        <span className="dataset-lineage-job-meta" data-triggers="">
          {text(triggersSummary(job))}
          {job.paused ? (
            <Badge variant="warning" data-paused="">
              {t('paused')}
            </Badge>
          ) : null}
        </span>
      </span>
      <span className="dataset-lineage-job-run" data-last-run="">
        {run ? (
          <>
            <RunStatus status={run.status} />
            <time dateTime={run.startedAt ?? undefined} title={formatAbsolute(format, run.startedAt, timeZone) || undefined}>
              {run.startedAt ? formatUpdated(format, run.startedAt, now, timeZone) : '—'}
            </time>
            <span className="dataset-lineage-job-duration">{formatMs(run.durationMs)}</span>
          </>
        ) : (
          <span className="dataset-lineage-muted">{t('neverRan')}</span>
        )}
      </span>
      <span className="dataset-lineage-job-next" data-next-run="">
        {next ? (
          <time dateTime={next} title={formatAbsolute(format, next, timeZone)}>
            {t('next', { date: formatAbsolute(format, next, timeZone) })}
          </time>
        ) : null}
      </span>
    </li>
  );
}

/** The Lineage tab's body. */
export function DatasetLineagePanel({
  state,
  moduleHref,
  now,
}: {
  state: LineageState;
  /** The module's jobs in Orchestrations. */
  moduleHref?: (moduleId: string) => string;
  now?: number;
}) {
  const t = useTranslations('datasets.lineage');
  const timeZone = useOrgTimeZone();
  const navigate = useNavigate();
  if (state.status === 'loading') return <Loading label={t('loading')} />;
  const icon = <Network size={20} />;
  if (state.status === 'unavailable')
    return (
      <EmptyState
        framed
        icon={icon}
        title={t('unavailableTitle')}
        description={t('unavailableHint')}
      />
    );
  const { lineage } = state;
  if (!lineage.moduleId)
    return (
      <EmptyState
        framed
        icon={icon}
        title={t('noModuleTitle')}
        description={t('noModuleHint')}
      />
    );
  const moduleId = lineage.moduleId;
  const href = moduleHref?.(moduleId);
  return (
    <div className="dataset-lineage" data-lineage-module={moduleId}>
      <div className="dataset-lineage-head">
        <p className="dataset-lineage-title">
          {t.rich('publishedBy', { module: () => <ModuleName moduleId={moduleId} /> })}
        </p>
        {href ? (
          <a className="dataset-lineage-open" href={href} onClick={(event) => navigate(event, href)}>
            {t('openInOrchestrations')}
          </a>
        ) : null}
      </div>
      <p className="dataset-lineage-note">{t('note')}</p>
      {lineage.jobs.length === 0 ? (
        <EmptyState
          framed
          icon={icon}
          title={t.rich('noJobs', { module: () => <ModuleName moduleId={moduleId} /> })}
        />
      ) : (
        <ul className="dataset-lineage-jobs" aria-label={t('jobs')}>
          {lineage.jobs.map((job) => (
            <JobRow key={job.key} job={job} now={now} timeZone={timeZone} />
          ))}
        </ul>
      )}
    </div>
  );
}

/**
 * The Lineage tab of a table of `namespace`, over the page's jobs (`useNamespaceJobs`, read
 * once for the freshness badge too). Its count is the module's jobs, once they are known.
 */
export function useLineageTab(
  jobs: Pick<NamespaceJobs, 'jobs' | 'loading' | 'lineageFor'>,
  namespace: string,
  { scope, workspaceId = null }: { scope: DatasetsScope; workspaceId?: string | null },
): DatasetTableTab {
  const t = useTranslations('datasets.lineage');
  const { jobs: list, loading, lineageFor } = jobs;
  const state = useMemo(
    () => lineageState({ jobs: list, loading, lineageFor }, namespace),
    [list, loading, lineageFor, namespace],
  );
  return useMemo<DatasetTableTab>(
    () => ({
      id: 'lineage',
      label: t('tab'),
      icon: <Network size={14} aria-hidden="true" />,
      count: state.status === 'ready' ? state.lineage.jobs.length : undefined,
      render: () => (
        <DatasetLineagePanel state={state} moduleHref={(id) => orchestrationsModuleHref(scope, workspaceId, id)} />
      ),
    }),
    [state, scope, workspaceId, t],
  );
}
