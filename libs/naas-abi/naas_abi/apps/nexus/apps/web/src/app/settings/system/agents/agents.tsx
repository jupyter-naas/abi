'use client';

/**
 * The Agents tab: every remote agent run across the modules that host agents,
 * newest first, and one run with its caller, owner, events and trace. A running
 * run can be cancelled; the API audits it and the owning host stops it.
 */
import '../data/data.css';
import '../orchestrations/jobs.css';
import './agents.css';

import { useEffect, useMemo, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import * as Tooltip from '@radix-ui/react-tooltip';
import { AlertTriangle, Bot, MessageSquare, RefreshCw, Square, Waypoints, X } from 'lucide-react';
import type { Failure } from '../data/data-api';
import { absoluteTime } from '../data/data-model';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import { toast } from '@/components/ui/toast';
import { Property, Hint, RelativeTime, StatusPill, useNow } from '../data/data-ui';
import { CopyButton } from '@/components/ui/copy-button';
import { formatMs, moduleLabel } from '../orchestrations/jobs-model';
import { createAgentsApi, type AgentsApi } from './agents-api';
import { STATUS_FILTERS, isActive, isCancellable, runDuration, splitKey, statusLabel, statusTone } from './agents-model';
import type { AgentRunDetail, AgentRunSummary } from './agents-types';
import { systemTracePath } from '../system-tabs';
import { usePoll } from '../use-poll';
import { StopAllAgents } from './stop-all';

const RUNS_MS = 5000;
const LIVE_RUN_MS = 1500;
const PAGE = 50;

function AgentStatus({ status }: { status: string }) {
  const text = useText();
  return <StatusPill tone={statusTone(status)} label={text(statusLabel(status))} pulse={isActive(status)} />;
}

function Duration({ run }: { run: AgentRunSummary }) {
  const now = useNow(isActive(run.status) ? 1000 : 60_000);
  return <span className="data-num">{formatMs(runDuration(run, now))}</span>;
}

function StatusFilter({ value, onChange }: { value: string[]; onChange: (statuses: string[]) => void }) {
  const t = useTranslations('settings.platform.system.agents');
  const items = useMemo(() => STATUS_FILTERS.map((f) => ({ id: f.id, label: t(`filters.${f.id}`) })), [t]);
  const active = STATUS_FILTERS.find((f) => f.statuses.join(',') === value.join(','))?.id ?? 'all';
  return (
    <Tabs
      variant="segmented"
      label={t('statusFilter')}
      value={active}
      onChange={(id) => onChange(STATUS_FILTERS.find((f) => f.id === id)?.statuses ?? [])}
      items={items}
    />
  );
}

function RunsList({
  runs,
  selected,
  onOpen,
}: {
  runs: AgentRunSummary[] | null;
  selected: string | null;
  onOpen: (run: AgentRunSummary) => void;
}) {
  const t = useTranslations('settings.platform.system.agents');
  const tc = useTranslations('common');
  if (runs === null) return <Loading />;
  if (!runs.length) {
    return (
      <EmptyState
        icon={<Bot size={22} strokeWidth={1.5} />}
        title={t('noRuns')}
        description={t('noRunsDescription')}
      />
    );
  }
  return (
    <div className="runs-list agents-list" role="listbox" aria-label={t('runs')}>
      <div className="runs-head" aria-hidden="true">
        <span>{tc('status')}</span>
        <span>{t('agent')}</span>
        <span>{t('invocation')}</span>
        <span>{t('caller')}</span>
        <span>{t('submitted')}</span>
        <span className="data-align-end">{tc('duration')}</span>
      </div>
      {runs.map((run) => (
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
            <AgentStatus status={run.status} />
          </span>
          <span className="runs-job">
            <span className="runs-job-name">{run.agent}</span>
            <span className="data-muted" title={run.module_id}>
              {moduleLabel(run.module_id)}
            </span>
          </span>
          <span className="data-mono runs-id" title={run.invocation_id}>
            {run.invocation_id}
          </span>
          <span className="data-mono agents-caller" title={run.caller}>
            {run.caller || '—'}
          </span>
          <span className="runs-when" title={absoluteTime(run.submitted_at)}>
            <RelativeTime iso={run.submitted_at} />
          </span>
          <span className="data-align-end">
            <Duration run={run} />
          </span>
        </div>
      ))}
    </div>
  );
}

function RunPanel({
  summary,
  detail,
  failure,
  onClose,
  onCancel,
  onOpenTrace,
}: {
  summary: AgentRunSummary | null;
  detail: AgentRunDetail | null;
  failure: Failure | null;
  onClose: () => void;
  onCancel: (run: AgentRunSummary) => void;
  onOpenTrace: (traceId: string) => void;
}) {
  const t = useTranslations('settings.platform.system.agents');
  const tc = useTranslations('common');
  const run = detail ?? summary;
  if (!run) {
    return (
      <aside className="data-inspector run-panel" aria-label={t('selected')}>
        {failure ? <Notice tone="error">{failure.reason}</Notice> : <Loading />}
      </aside>
    );
  }
  return (
    <aside className="data-inspector run-panel" aria-label={t('selected')}>
      <header className="data-inspector-header">
        <div className="data-inspector-top">
          <span className="data-inspector-icon">
            <Bot size={17} aria-hidden="true" />
          </span>
          <div className="data-inspector-heading">
            <h3 dir="auto" className="data-inspector-title own-direction">{run.agent}</h3>
            <div className="data-inspector-id">
              <code className="data-mono">{run.invocation_id}</code>
              <CopyButton value={run.key} label={t('copyKey')} />
            </div>
          </div>
          <Hint label={tc('close')} shortcut="Esc">
            <Button variant="ghost" size="icon" aria-label={tc('close')} onClick={onClose}>
              <X size={16} aria-hidden="true" />
            </Button>
          </Hint>
        </div>
        <div className="data-inspector-facts">
          <AgentStatus status={run.status} />
          <span className="data-fact">
            <span className="data-fact-label">{tc('module')}</span>
            <span className="data-fact-value" title={run.module_id}>
              {moduleLabel(run.module_id)}
            </span>
          </span>
          <span className="data-fact">
            <span className="data-fact-label">{t('took')}</span>
            <span className="data-fact-value">
              <Duration run={run} />
            </span>
          </span>
        </div>
        {(run.error_code || run.error_message) && (
          <Notice
            tone={run.status === 'CANCELLED' ? 'info' : 'error'}
            icon={<AlertTriangle size={14} aria-hidden="true" />}
          >
            <span className="run-error">
              {run.error_code}
              {run.error_message ? ` · ${run.error_message}` : ''}
            </span>
          </Notice>
        )}
        {failure && <Notice tone="error">{failure.reason}</Notice>}
      </header>
      <div className="data-inspector-body">
        <dl className="data-fields">
          <Property label={t('caller')}>
            <code className="data-mono">{run.caller || '—'}</code>
          </Property>
          <Property label={t('thread')}>
            <code className="data-mono">{run.thread_id || '—'}</code>
          </Property>
          <Property label={t('owner')}>
            <code className="data-mono">{run.owner || '—'}</code>
          </Property>
          <Property label={t('submitted')}>{absoluteTime(run.submitted_at)}</Property>
          <Property label={t('finished')}>{run.finished_at ? absoluteTime(run.finished_at) : '—'}</Property>
        </dl>
        <h4 className="agents-events-title">
          {tc('events')} <span className="jobs-tab-count">{run.events}</span>
        </h4>
        {!detail ? (
          <Loading />
        ) : detail.event_list.length ? (
          <ol className="agents-events">
            {detail.event_list.map((event) => (
              <li key={event.sequence} className="agents-event">
                <span className="agents-event-head">
                  <span className="data-num data-muted">{event.sequence}</span>
                  <Badge>{event.event}</Badge>
                </span>
                <pre className="agents-event-text">
                  {event.preview}
                  {event.truncated ? '…' : ''}
                </pre>
              </li>
            ))}
          </ol>
        ) : (
          <EmptyState
            icon={<MessageSquare size={22} strokeWidth={1.5} />}
            title={t('noEvents')}
            description={t('noEventsDescription')}
          />
        )}
      </div>
      <footer className="data-inspector-actions">
        {run.trace_id ? (
          <Button variant="secondary" size="sm" onClick={() => onOpenTrace(run.trace_id)}>
            <Waypoints size={14} aria-hidden="true" /> {t('openTrace')}
          </Button>
        ) : null}
        <span className="data-spacer" />
        {isCancellable(run.status) && (
          <Hint label={t('cancelHint')}>
            <Button variant="destructive-ghost" size="sm" onClick={() => onCancel(run)}>
              <Square size={13} aria-hidden="true" /> {tc('cancel')}
            </Button>
          </Hint>
        )}
      </footer>
    </aside>
  );
}

function CancelDialog({
  run,
  onConfirm,
  onClose,
}: {
  run: AgentRunSummary;
  onConfirm: () => Promise<Failure | null>;
  onClose: () => void;
}) {
  const t = useTranslations('settings.platform.system.agents');
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const submit = async () => {
    setBusy(true);
    const result = await onConfirm();
    setBusy(false);
    if (result) setFailure(result);
  };
  return (
    <ConfirmDialog
      open
      title={t('cancelTitle', { agent: run.agent })}
      confirmLabel={busy ? t('cancelling') : t('cancelRun')}
      cancelLabel={t('keepRunning')}
      busy={busy}
      error={failure?.reason}
      onConfirm={submit}
      onCancel={onClose}
    >
      <p className="text-muted-foreground">
        {t.rich('cancelBody', {
          invocation: run.invocation_id,
          owner: run.owner,
          code: (chunks) => <code className="data-mono">{chunks}</code>,
        })}
      </p>
    </ConfirmDialog>
  );
}

export function AgentsTab({ api: injected, nonce = 0 }: { api?: AgentsApi; nonce?: number }) {
  const api = useMemo(() => injected ?? createAgentsApi(), [injected]);
  const router = useRouter();
  const t = useTranslations('settings.platform.system.agents');
  const tc = useTranslations('common');
  const [statuses, setStatuses] = useState<string[]>([]);
  const [runs, setRuns] = useState<AgentRunSummary[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<AgentRunDetail | null>(null);
  const [runFailure, setRunFailure] = useState<Failure | null>(null);
  const [cancelling, setCancelling] = useState<AgentRunSummary | null>(null);
  const [reloads, setReloads] = useState(0);
  const loadedMore = useRef(false);

  useEffect(() => {
    setRuns(null);
    loadedMore.current = false;
  }, [statuses]);
  usePoll(
    (signal) =>
      api.runs({ statuses, limit: PAGE }, signal).then((result) => {
        if (signal.aborted) return;
        if (!result.ok) {
          setFailure(result);
          setRuns((prev) => prev ?? []);
          return;
        }
        setFailure(null);
        if (!loadedMore.current) {
          setRuns(result.data.runs);
          setNext(result.data.next);
          return;
        }
        setRuns((prev) => {
          const fresh = new Set(result.data.runs.map((r) => r.key));
          return [...result.data.runs, ...(prev ?? []).filter((r) => !fresh.has(r.key))];
        });
      }),
    RUNS_MS,
    true,
    [api, statuses, nonce, reloads],
  );

  const loadMore = () => {
    if (!next) return;
    loadedMore.current = true;
    void api.runs({ statuses, before: next, limit: PAGE }).then((result) => {
      if (!result.ok) return;
      setRuns((prev) => {
        const seen = new Set((prev ?? []).map((r) => r.key));
        return [...(prev ?? []), ...result.data.runs.filter((r) => !seen.has(r.key))];
      });
      setNext(result.data.next);
    });
  };

  const summary = useMemo(() => runs?.find((r) => r.key === selected) ?? null, [runs, selected]);
  const live = detail ? isActive(detail.status) : true;
  useEffect(() => {
    setDetail(null);
    setRunFailure(null);
  }, [selected]);
  usePoll(
    (signal) => {
      if (!selected) return;
      const [module, id] = splitKey(selected);
      return api.run(module, id, signal).then((result) => {
        if (signal.aborted) return;
        if (result.ok) {
          setDetail(result.data);
          setRunFailure(null);
        } else setRunFailure(result);
      });
    },
    LIVE_RUN_MS,
    Boolean(selected) && live,
    [api, selected],
  );

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && selected && !cancelling) setSelected(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const submitCancel = async () => {
    if (!cancelling) return null;
    const result = await api.cancel(cancelling.module_id, cancelling.run_id);
    if (!result.ok) return result;
    toast({ tone: 'success', title: t('cancelSent', { agent: cancelling.agent }), detail: t('auditRecorded') });
    setCancelling(null);
    setReloads((n) => n + 1);
    return null;
  };

  const running = (runs ?? []).filter((r) => isActive(r.status)).length;

  return (
    <Tooltip.Provider>
      <div className="data-explorer jobs-root">
        <section className="data-main jobs-main" aria-label={t('runs')}>
          <header className="data-service-header">
            {/* The page's frame holds the title; this line is the summary. */}
            <div className="data-service-heading">
              <p className="data-service-description">
                {runs
                  ? t('summary', { count: runs.length, running })
                  : t('intro')}
              </p>
            </div>
            <div className="data-service-actions">
              <Hint label={tc('refresh')}>
                <Button variant="secondary" size="icon" aria-label={tc('refresh')} onClick={() => setReloads((n) => n + 1)}>
                  <RefreshCw size={14} aria-hidden="true" />
                </Button>
              </Hint>
            </div>
          </header>
          <StopAllAgents nonce={nonce + reloads} />
          <div className="data-toolbar">
            <span className="data-crumb-current">{t('allRuns')}</span>
            <StatusFilter value={statuses} onChange={setStatuses} />
          </div>
          <div className="data-browser">
            {failure && (
              <Notice tone="warning" className="mx-6 mt-3">
                {failure.source && <strong>{failure.source}</strong>}
                {failure.source ? ': ' : ''}
                {failure.reason}
              </Notice>
            )}
            <RunsList runs={runs} selected={selected} onOpen={(run) => setSelected(run.key)} />
            {next && runs && (
              <div className="data-load-more">
                <Button variant="secondary" size="sm" onClick={loadMore}>
                  {t('loadOlder')}
                </Button>
              </div>
            )}
          </div>
        </section>
        {selected && (
          <RunPanel
            summary={summary}
            detail={detail}
            failure={runFailure}
            onClose={() => setSelected(null)}
            onCancel={setCancelling}
            onOpenTrace={(traceId) => router.push(systemTracePath(traceId))}
          />
        )}
        {cancelling && <CancelDialog run={cancelling} onConfirm={submitCancel} onClose={() => setCancelling(null)} />}
      </div>
    </Tooltip.Provider>
  );
}
