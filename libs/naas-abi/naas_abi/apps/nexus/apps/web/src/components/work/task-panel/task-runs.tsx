'use client';

/**
 * The agents that worked on the task, newest first: the state of each in a sign, what it works with,
 * and how long ago it started. A click shows its session, read only, from the run's events route
 * (anyone who may read the task reads it: `RunSession`); there, its owner has a link to the session's
 * page, where they prompt and answer. Stop (`StopRun`) says the true result: a stop that this server cannot
 * do is refused, and the refusal shows. A run that waits for a free place says how many starts are
 * ahead, and Stop ends its wait. Start (`StartRun`) starts an agent of the task's column that starts
 * by hand.
 */
import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { ArrowLeft, ChevronRight, ExternalLink, Square } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { AgentSessionView } from '@/components/agent-session/agent-session-view';
import { AgentSettingsLine } from '@/components/agent-session/agent-settings-line';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { StateSign, type SignState } from '@/components/ui/state-sign';
import { toast } from '@/components/ui/toast';
import { Since } from '@/components/work/since';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSession } from '@/lib/agent-sessions/types';
import { shortCost, workedText } from '@/lib/agent-sessions/usage-format';
import { placeWait } from '@/lib/work/board-model';
import { agentLabel, columnLabel, isLiveRun, runsInOrder, runStateLabel } from '@/lib/work/task-panel';
import { may, type Run } from '@/lib/work/types';
import type { PanelState } from './panel-state';
import { Section } from './section';
import { agentSessionPath } from './task-requests';

/** The runs shown before "Show earlier". */
export const RUNS_SHOWN = 5;

const SIGNS: Record<string, SignState> = { running: 'run', starting: 'run', failed: 'fail', exited: 'done' };

/** The states that a run also says in words; its sign says the others. */
const ENDED_BADLY = new Set(['failed', 'stopped']);

/** The sign of a run; one that asks needs the reader only when they own its session. */
export function runSign(run: Pick<Run, 'status'>, mine: boolean): SignState {
  if (run.status === 'needs_you') return mine ? 'need' : 'wait';
  return SIGNS[run.status] ?? 'wait';
}

export type SessionsRead = ReadonlyMap<string, AgentSession | null>;

/** The reader owns the run's session; null while it is not read. */
export function ownsRun(run: Pick<Run, 'session_id'>, sessions: SessionsRead, you: string | null | undefined): boolean | null {
  if (!run.session_id) return false;
  const session = sessions.get(run.session_id);
  if (session === undefined) return null;
  return session !== null && you !== null && you !== undefined && session.owner === you;
}

/** How long a run that ended took, and what its agent cost; for a reader who may read its session. */
export function spentWords(run: Pick<Run, 'started_at' | 'ended_at'>, { usage }: Pick<AgentSession, 'usage'>): string {
  const ms = run.ended_at ? Date.parse(run.ended_at) - Date.parse(run.started_at) : 0;
  return [ms > 0 && workedText(ms), usage?.cost != null && shortCost(usage.cost, usage.currency)].filter(Boolean).join(' · ');
}

export function TaskRuns({
  panel,
  sessions,
  startable,
  starting,
  onStart,
  onOpenRun,
}: {
  panel: PanelState;
  sessions: SessionsRead;
  /** The agents of the task's column that the reader may start here. */
  startable: readonly { id: string; label: string }[];
  starting: string | null;
  onStart: (agent: string) => void;
  onOpenRun: (runId: string) => void;
}) {
  const t = useTranslations('work.runs');
  const { detail, definition } = panel;
  const [all, setAll] = useState(false);
  const runs = runsInOrder(detail.runs);
  const shown = all ? runs : runs.slice(0, RUNS_SHOWN);

  return (
    <Section title={t('title')} testId="work-runs">
      {runs.length === 0 ? (
        <p className="work-panel-none">{t('none')}</p>
      ) : (
        <ul className="work-panel-rows" aria-label={t('title')}>
          {shown.map((run) => {
            const mine = ownsRun(run, sessions, detail.you) === true;
            const session = run.session_id ? (sessions.get(run.session_id) ?? null) : null;
            const agent = agentLabel(definition, run.agent);
            return (
              <li key={run.id} className="work-panel-run" data-testid="work-run" data-run-id={run.id}>
                <div className="work-panel-run-line">
                  <button
                    type="button"
                    className="work-panel-row work-panel-run-open"
                    disabled={run.session_id === null}
                    title={[columnLabel(definition, run.column), run.session_id === null ? t('noSession') : t('showEvents')].join(' · ')}
                    onClick={() => onOpenRun(run.id)}
                    data-testid="work-run-events"
                  >
                    <StateSign state={runSign(run, mine)} label={runStateLabel(run.status)} />
                    <span className="work-panel-run-words">
                      <span className="work-panel-run-agent">{agent}</span>
                      <span className="work-panel-run-about">
                        {session && <AgentSettingsLine settings={session.settings ?? null} />}
                        {ENDED_BADLY.has(run.status) && <span>{runStateLabel(run.status)}</span>}
                        {session && spentWords(run, session) && <span className="work-panel-run-spent" data-testid="work-run-spent">{spentWords(run, session)}</span>}
                      </span>
                    </span>
                    <Since at={run.started_at} className="work-panel-row-meta" />
                    {run.session_id !== null && <ChevronRight size={14} aria-hidden="true" className="work-panel-row-go rtl:-scale-x-100" />}
                  </button>
                  <StopRun panel={panel} run={run} />
                </div>
                {placeWait(run) && (
                  <p className="work-panel-run-note" data-testid="work-run-wait">
                    {placeWait(run)}
                  </p>
                )}
                {run.error && <p className="work-panel-run-note work-panel-error">{run.error}</p>}
              </li>
            );
          })}
        </ul>
      )}
      {(startable.length > 0 || runs.length > shown.length) && (
        <div className="work-panel-actions">
          {startable.map((agent) => (
            <Button key={agent.id} size="sm" variant="secondary" disabled={starting !== null} onClick={() => onStart(agent.id)} data-testid="work-run-start">
              {t('start', { agent: agent.label || agent.id })}
            </Button>
          ))}
          {runs.length > shown.length && (
            <Button size="sm" variant="ghost" onClick={() => setAll(true)} data-testid="work-runs-earlier">
              {t('earlier', { count: runs.length - shown.length })}
            </Button>
          )}
        </div>
      )}
    </Section>
  );
}

