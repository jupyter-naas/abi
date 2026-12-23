'use client';

/**
 * The Orchestrations panel: the Dashboard, then the Module and Type pickers (in the URL: the
 * page shows only what they keep), a search of the list, and the list A–Z, by module or by
 * type. Each row shows how its last run went and its failed runs not seen yet.
 */
import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { CalendarClock, ChevronRight, LayoutDashboard, ListTree, Network, Search, Workflow } from 'lucide-react';
import { cn } from '@/lib/utils';
import { useWorkspaceStore } from '@/stores/workspace';
import { useOrchestrationsOverview } from '@/components/orchestrations/workspace-orchestrations';
import {
  FAILED,
  isActive,
  isWorkflow,
  triggerClass,
  useRunStatusText,
} from '@/app/settings/system/orchestrations/jobs-model';
import type { JobView } from '@/app/settings/system/orchestrations/jobs-types';
import {
  ORCHESTRATIONS_LAYOUTS,
  ORCHESTRATIONS_LAYOUT_KEY,
  TYPE_OPTIONS,
  facetsOf,
  groupJobs,
  awayFromDashboard,
  href,
  moduleOptions,
  orchestrationsCount,
  parseOrchestrationsLayout,
  pickerLabel,
  shownJobs,
  withFacets,
  type OrchestrationsLayout,
} from '@/lib/orchestrations-sidebar';
import { CollapsibleSection } from './collapsible-section';
import { SearchPicker } from './search-picker';
import { getWorkspacePath } from './utils';

function dotClass(job: JobView): string {
  if (job.running > 0) return 'bg-sky-500 animate-pulse';
  const status = job.last_run?.status;
  if (!status) return 'bg-muted-foreground/30';
  if (FAILED.includes(status)) return 'bg-red-500';
  if (status === 'SUCCEEDED') return 'bg-emerald-500';
  if (isActive(status)) return 'bg-sky-500';
  return 'bg-muted-foreground/50';
}

/** The row's icon, as the table draws it (a workflow or pipeline, or a plain job); its last run on
 *  its corner. */
function JobMark({ job }: { job: JobView }) {
  const Icon = isWorkflow(job) ? Workflow : triggerClass(job) === 'automation' ? CalendarClock : ListTree;
  return (
    <span className="relative flex h-5 w-5 shrink-0 items-center justify-center rounded border border-workspace-accent/40 bg-workspace-accent-10 text-workspace-accent">
      <Icon size={11} aria-hidden="true" />
      <span
        className={cn('absolute -bottom-0.5 -end-0.5 h-2 w-2 rounded-full ring-2 ring-background', dotClass(job))}
        aria-hidden="true"
      />
    </span>
  );
}

