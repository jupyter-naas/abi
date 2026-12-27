'use client';

/**
 * Orchestrations: every module job and workflow with its type (how it starts), schedule and
 * recent runs, as a Settings table; a run feed across them; one job's schedule, health and
 * runs; and each run's timeline, logs, payload, result and trace. Run now, re-run and cancel
 * are audited by the API. The page draws its own header: the open job names it.
 */
import '../data/data.css';
import './jobs.css';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useText } from '@/i18n/message';
import * as Tooltip from '@radix-ui/react-tooltip';
import { AlertTriangle, Play } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { SearchBox } from '@/components/ui/search-box';
import { Loading } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import { toast } from '@/components/ui/toast';
import { SettingsBackButton, SettingsFilterSelect } from '@/components/settings/settings-ui';
import { SettingsTableClear } from '@/components/settings/users-table/settings-table';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import type { Failure } from '../data/data-api';
import { absoluteTime } from '../data/data-model';
import { useNow } from '../data/data-ui';
import { createTracesApi, type TracesApi } from '../traces/traces-api';
import { createJobsApi, type JobsApi } from './jobs-api';
import {
  FAILED,
  KIND_LABELS,
  RUN_TRIGGER_OF,
  TYPE_FILTERS,
  TYPE_LABELS,
  decodeJobsLocation,
  encodeJobsLocation,
  filterJobs,
  isActive,
  isWorkflow,
  jobKind,
  jobModules,
  splitKey,
  statusLabel,
  triggerClass,
  type JobsLocation,
  type TypeFilter,
} from './jobs-model';
import type { JobFailures, JobView, JobsOverview, JsonSchema, RunDetail, RunSummary } from './jobs-types';
import { JobDetail } from './job-detail';
import { JobsLastRuns, JobsUpNext, OverviewKpis } from './jobs-overview';
import { OrchestrationsTimeZone, useOrgTimeZone, useTimeZone } from './time-zone';
import { JobsGantt, RunsFrameBar } from './jobs-gantt';
import {
  DEFAULT_GANTT_WINDOW,
  emptyRunsCache,
  frameAnchor,
  frameSpan,
  ganttAxis,
  mergeRuns,
  readBackTo,
  runsWithin,
  type GanttWindow,
  type RunsCache,
} from './jobs-gantt-model';
import { RunsTable } from './runs-table';
import { JOB_EXPORT_COLUMNS, JobsTable, jobExportRow, useJobsTable, useJobsTableText } from './jobs-table';
import { CancelDialog, TriggerDialog } from './run-dialogs';
import { RunPanel } from './run-panel';
import { systemTracePath } from '../system-tabs';
import { usePoll } from '../use-poll';

const OVERVIEW_MS = 5000;
// The timeline: pages of runs read for it at most, their size, how often it is read again.
const GANTT_PAGES = 10;
/** The Runs tab's span: the last 7 days, as long as hosts keep runs (not the Overview's frame). */
const RUNS_TAB_HOURS = 7 * 24;

const kindKeysOf = (jobs: JobView[]) => new Set(jobs.map((j) => j.key));
const GANTT_PAGE = 200;
const GANTT_MS = 30_000;
const RUNS_MS = 5000;
const LIVE_RUN_MS = 1500;
const PAGE = 50;

interface TriggerRequest {
  job: string;
  moduleId: string;
  payload: unknown;
  rerun: boolean;
  /** The workflow's input schema (a form is generated from it). */
  schema: JsonSchema | null;
  workflow: boolean;
}

/** The tabs, in order; each one's title and description are `settings.platform.system.orchestrations.views.<id>`
 *  and `.viewDescriptions.<id>`. */
const VIEWS: JobsLocation['view'][] = ['overview', 'runs', 'jobs'];