/** Stop, on a run that is live, for a reader who may; it asks first. */
function StopRun({ panel, run, withText = false }: { panel: PanelState; run: Run; withText?: boolean }) {
  const t = useTranslations('work.runs');
  const { api, task, definition, allowed } = panel;
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  if (!isLiveRun(run) || !may(allowed, 'StopRun')) return null;
  const waits = run.status === 'waiting';

  const stop = async () => {
    setBusy(true);
    try {
      const stopped = await api.stopRun(task.id, run.id);
      if (isLiveRun(stopped)) {
        // The service kept it live: say why, never "stopped".
        toast({ tone: 'error', title: t('notStopped'), detail: stopped.error ?? t('stillLive') });
        panel.reload();
      } else {
        toast({ tone: 'success', title: waits ? t('waitEnded') : t('stoppedNow') });
        panel.done();
      }
    } catch (error) {
      panel.report(error, t('notStopped'));
      panel.reload();
    } finally {
      setAsking(false);
      setBusy(false);
    }
  };

  return (
    <>
      <Button
        size={withText ? 'sm' : 'icon'}
        variant="ghost"
        aria-label={t('stop')}
        title={t('stop')}
        onClick={() => setAsking(true)}
        data-testid="work-run-stop"
      >
        <Square size={12} aria-hidden="true" />
        {withText && t('stop')}
      </Button>
      <ConfirmDialog
        open={asking}
        title={waits ? t('endWaitTitle') : t('stopTitle')}
        description={t(waits ? 'endWaitDetail' : 'stopDetail', { agent: agentLabel(definition, run.agent) })}
        confirmLabel={t('stop')}
        busy={busy}
        onConfirm={() => void stop()}
        onCancel={() => setAsking(false)}
      />
    </>
  );
}

/** The session of one run in place of the task, with the way back. */
export function RunSession({
  panel,
  run,
  mine,
  sessionsApi,
  onBack,
}: {
  panel: PanelState;
  run: Run;
  mine: boolean;
  sessionsApi: AgentSessionsApi;
  onBack: () => void;
}) {
  const t = useTranslations('work.runs');
  const { api, task, definition, workspaceId } = panel;
  const back = useRef<HTMLButtonElement>(null);
  useEffect(() => back.current?.focus(), []);
  const agent = agentLabel(definition, run.agent);
  const live = isLiveRun(run);
  if (!run.session_id) return null;
  return (
    <div className="work-panel-session" data-testid="work-run-session">
      <div className="work-panel-session-bar">
        <Button ref={back} size="sm" variant="ghost" onClick={onBack} data-testid="work-run-back">
          <ArrowLeft size={14} aria-hidden="true" className="rtl:-scale-x-100" />
          {t('backToTask')}
        </Button>
        <span className="work-panel-spacer" />
        {mine && (
          <Link href={agentSessionPath(workspaceId, run.session_id)} className="work-panel-link-button" data-testid="work-run-open-session">
            <ExternalLink size={12} aria-hidden="true" />
            {t('openSession')}
          </Link>
        )}
        <StopRun panel={panel} run={run} withText />
      </div>
      <div className="work-panel-session-view">
        <AgentSessionView
          // A run that is live again opens its stream again (its last one ended).
          key={`${run.id}:${live ? 'live' : 'ended'}`}
          sessionId={run.session_id}
          api={sessionsApi}
          readOnly
          events={{
            path: api.runEventsPath(task.id, run.id),
            title: agent,
            subtitle: `${columnLabel(definition, run.column)} · ${runStateLabel(run.status)}`,
          }}
        />
      </div>
    </div>
  );
}
