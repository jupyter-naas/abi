'use client';

/**
 * The facts of a session, in the column beside its text or, where there is no room for one, in a dialog:
 * its task, its agent, its branch and pull request, its plan, the files it changed, and what it used.
 */
import { useEffect, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { useTranslations } from 'next-intl';
import { Ltr } from '@/components/ui/ltr';
import { StageSegments } from '@/components/ui/stage-progress';
import { workTaskPath } from '@/app/workspace/[workspaceId]/work/lib/work-route';
import type { PlanEntry, SessionView } from '@/lib/agent-sessions/reducer';
import { effortWords, modelWords, UNKNOWN } from '@/lib/agent-sessions/settings';
import { changedFiles, shortPath } from '@/lib/agent-sessions/steps';
import type { AgentSettings, SessionUsage } from '@/lib/agent-sessions/types';
import { compactCount, shortCost, workedText } from '@/lib/agent-sessions/usage-format';
import { PlanList } from './tool-steps';
import type { SessionTask } from './use-session-task';

/** The files shown before "Show all". */
const FILES_SHOWN = 8;

export function Part({ title, about, children, testId }: { title: string; about?: ReactNode; children: ReactNode; testId?: string }) {
  return (
    <section className="agent-session-fact" data-testid={testId}>
      <h2>
        {title}
        {about && <span> {about}</span>}
      </h2>
      {children}
    </section>
  );
}

/** The plan as the agent last said it. */
function lastPlan(view: SessionView): PlanEntry[] | null {
  for (let turn = view.turns.length - 1; turn >= 0; turn -= 1) {
    const plan = view.turns[turn].items.findLast((item) => item.type === 'plan');
    if (plan?.type === 'plan') return plan.entries;
  }
  return null;
}

/** The minutes that the agent worked, the running turn too. */
function useWorked({ ms, since }: SessionView['worked']): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (since === null) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 10_000);
    return () => window.clearInterval(timer);
  }, [since]);
  return since === null ? ms : ms + Math.max(0, now - Date.parse(since));
}

/** The view has the newest numbers; the session's own show while its events are read. */
export function usageOf(view: SessionView, stored: SessionUsage | null | undefined): SessionView['usage'] {
  const context =
    view.usage.context ??
    (stored?.context_used != null && stored.context_size != null ? { used: stored.context_used, size: stored.context_size } : null);
  const cost = view.usage.cost ?? (stored?.cost != null ? { amount: stored.cost, currency: stored.currency ?? 'USD' } : null);
  return { context, cost };
}

/** What the session used: its context, its work time and its cost; nothing when nothing is known. */
export function UsePart({ context, cost, worked = 0, lastTurn = 0 }: SessionView['usage'] & { worked?: number; lastTurn?: number }) {
  const t = useTranslations('agentSessions.facts');
  const percent = context && context.size > 0 ? Math.min(100, Math.round((context.used / context.size) * 100)) : 0;
  const spent = [worked > 0 && workedText(worked), cost && shortCost(cost.amount, cost.currency)].filter(Boolean).join(' · ');
  if (!context && !spent && lastTurn <= 0) return null;
  return (
    <Part title={t('use')} testId="agent-session-use">
      <p className="agent-session-use">
        {context && <span>{t('context', { used: compactCount(context.used), size: compactCount(context.size) })}</span>}
        {spent && <span className="agent-session-spent">{spent}</span>}
      </p>
      {context && (
        <span className="agent-session-meter" role="meter" aria-label={t('contextUsed')} aria-valuemin={0} aria-valuemax={context.size} aria-valuenow={context.used}>
          <span style={{ width: `${percent}%` }} />
        </span>
      )}
      {lastTurn > 0 && <p className="agent-session-note">{t('lastTurn', { count: lastTurn })}</p>}
    </Part>
  );
}

