'use client';

/**
 * The runs of the task, by column, newest first: its agent, its state, when it started. A run
 * opens its agent session, read only, from the run's events route (anyone who may read the
 * task reads it). Its owner gets a link to the session's page, where they prompt and answer.
 * Stop (`StopRun`) says the true result: a stop that this server cannot do is refused, and
 * the refusal shows. A run that waits for a free place says how many starts are ahead, and Stop
 * ends its wait. Start (`StartRun`) starts an agent of the task's column that starts by hand.
 */
import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { ChevronDown, ChevronRight, ExternalLink, Play, Square } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { dateTime, formatter } from '@/i18n/format';
import { AgentSessionView } from '@/components/agent-session/agent-session-view';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { timeAgo } from '@/lib/notifications/inbox-model';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import {
  agentLabel,
  groupRuns,
  isLiveRun,
  manualAgents,
  runStateLabel,
  runStateTone,
} from '@/lib/work/task-panel';
import { placeWait } from '@/lib/work/board-model';
import { may, type Run } from '@/lib/work/types';
import type { PanelState } from './panel-state';

export function agentSessionPath(workspaceId: string, sessionId: string): string {
  return `/workspace/${workspaceId}/agent-sessions/${encodeURIComponent(sessionId)}`;
}

/**
 * Which of these sessions the signed-in person owns: each is read once as the caller (only its
 * owner, or a platform admin, may read it); a refusal reads as not theirs.
 */