export function OrchestrationsSection({ collapsed, detailOnly }: { collapsed: boolean; detailOnly?: boolean }) {
  const t = useTranslations('shell.sidebar.orchestrations');
  const statusLabel = useRunStatusText();
  const text = useText();
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const basePath = getWorkspacePath(workspaceId, '/orchestrations');
  const pathname = usePathname();
  const onPage = Boolean(pathname?.includes('/orchestrations'));
  const router = useRouter();
  const params = useSearchParams();
  const search = onPage ? (params?.toString() ?? '') : '';
  const facets = useMemo(() => facetsOf(search), [search]);
  const openJob = onPage ? params?.get('job') ?? null : null;
  const shared = useOrchestrationsOverview();
  const jobs = useMemo(() => shared?.overview?.jobs ?? [], [shared?.overview]);
  const [query, setQuery] = useState('');
  const [layout, setLayout] = useState<OrchestrationsLayout>('alphabetical');
  const [closed, setClosed] = useState<Set<string>>(() => new Set());

  useEffect(() => {
    try {
      setLayout(parseOrchestrationsLayout(localStorage.getItem(ORCHESTRATIONS_LAYOUT_KEY)));
    } catch {
      // localStorage unavailable: A–Z
    }
  }, []);
  const chooseLayout = (value: OrchestrationsLayout) => {
    setLayout(value);
    try {
      localStorage.setItem(ORCHESTRATIONS_LAYOUT_KEY, value);
    } catch {
      // localStorage unavailable: the choice lasts until reload
    }
  };

  // The failed runs not seen yet, by orchestration.
  const unseen = useMemo(() => {
    const counts = new Map<string, number>();
    for (const run of shared?.failures?.runs ?? []) {
      const key = `${run.module_id}/${run.job}`;
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    return counts;
  }, [shared?.failures]);

  const shown = useMemo(() => shownJobs(jobs, facets, query), [jobs, facets, query]);
  const groups = layout === 'alphabetical' ? [] : groupJobs(shown, layout);

  /** A picker changed: on the page it stays there, elsewhere it opens it. */
  const setFacets = (patch: Partial<typeof facets>) => {
    const next = href(basePath, withFacets(search, { ...facets, ...patch }, openJob));
    if (onPage) router.replace(next, { scroll: false });
    else router.push(next);
  };

  const renderJob = (job: JobView) => {
    const active = openJob === job.key;
    const failed = unseen.get(job.key) ?? 0;
    const status =
      job.running > 0 ? t('running', { count: job.running }) : job.last_run ? statusLabel(job.last_run.status) : t('neverRan');
    return (
      <Link
        key={job.key}
        href={href(basePath, withFacets(search, facets, job.key))}
        aria-current={active ? 'page' : undefined}
        title={t('rowTitle', { name: job.name, module: job.module_id, status })}
        data-orchestration={job.key}
        className={cn(
          'flex min-w-0 items-center gap-2 rounded-md px-2 py-1.5 text-xs coarse:min-h-10',
          active ? 'bg-muted font-medium text-foreground' : 'text-muted-foreground hover:bg-muted hover:text-foreground',
        )}
      >
        <JobMark job={job} />
        <span dir="auto" className="min-w-0 flex-1 truncate own-direction">{job.name}</span>
        {failed > 0 && (
          <span
            className="shrink-0 rounded-full bg-destructive px-1.5 text-micro font-semibold leading-4 text-destructive-foreground"
            aria-label={t('unseenFailures', { count: failed })}
          >
            {failed}
          </span>
        )}
      </Link>
    );
  };

  if (!detailOnly) {
    return (
      <CollapsibleSection
        id="orchestrations"
        icon={<Network size={18} />}
        label={t('label')}
        description={t('description')}
        href={basePath}
        collapsed={collapsed}
      >
        {shown.slice(0, 8).map(renderJob)}
      </CollapsibleSection>
    );
  }

  // The page names its tab in the URL (`?view=overview`): the Dashboard is that tab, no job open.
  const onDashboard = onPage && !awayFromDashboard(pathname, search, basePath);
  return (
    <div className="space-y-0.5" data-orchestrations-panel="">
      <Link
        href={href(basePath, withFacets(search, facets, null, 'overview'))}
        aria-current={onDashboard ? 'page' : undefined}
        className="shell-sidebar-home"
      >
        <LayoutDashboard size={14} aria-hidden="true" />
        <span>{t('dashboard')}</span>
      </Link>
      <div className="shell-sidebar-home-gutter space-y-2 pb-2 pt-1">
        <div className="search-picker-stack">
          <SearchPicker
            key={`module:${workspaceId}`}
            single
            items={moduleOptions(jobs)}
            value={facets.module ? [facets.module] : []}
            onToggle={(module) => setFacets({ module: module === facets.module ? null : module })}
            onClear={() => setFacets({ module: null })}
            loading={!shared?.overview}
            error={null}
            label={text(pickerLabel('module', facets))}
            allLabel={t('allModules')}
            noun={t('modulesNoun')}
          />
          <SearchPicker
            key={`type:${workspaceId}`}
            single
            items={TYPE_OPTIONS.map((option) => ({ value: option.value, label: text(option.label) }))}
            value={facets.type === 'all' ? [] : [facets.type]}
            onToggle={(type) => setFacets({ type: type === facets.type ? 'all' : (type as typeof facets.type) })}
            onClear={() => setFacets({ type: 'all' })}
            loading={false}
            error={null}
            label={text(pickerLabel('type', facets))}
            allLabel={t('allJobs')}
            noun={t('typesNoun')}
          />
        </div>
        <label className="relative block">
          <Search size={13} className="absolute start-2 top-2.5 text-muted-foreground" aria-hidden="true" />
          <input
            aria-label={t('searchLabel')}
            placeholder={t('searchPlaceholder')}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className="w-full rounded-md border bg-background py-2 ps-7 pe-2 text-xs"
          />
        </label>
        <div className="flex flex-wrap gap-1" aria-label={t('sidebarView')}>
          {ORCHESTRATIONS_LAYOUTS.map(({ value, label }) => (
            <button
              key={value}
              type="button"
              aria-pressed={layout === value}
              onClick={() => chooseLayout(value)}
              className={cn(
                'rounded-md px-2 py-1 text-xs',
                layout === value ? 'bg-workspace-accent-10 text-workspace-accent' : 'text-muted-foreground hover:bg-muted',
              )}
            >
              {text(label)}
            </button>
          ))}
        </div>
        {shared?.overview && jobs.length > 0 && (
          <p className="px-1 text-xs text-muted-foreground" data-orchestrations-count="">
            {text(orchestrationsCount(shown.length, jobs.length))}
          </p>
        )}
      </div>
      {!shared?.overview && (
        <div className="space-y-1 px-2 py-1">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-6 w-full animate-pulse rounded-md bg-muted" />
          ))}
        </div>
      )}
      {shared?.overview && jobs.length === 0 && (
        <p className="px-3 py-1 text-xs text-muted-foreground">{t('emptyShared')}</p>
      )}
      {shared?.overview && jobs.length > 0 && shown.length === 0 && (
        <p className="px-3 py-1 text-xs text-muted-foreground">{t('noMatches')}</p>
      )}
      {layout === 'alphabetical'
        ? shown.map(renderJob)
        : groups.map((group) => {
            const open = !closed.has(group.key);
            return (
              <div key={group.key}>
                <button
                  type="button"
                  aria-expanded={open}
                  title={group.title}
                  onClick={() =>
                    setClosed((current) => {
                      const next = new Set(current);
                      if (next.has(group.key)) next.delete(group.key);
                      else next.add(group.key);
                      return next;
                    })
                  }
                  className="flex w-full min-w-0 items-center gap-1.5 rounded-md px-2 py-1 text-start text-xs font-medium text-muted-foreground hover:bg-muted"
                >
                  <ChevronRight size={12} className={cn('shrink-0', open && 'rotate-90')} aria-hidden="true" />
                  <span className="min-w-0 truncate">{text(group.label)}</span>
                  <span className="ms-auto shrink-0">{group.jobs.length}</span>
                </button>
                {open && <div className="space-y-0.5 ps-2">{group.jobs.map(renderJob)}</div>}
              </div>
            );
          })}
    </div>
  );
}
