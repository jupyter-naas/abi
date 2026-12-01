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
import * as Tooltip from '@radix-ui/react-tooltip';
import { AlertTriangle, Play } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { SearchBox } from '@/components/ui/search-box';
import { Loading } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import { toast } from '@/components/ui/toast';
import { SettingsBackButton, SettingsFilterSelect, countLabel } from '@/components/settings/settings-ui';
import { SettingsTableClear } from '@/components/settings/users-table/settings-table';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import type { Failure } from '../data/data-api';
import { absoluteTime, plural } from '../data/data-model';
import { createTracesApi, type TracesApi } from '../traces/traces-api';
import { createJobsApi, type JobsApi } from './jobs-api';
import {
  FAILED,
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
  triggerClass,
  type JobsLocation,
  type TypeFilter,
} from './jobs-model';
import type { JobFailures, JobView, JobsOverview, JsonSchema, RunDetail, RunSummary } from './jobs-types';
import { JobDetail } from './job-detail';
import { JobsDashboard } from './jobs-dashboard';
import { JobsGantt } from './jobs-gantt';
import { DEFAULT_GANTT_WINDOW, runsSince, type GanttWindow } from './jobs-gantt-model';
import { RunsTable } from './runs-table';
import { JOB_EXPORT_HEADERS, JobsTable, jobExportRow, useJobsTable } from './jobs-table';
import { CancelDialog, TriggerDialog } from './run-dialogs';
import { RunPanel } from './run-panel';
import { StatusSelect } from './runs-list';
import { systemTracePath } from '../system-tabs';
import { usePoll } from '../use-poll';

const OVERVIEW_MS = 5000;
// The timeline: pages of runs read for it at most, their size, how often it is read again.
const GANTT_PAGES = 5;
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

const VIEWS: { id: JobsLocation['view']; label: string }[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'jobs', label: 'Orchestrations' },
  { id: 'runs', label: 'Runs' },
];