export function useOwnedSessions(api: AgentSessionsApi, sessionIds: readonly string[], me: string | null): ReadonlySet<string> {
  const [owned, setOwned] = useState<ReadonlyMap<string, boolean>>(new Map());
  const key = [...new Set(sessionIds)].sort().join('\n');
  useEffect(() => {
    if (!me) return;
    const controller = new AbortController();
    const ids = key ? key.split('\n') : [];
    for (const id of ids) {
      if (owned.has(id)) continue;
      api.get(id, controller.signal).then(
        (session) => {
          if (!controller.signal.aborted) setOwned((map) => new Map(map).set(id, session.owner === me));
        },
        () => {
          if (!controller.signal.aborted) setOwned((map) => new Map(map).set(id, false));
        },
      );
    }
    return () => controller.abort();
    // `owned` is read to skip the ones known: not a reason to read again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, key, me]);
  return useMemo(() => new Set([...owned].filter(([, mine]) => mine).map(([id]) => id)), [owned]);
}

export function TaskRuns({ panel, sessionsApi }: { panel: PanelState; sessionsApi: AgentSessionsApi }) {
  const t = useTranslations('work.runs');
  const { api, task, detail, definition, allowed, workspaceId } = panel;
  // An agent session's owner is the caller's IAM principal, not the Nexus user id.
  const me = detail.you ?? null;
  const groups = groupRuns(detail.runs, definition);
  const owned = useOwnedSessions(
    sessionsApi,
    detail.runs.flatMap((run) => (run.session_id ? [run.session_id] : [])),
    me,
  );
  const [open, setOpen] = useState<string | null>(null);
  const [stopping, setStopping] = useState<Run | null>(null);
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState<string | null>(null);
  const startable = may(allowed, 'StartRun') ? manualAgents(definition, task.stage) : [];
  const canStop = may(allowed, 'StopRun');

  const stop = async () => {
    if (!stopping) return;
    setBusy(true);
    try {
      const run = await api.stopRun(task.id, stopping.id);
      setStopping(null);
      if (isLiveRun(run)) {
        // The service kept it live: say why, never "stopped".
        toast({ tone: 'error', title: t('notStopped'), detail: run.error ?? t('stillLive') });
        panel.reload();
      } else {
        toast({ tone: 'success', title: stopping.status === 'waiting' ? t('waitEnded') : t('stoppedNow') });
        panel.done();
      }
    } catch (error) {
      setStopping(null);
      panel.report(error, t('notStopped'));
      panel.reload();
    } finally {
      setBusy(false);
    }
  };

  const start = async (agent: string) => {
    setStarting(agent);
    try {
      const run = await api.startRun(task.id, agent);
      if (run.session_id) setOpen(run.id);
      panel.done();
    } catch (error) {
      panel.report(error, t('notStarted'));
    } finally {
      setStarting(null);
    }
  };

  return (
    <section className="work-panel-section" aria-labelledby="work-panel-runs">
      <h2 id="work-panel-runs" className="work-panel-section-title">
        {t('title')}{' '} {detail.runs.length > 0 && <span className="work-panel-count">{detail.runs.length}</span>}
      </h2>
      {startable.length > 0 && (
        <div className="work-panel-actions">
          {startable.map((agent) => (
            <Button
              key={agent.id}
              size="sm"
              variant="secondary"
              disabled={starting !== null}
              onClick={() => void start(agent.id)}
              data-testid="work-run-start"
            >
              {starting === agent.id ? <Spinner size={12} /> : <Play size={12} aria-hidden="true" />}
              {t('start', { agent: agent.label || agent.id })}
            </Button>
          ))}
        </div>
      )}
      {groups.length === 0 ? (
        <p className="work-panel-none">{t('none')}</p>
      ) : (
        groups.map((group) => (
          <div key={group.column} className="work-panel-run-group" data-testid="work-run-group">
            <h3 className="work-panel-run-group-title">{group.label}</h3>
            <ul className="work-panel-runs" aria-label={t('runsIn', { column: group.label })}>
              {group.runs.map((run) => {
                const live = isLiveRun(run);
                const wait = placeWait(run);
                const expanded = open === run.id && run.session_id !== null;
                const agent = agentLabel(definition, run.agent);
                return (
                  <li key={run.id} className="work-panel-run" data-testid="work-run" data-run-id={run.id}>
                    <div className="work-panel-run-line">
                      <button
                        type="button"
                        className="work-panel-run-toggle"
                        aria-expanded={expanded}
                        disabled={run.session_id === null}
                        title={run.session_id === null ? t('noSession') : expanded ? t('hideEvents') : t('showEvents')}
                        onClick={() => setOpen(expanded ? null : run.id)}
                      >
                        {expanded ? <ChevronDown size={12} aria-hidden="true" /> : <ChevronRight size={12} aria-hidden="true" />}
                        <span className="work-panel-run-agent">{agent}</span>
                      </button>
                      <Badge variant={runStateTone(run.status)}>{runStateLabel(run.status)}</Badge>
                      <time className="work-panel-row-meta" dateTime={run.started_at} title={dateTime(formatter(), run.started_at)}>
                        {timeAgo(run.started_at)}
                      </time>
                      <span className="work-panel-run-actions">
                        {run.session_id && owned.has(run.session_id) && (
                          <Link
                            href={agentSessionPath(workspaceId, run.session_id)}
                            className="work-panel-link-button"
                            data-testid="work-run-open-session"
                          >
                            <ExternalLink size={12} aria-hidden="true" />
                            {t('openSession')}
                          </Link>
                        )}
                        {live && canStop && (
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => setStopping(run)}
                            data-testid="work-run-stop"
                          >
                            <Square size={12} aria-hidden="true" />
                            {t('stop')}
                          </Button>
                        )}
                      </span>
                    </div>
                    {wait && (
                      <p className="work-panel-run-wait" data-testid="work-run-wait">
                        {wait}
                      </p>
                    )}
                    {run.error && <p className="work-panel-run-error">{run.error}</p>}
                    {expanded && run.session_id && (
                      <div className="work-panel-run-session" data-testid="work-run-session">
                        <AgentSessionView
                          // A run that is live again opens its stream again (its last one ended).
                          key={`${run.id}:${live ? 'live' : 'ended'}`}
                          sessionId={run.session_id}
                          api={sessionsApi}
                          readOnly
                          events={{
                            path: api.runEventsPath(task.id, run.id),
                            title: agent,
                            subtitle: `${group.label} · ${runStateLabel(run.status)}`,
                          }}
                        />
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        ))
      )}
      <ConfirmDialog
        open={stopping !== null}
        title={stopping?.status === 'waiting' ? t('endWaitTitle') : t('stopTitle')}
        description={
          stopping
            ? t(stopping.status === 'waiting' ? 'endWaitDetail' : 'stopDetail', { agent: agentLabel(definition, stopping.agent) })
            : undefined
        }
        confirmLabel={t('stop')}
        busy={busy}
        onConfirm={() => void stop()}
        onCancel={() => setStopping(null)}
      />
    </section>
  );
}