export function SessionFacts({
  workspaceId,
  task,
  view,
  atWork,
  settings,
  runsOn,
  placement,
  profile,
  repository,
  branch,
  stored,
}: {
  workspaceId: string | null;
  task: SessionTask | null;
  view: SessionView;
  /** The agent works now. */
  atWork: boolean;
  settings: AgentSettings | null;
  /** The login it runs on, in words. */
  runsOn: string | null;
  /** The machine it runs on, in words; null on the platform. */
  placement: ReactNode;
  /** The name of its profile, where it is not the program's. */
  profile: string | null;
  repository: string | null;
  /** Its branch and pull request. */
  branch: ReactNode;
  stored: SessionUsage | null | undefined;
}) {
  const t = useTranslations('agentSessions.facts');
  const tTimeline = useTranslations('agentSessions.timeline');
  const [all, setAll] = useState(false);
  const files = changedFiles(view.tools);
  const plan = lastPlan(view);
  const { context, cost } = usageOf(view, stored);
  const worked = useWorked(view.worked);
  const tokens = view.turns.findLast((turn) => turn.tokens !== null)?.tokens ?? null;
  const total = tokens ? (tokens.total ?? (tokens.input ?? 0) + (tokens.output ?? 0)) : 0;

  return (
    <div className="agent-session-facts" data-testid="agent-session-facts">
      {task && workspaceId && (
        <Part title={t('task')} testId="agent-session-task">
          <Link href={workTaskPath(workspaceId, task.id)} className="agent-session-fact-task touch-target" dir="auto">
            #{task.id} {task.title}
          </Link>
          {task.stage && (
            <>
              <StageSegments
                total={task.stage.total}
                at={task.stage.at}
                state={task.sign}
                label={t('stageOf', { at: task.stage.at + 1, total: task.stage.total, stage: task.stage.label })}
              />
              <p className="agent-session-note">{task.stage.next ? t('stageThen', { stage: task.stage.label, next: task.stage.next }) : task.stage.label}</p>
            </>
          )}
        </Part>
      )}
      <Part title={t('agent')} testId="agent-session-agent-facts">
        <dl>
          {settings?.program && (
            <>
              <dt>{t('program')}</dt>
              <dd>{settings.program}</dd>
            </>
          )}
          <dt>{t('model')}</dt>
          <dd>{modelWords(settings?.model ?? UNKNOWN)}</dd>
          <dt>{t('effort')}</dt>
          <dd>{effortWords(settings?.effort ?? UNKNOWN)}</dd>
          {profile && (
            <>
              <dt>{t('profile')}</dt>
              <dd>{profile}</dd>
            </>
          )}
          {runsOn && (
            <>
              <dt>{t('runsOn')}</dt>
              <dd data-testid="agent-session-credential">{runsOn}</dd>
            </>
          )}
          {placement && (
            <>
              <dt>{t('machine')}</dt>
              <dd>{placement}</dd>
            </>
          )}
          {repository && (
            <>
              <dt>{t('repository')}</dt>
              <dd><Ltr>{repository}</Ltr></dd>
            </>
          )}
        </dl>
      </Part>
      {branch}
      {plan && plan.length > 0 && (
        <Part title={tTimeline('plan')} about={t('planDone', { done: plan.filter((entry) => entry.status === 'completed').length, total: plan.length })} testId="agent-session-plan">
          <PlanList entries={plan} atWork={atWork} />
        </Part>
      )}
      <Part title={t('files')} about={files.length > 0 ? files.length : undefined} testId="agent-session-changed">
        {files.length === 0 ? (
          <p className="agent-session-note">{t('noFiles')}</p>
        ) : (
          <ul className="agent-session-changed">
            {(all ? files : files.slice(0, FILES_SHOWN)).map((file) => (
              <li key={file.path} title={file.path}>
                <span><Ltr>{shortPath(file.path)}</Ltr></span>
                <span className="agent-session-good" dir="ltr">+{file.added}</span>
                <span className="agent-session-bad" dir="ltr">−{file.removed}</span>
              </li>
            ))}
          </ul>
        )}
        {!all && files.length > FILES_SHOWN && (
          <button type="button" className="agent-session-more touch-target" onClick={() => setAll(true)}>
            {t('allFiles', { count: files.length })}
          </button>
        )}
      </Part>
      <UsePart context={context} cost={cost} worked={worked} lastTurn={total} />
    </div>
  );
}