/** Runs that failed since the admin last looked: the page's notification, one way to act on it. */
function FailuresNotice({ failures, onShow }: { failures: JobFailures; onShow: () => void }) {
  const jobs = [...new Set(failures.runs.map((r) => r.job))];
  const named = jobs.slice(0, 3).join(', ') + (jobs.length > 3 ? ` and ${jobs.length - 3} more` : '');
  const count = `${failures.count}${failures.more ? '+' : ''}`;
  return (
    <div data-failures>
      <Notice tone="error" icon={<AlertTriangle size={14} aria-hidden="true" />}>
        <div className="flex flex-wrap items-center gap-2">
          <span className="flex-1">
            {plural(failures.count, 'run', 'runs')}
            {failures.more ? '+' : ''} failed{failures.since ? ` since ${absoluteTime(failures.since)}` : ''} · {named}
          </span>
          <Button variant="secondary" size="sm" onClick={onShow}>
            Show {count} failed {failures.count === 1 && !failures.more ? 'run' : 'runs'}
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
  title = 'Orchestrations',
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
  /** The dashboard above the table (a workspace's landing). */
  dashboard?: boolean;
  /** A run's Trace tab (the platform's traces: Platform Settings only). */
  showTrace?: boolean;
  /** A run was started here (the workspace reads its overview again). */
  onStarted?: () => void;
}) {
  const api = useMemo(() => injected ?? createJobsApi(), [injected]);
  const tracesApi = useMemo(() => injectedTraces ?? createTracesApi(), [injectedTraces]);
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  // The tab it opens on: a workspace's Overview, the platform's Orchestrations.
  const defaultView: JobsLocation['view'] = dashboard ? 'overview' : 'jobs';
  const [location, setLocation] = useState<JobsLocation>(() =>
    decodeJobsLocation(new URLSearchParams(params.toString()), defaultView),
  );
  const [ganttWindow, setGanttWindow] = useState<GanttWindow>(DEFAULT_GANTT_WINDOW);
  const [ganttRuns, setGanttRuns] = useState<RunSummary[]>([]);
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
  const showRuns = location.view === 'runs' || Boolean(location.job);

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

  // The timeline's runs: the feed's pages back to the window's start, read again every 30 s.
  usePoll(
    async (signal) => {
      const since = Date.now() - Number(ganttWindow) * 3_600_000;
      setGanttLoading(true);
      const found: RunSummary[] = [];
      let before: string | null = null;
      for (let page = 0; page < GANTT_PAGES; page++) {
        const result = await api.runs({ before, limit: GANTT_PAGE }, signal);
        if (signal.aborted || !result.ok) break;
        found.push(...result.data.runs);
        const last = result.data.runs[result.data.runs.length - 1];
        const lastAt = last ? Date.parse(last.started_at ?? last.fired_at ?? '') : NaN;
        if (!result.data.next || Number.isNaN(lastAt) || lastAt < since) break;
        before = result.data.next;
      }
      if (signal.aborted) return;
      setGanttRuns(runsSince(found, since));
      setGanttLoading(false);
    },
    GANTT_MS,
    location.view === 'overview' && !location.job,
    [api, ganttWindow, nonce],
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
    toast({ tone: 'success', title: `Started ${triggering.job}`, detail: 'Recorded in the audit log' });
    return null;
  };

  const submitCancel = async () => {
    if (!cancelling) return null;
    const result = await api.cancel(cancelling.module_id, cancelling.run_id);
    if (!result.ok) return result;
    toast({ tone: 'success', title: `Cancellation sent to ${cancelling.job}`, detail: 'The run stops at its next check' });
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
  const modules = useMemo(() => {
    const listed = jobModules(jobs);
    // A module from a link that declares no job (anymore) stays pickable, to be cleared.
    if (location.module && !listed.some((m) => m.value === location.module)) {
      listed.push({ value: location.module, label: location.module });
    }
    return [{ value: '', label: 'All modules' }, ...listed];
  }, [jobs, location.module]);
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
      toast({ tone: 'error', title: `Could not ${j.paused ? 'resume' : 'pause'} ${j.name}`, detail: result.reason });
      return;
    }
    setOverview((current) =>
      current && { ...current, jobs: current.jobs.map((x) => (x.key === j.key ? { ...x, paused: result.data.paused } : x)) },
    );
    toast({
      tone: 'success',
      title: result.data.paused ? `${j.name} paused` : `${j.name} resumed`,
      detail: result.data.paused ? 'Its ticks are recorded skipped, for the whole platform' : 'Its schedule runs again',
    });
  };
  const runJob = summary ? (overview?.jobs.find((j) => j.key === `${summary.module_id}/${summary.job}`) ?? null) : null;

  const showFailures = () => {
    go({ view: 'runs', job: null, statuses: FAILED });
    onFailuresSeen?.();
  };

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(JOB_EXPORT_HEADERS, table.shown.map(jobExportRow), format, `orchestrations_${date}`, 'Orchestrations');
  };

  const header = location.job ? (
    <PageHeader
      leading={<SettingsBackButton label={title} onClick={() => go({ job: null })} />}
      title={job?.name ?? splitKey(location.job)[1]}
      badge={job ? `${jobKind(job)} · ${TYPE_LABELS[triggerClass(job)].toLowerCase()}` : undefined}
      description={
        job ? (
          <>
            <span className="data-mono" title={job.module_id}>
              {job.module_id}
            </span>
            {job.description && <> · {job.description}</>}
          </>
        ) : undefined
      }
      actions={
        job && mayRun(job) ? (
          <Button size="sm" onClick={() => startTrigger(job)}>
            <Play size={14} aria-hidden="true" /> Run now
          </Button>
        ) : undefined
      }
    />
  ) : (
    <PageHeader
      title={title}
      // One count: the orchestrations the pickers and the search keep, of all of them.
      badge={overview ? countLabel(table.shown.length, jobs.length, 'orchestration') : undefined}
      description={description}
      actions={
        location.view === 'jobs' && overview ? (
          <UsersExportMenu onExport={exportShown} disabled={table.shown.length === 0} />
        ) : undefined
      }
    />
  );

  return (
    <Tooltip.Provider>
      <div className="data-explorer jobs-root orch-root">
        <section className="orch-main" aria-label={title}>
          {header}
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
                statuses={location.statuses}
                selectedRun={location.run}
                onStatuses={(statuses) => go({ statuses })}
                onOpenRun={openRun}
              />
            ) : overview ? (
              <Notice tone="warning">This job is not declared by any loaded or registered module anymore.</Notice>
            ) : (
              <Loading label="Loading orchestrations…" />
            )
          ) : (
            <>
              {/* The page's tabs, on top: Overview (a workspace's), Orchestrations, Runs. */}
              <Tabs
                label="Orchestrations views"
                value={location.view}
                onChange={(view) => go({ view })}
                items={dashboard ? VIEWS : VIEWS.filter((v) => v.id !== 'overview')}
              />
              {location.view === 'overview' ? (
                overview ? (
                  <JobsDashboard
                    jobs={picked}
                    failures={failures}
                    onOpenJob={(j) => go({ job: j.key, statuses: [] })}
                    onShowFailures={showFailures}
                    timeline={
                      <JobsGantt
                        jobs={picked}
                        runs={ganttRuns}
                        window={ganttWindow}
                        loading={ganttLoading}
                        onWindow={setGanttWindow}
                        onOpenJob={(j) => go({ job: j.key, statuses: [] })}
                        onOpenRun={openRun}
                      />
                    }
                  />
                ) : (
                  <Loading label="Loading orchestrations…" />
                )
              ) : (
                <>
                  <div className="orch-toolbar" role="toolbar" aria-label="Orchestrations toolbar">
                    {location.view === 'jobs' ? (
                      <SearchBox
                        ref={searchRef}
                        className="orch-search"
                        placeholder="Search orchestrations…"
                        value={table.search}
                        onChange={table.setSearch}
                      />
                    ) : (
                      <span className="orch-search" />
                    )}
                    {pickers && (
                      <>
                        <SettingsFilterSelect
                          label="Module"
                          value={location.module ?? ''}
                          onChange={(module) => go({ module: module || null })}
                          options={modules}
                        />
                        <SettingsFilterSelect
                          label="Type"
                          value={location.type}
                          onChange={(type) => go({ type: type as TypeFilter })}
                          options={TYPE_FILTERS}
                        />
                      </>
                    )}
                    {location.view === 'runs' && (
                      <StatusSelect value={location.statuses} onChange={(statuses) => go({ statuses })} />
                    )}
                  </div>
                  {location.view === 'jobs' && table.narrowed && (
                    <p className="-mt-2 text-xs">
                      <SettingsTableClear table={table} />
                    </p>
                  )}
                  {location.view === 'runs' ? (
                    <div className="space-y-4">
                      <RunsTable runs={runs} selected={location.run} showJob onOpen={openRun} />
                      {next && runs && (
                        <div className="data-load-more">
                          <Button variant="secondary" size="sm" onClick={loadMore}>
                            Load older runs
                          </Button>
                        </div>
                      )}
                    </div>
                  ) : overview ? (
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
                    />
                  ) : (
                    <Loading label="Loading orchestrations…" />
                  )}
                </>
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
  );
}