/** Runs that failed since the admin last looked: the page's notification, one way to act on it. */
function FailuresNotice({ failures, onShow }: { failures: JobFailures; onShow: () => void }) {
  const t = useTranslations('settings.platform.system.orchestrations.failures');
  const tz = useTimeZone();
  const jobs = [...new Set(failures.runs.map((r) => r.job))];
  const named = t('named', { names: jobs.slice(0, 3).join(', '), more: Math.max(0, jobs.length - 3) });
  const count = `${failures.count}${failures.more ? '+' : ''}`;
  return (
    <div data-failures>
      {/* Its line is centred on the button: the icon too, not at the top (#1706). */}
      <Notice
        tone="error"
        className="items-center [&>span:first-child]:mt-0"
        icon={<AlertTriangle size={14} aria-hidden="true" />}
      >
        <div className="flex flex-wrap items-center gap-2">
          <span className="flex-1">
            {t('summary', {
              count: failures.count,
              more: failures.more ? 'true' : 'false',
              since: failures.since ? absoluteTime(failures.since, tz) : 'none',
              named,
            })}
          </span>
          <Button variant="secondary" size="sm" onClick={onShow}>
            {t('show', { count, plural: failures.count === 1 && !failures.more ? 'one' : 'other' })}
          </Button>
        </div>
      </Notice>
    </div>
  );
}

export function JobsTab({
  api: injected,
  tracesApi: injectedTraces,
  nonce = 0,
  title: titleProp,
  description,
  failures = null,
  onFailuresSeen,
  pickers = true,
  dashboard = false,
  showTrace = true,
  onStarted,
}: {
  api?: JobsApi;
  tracesApi?: TracesApi;
  nonce?: number;
  /** The page's title and description, shown while no job is open. */
  title?: string;
  description?: string;
  /** Runs that failed since the admin last looked (the System app polls them). */
  failures?: JobFailures | null;
  /** Showing the failed runs marks them as seen. */
  onFailuresSeen?: () => void;
  /** The Module and Type pickers in the toolbar (a workspace's sidebar holds them). */
  pickers?: boolean;
  /** A workspace's glance: the figures above the table; the timeline and what runs next above
   *  the runs. */
  dashboard?: boolean;
  /** A run's Trace tab (the platform's traces: Platform Settings only). */
  showTrace?: boolean;
  /** A run was started here (the workspace reads its overview again). */
  onStarted?: () => void;
}) {
  const t = useTranslations('settings.platform.system.orchestrations');
  const tc = useTranslations('common');
  const tViews = useTranslations('settings.platform.system.views');
  const text = useText();
  const format = useFormatter();
  const title = titleProp ?? tViews('orchestrations.title');
  const isMobile = useIsMobile();
  const api = useMemo(() => injected ?? createJobsApi(), [injected]);
  const tracesApi = useMemo(() => injectedTraces ?? createTracesApi(), [injectedTraces]);
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  // The tab it opens on: Orchestrations.
  // The Overview is where Orchestrations opens (the sidebar's Dashboard too, #1706).
  const defaultView: JobsLocation['view'] = 'overview';
  const [location, setLocation] = useState<JobsLocation>(() =>
    decodeJobsLocation(new URLSearchParams(params.toString()), defaultView),
  );
  const [ganttWindow, setGanttWindow] = useState<GanttWindow>(DEFAULT_GANTT_WINDOW);
  // The Runs tab's frame: how many windows back it is (0: it ends now), and which runs.
  const [frameOffset, setFrameOffset] = useState(0);
  // Now, often: the frame slides with it (its marks on full hours, now at its right).
  const now = useNow(5_000);
  // Dates and times in the organization's timezone (the browser's outside one).
  const tz = useOrgTimeZone();
  // The Runs tab's badge: the rows its table shows (search and column filters applied), of all.
  const [runsCount, setRunsCount] = useState<{ shown: number; total: number } | null>(null);
  const runsCache = useRef<RunsCache>(emptyRunsCache(''));
  const [runsRead, setRunsRead] = useState(0);
  const [ganttLoading, setGanttLoading] = useState(false);
  const [overview, setOverview] = useState<JobsOverview | null>(null);
  const [overviewFailure, setOverviewFailure] = useState<Failure | null>(null);
  const [runs, setRuns] = useState<RunSummary[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [runFailure, setRunFailure] = useState<Failure | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [triggering, setTriggering] = useState<TriggerRequest | null>(null);
  const [cancelling, setCancelling] = useState<RunSummary | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const loadedMore = useRef(false);

  // The location lives in the URL: a refresh or a shared link lands in the same place.
  useEffect(() => {
    const encoded = encodeJobsLocation(location, new URLSearchParams(params.toString()), defaultView);
    if (encoded.toString() !== params.toString()) router.replace(`${pathname}?${encoded.toString()}`, { scroll: false });
  }, [location]); // eslint-disable-line react-hooks/exhaustive-deps

  // And it follows the URL: a link or a sidebar picker that changes it moves the page there.
  const query = params.toString();
  useEffect(() => {
    const decoded = decodeJobsLocation(new URLSearchParams(query), defaultView);
    const key = (l: JobsLocation) => encodeJobsLocation(l, new URLSearchParams(), defaultView).toString();
    setLocation((current) => (key(current) === key(decoded) ? current : decoded));
  }, [query]); // eslint-disable-line react-hooks/exhaustive-deps

  const go = useCallback((patch: Partial<JobsLocation>) => setLocation((l) => ({ ...l, ...patch })), []);

  const job = useMemo(
    () => (location.job ? (overview?.jobs.find((j) => j.key === location.job) ?? null) : null),
    [overview, location.job],
  );

  usePoll(
    (signal) =>
      api.overview(signal).then((result) => {
        if (signal.aborted) return;
        if (result.ok) {
          setOverview(result.data);
          setOverviewFailure(null);
        } else setOverviewFailure(result);
      }),
    OVERVIEW_MS,
    true,
    [api, nonce],
  );

  // A job's runs, or the feed narrowed by the module and type pickers (a type is a run trigger).
  const runFilter = useMemo(() => {
    if (location.job) {
      const [module, name] = splitKey(location.job);
      return { module, job: name, statuses: location.statuses };
    }
    return {
      module: location.module,
      trigger: location.type === 'all' ? null : RUN_TRIGGER_OF[location.type],
      statuses: location.statuses,
    };
  }, [location.job, location.module, location.type, location.statuses]);
  // The feed: a job's runs (the Runs tab reads its frame's instead).
  const showRuns = Boolean(location.job);

  useEffect(() => {
    setRuns(null);
    loadedMore.current = false;
  }, [runFilter]);
  usePoll(
    (signal) =>
      api.runs({ ...runFilter, limit: PAGE }, signal).then((result) => {
        if (signal.aborted || !result.ok) return;
        if (!loadedMore.current) {
          setRuns(result.data.runs);
          setNext(result.data.next);
          return;
        }
        // Older pages stay below the refreshed first page.
        setRuns((prev) => {
          const fresh = new Set(result.data.runs.map((r) => r.key));
          return [...result.data.runs, ...(prev ?? []).filter((r) => !fresh.has(r.key))];
        });
      }),
    RUNS_MS,
    showRuns,
    [api, runFilter, nonce],
  );

  // The Runs tab's runs, kept in a cache between reads: the frame's first read goes back to its
  // start, then a read (every 30 s while the frame ends now) only goes back to the oldest run
  // still in progress; a past frame already held is not read again. Other filters: a new cache.
  usePoll(
    async (signal) => {
      const filters = `${location.statuses.join(',')}|${location.module ?? ''}`;
      if (runsCache.current.filters !== filters) runsCache.current = emptyRunsCache(filters);
      // The Runs tab reads its own span (7 days); the Overview, its frame.
      const span =
        location.view === 'runs'
          ? frameSpan(RUNS_TAB_HOURS, 0, Date.now())
          : frameSpan(Number(ganttWindow), frameOffset, Date.now());
      const to = readBackTo(runsCache.current, span, Date.now());
      if (to === null) return;
      const first = runsCache.current.from === null || runsCache.current.from > span.start;
      if (first) setGanttLoading(true);
      const found: RunSummary[] = [];
      let before: string | null = new Date(span.end).toISOString();
      let complete = false;
      for (let page = 0; page < GANTT_PAGES; page++) {
        const result = await api.runs(
          {
            before,
            limit: first ? GANTT_PAGE : GANTT_PAGE / 4,
            statuses: location.statuses,
            module: location.module,
            // The timeline draws the ticks that had nothing to do too (light grey).
            includeSkipped: true,
          },
          signal,
        );
        if (signal.aborted || !result.ok) break;
        found.push(...result.data.runs);
        const last = result.data.runs[result.data.runs.length - 1];
        const lastAt = last ? Date.parse(last.started_at ?? last.fired_at ?? '') : NaN;
        if (!result.data.next || Number.isNaN(lastAt) || lastAt < to) {
          complete = true;
          break;
        }
        before = result.data.next;
      }
      if (signal.aborted) return;
      // An unfinished read (pages exhausted, an error) keeps what it found, not a claim to cover.
      runsCache.current = mergeRuns(runsCache.current, found, complete ? to : null);
      setRunsRead((n) => n + 1);
      setGanttLoading(false);
    },
    frameOffset === 0 ? GANTT_MS : 600_000,
    (location.view === 'runs' || location.view === 'overview') && !location.job,
    [api, ganttWindow, frameOffset, nonce, location.view, location.statuses.join(','), location.module],
  );

  const loadMore = () => {
    if (!next) return;
    loadedMore.current = true;
    void api.runs({ ...runFilter, before: next, limit: PAGE }).then((result) => {
      if (!result.ok) return;
      setRuns((prev) => {
        const seen = new Set((prev ?? []).map((r) => r.key));
        return [...(prev ?? []), ...result.data.runs.filter((r) => !seen.has(r.key))];
      });
      setNext(result.data.next);
    });
  };

  // The open run, refreshed while it is live (or queued after Run now).
  const runKey = location.run;
  const liveRun = Boolean(pending) || (detail ? isActive(detail.status) : true);
  useEffect(() => {
    setDetail(null);
    setRunFailure(null);
  }, [runKey]);
  usePoll(
    (signal) => {
      if (!runKey) return;
      const [module, id] = splitKey(runKey);
      return api.run(module, id, signal).then((result) => {
        if (signal.aborted) return;
        if (result.ok) {
          setDetail(result.data);
          setRunFailure(null);
          if (pending === runKey) setPending(null);
        } else if (result.status !== 404 || pending !== runKey) setRunFailure(result);
      });
    },
    LIVE_RUN_MS,
    Boolean(runKey) && liveRun,
    [api, runKey, pending],
  );
  // A finished run still loads once.
  useEffect(() => {
    if (!runKey || liveRun) return;
    const [module, id] = splitKey(runKey);
    void api.run(module, id).then((result) => result.ok && setDetail(result.data));
  }, [api, runKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const summary = useMemo(() => {
    if (!runKey) return null;
    const all = [...(runs ?? []), ...(overview?.jobs.flatMap((j) => j.recent) ?? [])];
    return all.find((r) => r.key === runKey) ?? null;
  }, [runKey, runs, overview]);

  const openRun = (run: RunSummary) => {
    setPending(null);
    go({ run: run.key });
  };

  const startTrigger = (j: JobView) =>
    setTriggering({
      job: j.name,
      moduleId: j.module_id,
      payload: {},
      rerun: false,
      schema: isWorkflow(j) ? j.input_schema : null,
      workflow: isWorkflow(j),
    });

  const rerun = (run: RunSummary, payload: unknown) => {
    const found = overview?.jobs.find((j) => j.key === `${run.module_id}/${run.job}`);
    setTriggering({
      job: run.job,
      moduleId: run.module_id,
      payload,
      rerun: true,
      schema: found && isWorkflow(found) ? found.input_schema : null,
      workflow: Boolean(found && isWorkflow(found)),
    });
  };

  const submitTrigger = async (payload: Record<string, unknown>) => {
    if (!triggering) return null;
    const result = await api.trigger(triggering.moduleId, triggering.job, payload);
    if (!result.ok) return result;
    setTriggering(null);
    setPending(result.data.key);
    go({ run: result.data.key });
    onStarted?.();
    toast({ tone: 'success', title: t('started', { job: triggering.job }), detail: t('auditRecorded') });
    return null;
  };

  const submitCancel = async () => {
    if (!cancelling) return null;
    const result = await api.cancel(cancelling.module_id, cancelling.run_id);
    if (!result.ok) return result;
    toast({ tone: 'success', title: t('cancelSent', { job: cancelling.job }), detail: t('cancelSentDetail') });
    setCancelling(null);
    return null;
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target instanceof HTMLElement && (['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.closest('[role="dialog"], .monaco-editor'))) return;
      if (triggering || cancelling) return;
      if (event.key === 'Escape') {
        if (location.run) go({ run: null });
        else if (location.job) go({ job: null });
      } else if (event.key === '/') {
        event.preventDefault();
        searchRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const jobs = useMemo(() => overview?.jobs ?? [], [overview]);
  const picked = useMemo(
    () => filterJobs(jobs, '', { module: location.module, type: location.type }),
    [jobs, location.module, location.type],
  );
  const table = useJobsTable(picked);
  const tableWords = useJobsTableText();
  const modules = useMemo(() => {
    const listed = jobModules(jobs);
    // A module from a link that declares no job (anymore) stays pickable, to be cleared.
    if (location.module && !listed.some((m) => m.value === location.module)) {
      listed.push({ value: location.module, label: location.module });
    }
    return [{ value: '', label: t('allModules') }, ...listed];
  }, [jobs, location.module, t]);
  const down = Object.entries(overview?.sources ?? {}).filter(([, s]) => !s.available);

  // What the person may do with each (a workspace says; the platform's page: everything).
  const mayRun = (j: JobView | null | undefined) => j?.can_run !== false;
  // Only a schedule pauses; a workspace says who may (its platform admins).
  const mayPause = (j: JobView) => triggerClass(j) === 'automation' && j.can_pause !== false;
  const [pausing, setPausing] = useState<string | null>(null);
  const togglePause = async (j: JobView) => {
    setPausing(j.key);
    const result = await api.pause(j.module_id, j.name, !j.paused);
    setPausing(null);
    if (!result.ok) {
      toast({ tone: 'error', title: t('pauseFailed', { action: j.paused ? 'resume' : 'pause', name: j.name }), detail: result.reason });
      return;
    }
    setOverview((current) =>
      current && { ...current, jobs: current.jobs.map((x) => (x.key === j.key ? { ...x, paused: result.data.paused, pause: null } : x)) },
    );
    toast({
      tone: 'success',
      title: result.data.paused ? t('pausedToast', { name: j.name }) : t('resumedToast', { name: j.name }),
      detail: result.data.paused ? t('pausedDetail') : t('resumedDetail'),
    });
  };
  const runJob = summary ? (overview?.jobs.find((j) => j.key === `${summary.module_id}/${summary.job}`) ?? null) : null;

  const showFailures = () => {
    go({ view: 'runs', job: null, statuses: FAILED });
    onFailuresSeen?.();
  };

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(
      JOB_EXPORT_COLUMNS.map((id) => t(`table.export.${id}`)),
      table.shown.map((j) => jobExportRow(j, tableWords, tz)),
      format,
      `orchestrations_${date}`,
      t('table.exportTitle'),
    );
  };

  // The Runs tab: the orchestrations of the kind picked, their runs in the frame, its axis.
  // The Type facet (sidebar or the buttons above the timeline) already narrowed `picked`.
  const kindJobs = picked;
  const kindKeys = new Set(kindJobs.map((j) => j.key));
  const narrowed = picked.length !== jobs.length;
  const shownSpan = frameSpan(Number(ganttWindow), frameOffset, now);
  const weekSpan = frameSpan(RUNS_TAB_HOURS, 0, now);
  // The Runs tab: every run of the last 7 days the cache holds (of the type picked), newest first;
  // the ticks that had nothing to do are the timeline's alone.
  const weekRuns = useMemo(() => {
    const found = runsWithin([...runsCache.current.runs.values()], weekSpan.start, weekSpan.end).filter(
      (r) => r.status !== 'SKIPPED',
    );
    return picked.length !== jobs.length ? found.filter((r) => kindKeysOf(picked).has(`${r.module_id}/${r.job}`)) : found;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `runsRead` counts the cache's reads
  }, [runsRead, weekSpan.start, weekSpan.end, picked, jobs.length]);
  const ganttRuns = useMemo(
    () => runsWithin([...runsCache.current.runs.values()], shownSpan.start, shownSpan.end),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `runsRead` counts the cache's reads
    [runsRead, shownSpan.start, shownSpan.end],
  );
  // Every tick of the frame (the timeline), and its runs that did something (figures, last runs).
  const frameTicks = narrowed ? ganttRuns.filter((r) => kindKeys.has(`${r.module_id}/${r.job}`)) : ganttRuns;
  const frameRuns = frameTicks.filter((r) => r.status !== 'SKIPPED');
  const frameAxis = ganttAxis(Number(ganttWindow), now, 6, frameAnchor(Number(ganttWindow), frameOffset, now), tz);

  // The timeline and the bar above it: the Runs tab's, and the Overview's.
  const frameBar = (
    <RunsFrameBar
      kind={location.type}
      onKind={(type) => go({ type })}
      window={ganttWindow}
      onWindow={(w) => {
        setGanttWindow(w);
        setFrameOffset(0);
      }}
      offset={frameOffset}
      onOffset={setFrameOffset}
    />
  );
  const timeline = (
    <JobsGantt
      jobs={kindJobs}
      runs={frameTicks}
      axis={frameAxis}
      hours={Number(ganttWindow)}
      now={now}
      loading={ganttLoading}
      onOpenJob={(j) => go({ job: j.key, statuses: [] })}
      onOpenRun={openRun}
    />
  );

  // The Module and Type pickers (Platform settings; a workspace's sidebar holds them).
  const pickerSelects = pickers ? (
    <>
      <SettingsFilterSelect
        label={tc('module')}
        value={location.module ?? ''}
        onChange={(module) => go({ module: module || null })}
        options={modules}
      />
      <SettingsFilterSelect
        label={tc('type')}
        value={location.type}
        onChange={(type) => go({ type: type as TypeFilter })}
        options={TYPE_FILTERS.map((f) => ({ value: f.value, label: text(f.label) }))}
      />
    </>
  ) : null;

  const header = location.job ? (
    <PageHeader
      leading={<SettingsBackButton label={title} onClick={() => go({ job: null })} />}
      title={job?.name ?? splitKey(location.job)[1]}
      badge={
        job
          ? t('badge', { kind: text(KIND_LABELS[jobKind(job)]), type: text(TYPE_LABELS[triggerClass(job)]).toLowerCase() })
          : undefined
      }
      description={
        job ? (
          // The module on its line, the description below it.
          <>
            <span className="data-mono block" title={job.module_id} data-job-module="">
              {job.module_id}
            </span>
            {job.description && (
              <span dir="auto" className="mt-1 block own-direction" data-job-description="">
                {job.description}
              </span>
            )}
          </>
        ) : undefined
      }
      actions={
        job && mayRun(job) ? (
          <Button size="sm" onClick={() => startTrigger(job)}>
            <Play size={14} aria-hidden="true" /> {t('runNow')}
          </Button>
        ) : undefined
      }
    />
  ) : (
    <PageHeader
      // The page and its selected tab, above the tabs. On a phone the top bar names the page.
      title={isMobile ? t(`views.${location.view}`) : `${title} · ${t(`views.${location.view}`)}`}
      // One count: the orchestrations the pickers and the search keep, of all of them.
      badge={
        location.view === 'runs'
          ? runsCount &&
            (runsCount.shown === runsCount.total
              ? t('countRuns', { total: runsCount.total })
              : t('countRunsOf', { shown: runsCount.shown, total: runsCount.total }))
          : overview
            ? table.shown.length === jobs.length
              ? t('countJobs', { total: jobs.length })
              : t('countJobsOf', { shown: table.shown.length, total: jobs.length })
            : undefined
      }
      description={
        location.view === 'jobs'
          ? description
          : t(`viewDescriptions.${location.view}`)
      }
      actions={
        // Export is for a computer: none on a phone.
        location.view === 'jobs' && overview && !isMobile ? (
          <UsersExportMenu onExport={exportShown} disabled={table.shown.length === 0} />
        ) : undefined
      }
    />
  );

  return (
    <OrchestrationsTimeZone value={tz}>
    <Tooltip.Provider>
      <div className="data-explorer jobs-root orch-root">
        <section className="orch-main" aria-label={title}>
          {header}
          {/* The tabs under the title, as on Datasets and Vectors; a job's page has none. */}
          {!location.job && (
            <Tabs
              label={t('viewsLabel')}
              value={location.view}
              onChange={(view) => go({ view })}
              items={VIEWS.map((id) => ({ id, label: t(`views.${id}`) }))}
            />
          )}
          {failures && failures.count > 0 && <FailuresNotice failures={failures} onShow={showFailures} />}
          {overviewFailure && <Notice tone="error">{overviewFailure.reason}</Notice>}
          {down.map(([source, status]) => (
            <Notice key={source} tone="warning">
              <strong>{source}</strong>: {status.reason}
            </Notice>
          ))}
          {location.job ? (
            job ? (
              <JobDetail
                job={job}
                runs={runs}
                selectedRun={location.run}
                onOpenRun={openRun}
              />
            ) : overview ? (
              <Notice tone="warning">{t('notDeclared')}</Notice>
            ) : (
              <Loading label={t('loading')} />
            )
          ) : (
            <>
              {location.view === 'overview' ? (
                <div className="space-y-4" data-overview="">
                  {frameBar}
                  {/* The frame's figures, right above its timeline (the bar picks the frame). */}
                  <OverviewKpis
                    runs={frameRuns}
                    period={frameOffset === 0 ? t('periodLast', { hours: ganttWindow }) : t('periodFrame', { hours: ganttWindow })}
                  />
                  {timeline}
                  <div className="orch-overview-columns">
                    <JobsLastRuns runs={frameRuns} jobs={jobs} onOpenRun={openRun} />
                    <JobsUpNext jobs={kindJobs} onOpenJob={(j) => go({ job: j.key, statuses: [] })} />
                  </div>
                </div>
              ) : location.view === 'jobs' ? (
                <>
                  <div className="orch-toolbar" role="toolbar" aria-label={t('toolbar')}>
                    <SearchBox
                      ref={searchRef}
                      className="orch-search"
                      placeholder={t('search')}
                      value={table.search}
                      onChange={table.setSearch}
                    />
                    {pickerSelects}
                  </div>
                  {table.narrowed && (
                    <p className="-mt-2 text-xs">
                      <SettingsTableClear table={table} />
                    </p>
                  )}
                  {overview ? (
                    <JobsTable
                      table={table}
                      total={jobs.length}
                      onSelect={(j) => go({ job: j.key, statuses: [] })}
                      onRun={startTrigger}
                      onOpenRun={openRun}
                      canRun={mayRun}
                      canPause={mayPause}
                      pausing={pausing}
                      onPause={(j) => void togglePause(j)}
                      onStop={setCancelling}
                    />
                  ) : (
                    <Loading label={t('loading')} />
                  )}
                </>
              ) : (
                <div className="space-y-4">
                  {pickers && (
                    <div className="orch-toolbar" role="toolbar" aria-label={t('runsToolbar')}>
                      <span className="orch-search" />
                      {pickerSelects}
                    </div>
                  )}
                  {location.statuses.length > 0 && (
                    <p className="text-xs text-muted-foreground" data-run-statuses="">
                      {t('onlyStatuses', {
                        statuses: format.list(location.statuses.map((s) => text(statusLabel(s)).toLowerCase())),
                      })}{' '}
                      <button type="button" className="data-text-button" onClick={() => go({ statuses: [] })}>
                        {t('showEveryRun')}
                      </button>
                    </p>
                  )}
                  <RunsTable
                    runs={ganttLoading && runsCache.current.from === null ? null : weekRuns}
                    selected={location.run}
                    showJob
                    onOpen={openRun}
                    jobs={jobs}
                    onCount={(shown, total) => setRunsCount({ shown, total })}
                  />
                </div>
              )}
            </>
          )}
        </section>
        {location.run && (
          <RunPanel
            summary={summary}
            detail={detail}
            pending={pending === location.run}
            failure={runFailure}
            onClose={() => go({ run: null })}
            onCancel={setCancelling}
            onRerun={rerun}
            onOpenJob={(run) => go({ job: `${run.module_id}/${run.job}` })}
            onOpenChild={(key) => {
              setPending(null);
              go({ run: key });
            }}
            tracesApi={tracesApi}
            onOpenTrace={(traceId) => router.push(systemTracePath(traceId))}
            showTrace={showTrace}
            canRun={mayRun(runJob)}
          />
        )}
        {triggering && (
          <TriggerDialog
            job={triggering.job}
            moduleId={triggering.moduleId}
            initialPayload={triggering.payload}
            rerun={triggering.rerun}
            schema={triggering.schema}
            workflow={triggering.workflow}
            onSubmit={submitTrigger}
            onClose={() => setTriggering(null)}
          />
        )}
        {cancelling && <CancelDialog run={cancelling} onConfirm={submitCancel} onClose={() => setCancelling(null)} />}
      </div>
    </Tooltip.Provider>
    </OrchestrationsTimeZone>
  );
}
