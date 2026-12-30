'use client';

/**
 * What the task waits for, at its top: an agent that asks (`RunRequests`, answered here by the owner of
 * its session with the same call as in the session), or the next step that is the reader's (`NextStep`:
 * start its agent, approve it, move it, or lift its hold). A reader who may not answer sees that the
 * agent waits for its owner, and no button.
 */
import { useCallback, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { ExternalLink } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { CutNote } from '@/components/agent-session/cut-note';
import { PermissionChoices, QuestionForm, type SendAnswer } from '@/components/agent-session/request-cards';
import { useAgentSession } from '@/components/agent-session/use-agent-session';
import { Button } from '@/components/ui/button';
import { RequestCard } from '@/components/ui/request-card';
import { Skeleton } from '@/components/ui/skeleton';
import { toast } from '@/components/ui/toast';
import { AgentSessionApiError, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentRequest, PermissionRequest, SessionView, ToolStep } from '@/lib/agent-sessions/reducer';
import { columnOf, crossesGate, type NeedsYou } from '@/lib/work/board-model';
import { safeLink } from '@/lib/work/landing';
import { canSendBack } from '@/lib/work/task-changes';
import { agentLabel, columnLabel, runsInOrder } from '@/lib/work/task-panel';
import { may, type Run } from '@/lib/work/types';
import type { PanelState } from './panel-state';

export function agentSessionPath(workspaceId: string, sessionId: string): string {
  return `/workspace/${workspaceId}/agent-sessions/${encodeURIComponent(sessionId)}`;
}

/**
 * What a permission is about: always the request's own title, which the agent's program writes. The
 * input of a step is what the model wrote, and any tool may have a `command` and a `description` there:
 * they count only for a shell, when the title is that same command. All else is no command that runs.
 */
export function permissionText(request: PermissionRequest, step: ToolStep | null): { asked: string | null; reason: string | null; runs: boolean } {
  const input = step && typeof step.input === 'object' && step.input !== null ? (step.input as Record<string, unknown>) : {};
  const text = (value: unknown) => (typeof value === 'string' && value.trim() ? value.trim() : null);
  const asked = text(request.title);
  const runs = asked !== null && step?.kind === 'execute' && text(input.command) === asked;
  return { asked: asked ?? text(step?.title), reason: runs ? text(input.description) : null, runs };
}

/** The requests of one agent that waits: the owner of its session answers here. */
export function RunRequests({
  panel,
  run,
  owner,
  sessionsApi,
}: {
  panel: PanelState;
  run: Run;
  /** The reader owns the run's session; null while that is not read. */
  owner: boolean | null;
  sessionsApi: AgentSessionsApi;
}) {
  const t = useTranslations('work.request');
  const agent = agentLabel(panel.definition, run.agent);
  if (!run.session_id) return null;
  // Whose session it is, is being read: the place of the card, so that nothing jumps.
  if (owner === null) return <Skeleton className="h-24 w-full" />;
  if (!owner) return <RequestCard tone="wait" title={t('waitsForOwner', { agent })} reason={t('waitsForOwnerDetail')} data-testid="work-request-other" />;
  return <OwnRequests key={run.session_id} panel={panel} sessionId={run.session_id} agent={agent} sessionsApi={sessionsApi} />;
}

function OwnRequests({ panel, sessionId, agent, sessionsApi }: { panel: PanelState; sessionId: string; agent: string; sessionsApi: AgentSessionsApi }) {
  const t = useTranslations('work.request');
  const tView = useTranslations('agentSessions.view');
  const { view } = useAgentSession(sessionId, sessionsApi);
  const answer = useCallback<SendAnswer>(
    async (requestId, input) => {
      try {
        await sessionsApi.answer(sessionId, requestId, input);
        return true;
      } catch (err) {
        if (err instanceof AgentSessionApiError && err.kind === 'request_not_open') {
          // Answered or closed already: its answer event shows soon.
          toast({ tone: 'info', title: tView('answeredAlready') });
          return true;
        }
        toast({ tone: 'error', title: tView('answerNotSent'), detail: err instanceof Error ? err.message : undefined });
        return false;
      }
    },
    [sessionId, sessionsApi, tView],
  );
  const link = (
    <Link href={agentSessionPath(panel.workspaceId, sessionId)} className="work-panel-link-button touch-target" data-testid="work-request-session">
      <ExternalLink size={12} aria-hidden="true" />
      {t('openSession')}
    </Link>
  );
  const open = openRequests(view);
  // Not read yet, or a request that only the session can answer (network access): the way to it.
  if (open.length === 0) {
    return <RequestCard title={t('waitsForYou', { agent })} actions={link} data-testid="work-request" />;
  }
  return (
    <>
      {open.map((request) => (
        <OneRequest key={request.requestId} request={request} view={view} agent={agent} onAnswer={answer} link={link} />
      ))}
    </>
  );
}

function openRequests(view: SessionView): AgentRequest[] {
  return view.openRequests.flatMap((id) => {
    const request = view.requests[id];
    return request && !request.answer && !request.closed ? [request] : [];
  });
}

function OneRequest({ request, view, agent, onAnswer, link }: { request: AgentRequest; view: SessionView; agent: string; onAnswer: SendAnswer; link: ReactNode }) {
  const t = useTranslations('work.request');
  if (request.kind === 'permission') {
    const step = request.toolCallId ? (view.tools[request.toolCallId] ?? null) : null;
    const { asked, reason, runs } = permissionText(request, step);
    return (
      <RequestCard
        data-testid="work-request"
        title={runs ? t('wantsToRun', { agent }) : t('asksPermission', { agent })}
        reason={reason}
        command={asked ?? undefined}
        actions={
          <>
            <PermissionChoices request={request} onAnswer={onAnswer} />
            {link}
          </>
        }
      >
        {(request.truncated || step?.truncated) && <CutNote />}
      </RequestCard>
    );
  }
  if (request.kind === 'question') {
    const page = safeLink(request.url);
    return (
      <RequestCard data-testid="work-request" title={t('asks', { agent })} reason={request.message || undefined}>
        {request.truncated && <CutNote />}
        {page && (
          <a className="work-panel-link-button touch-target" href={page} target="_blank" rel="noopener noreferrer">
            <ExternalLink size={12} aria-hidden="true" />
            {t('openLink')}
          </a>
        )}
        <QuestionForm request={request} onAnswer={onAnswer} />
        {link}
      </RequestCard>
    );
  }
  return (
    <RequestCard
      data-testid="work-request"
      title={t('wantsAccess', { agent })}
      command={request.port === null ? request.host : `${request.host}:${request.port}`}
      actions={link}
    />
  );
}

/** The next step of the task when it is the reader's. `onStart` starts an agent of its column. */
export function NextStep({
  panel,
  needs,
  held,
  starting,
  onStart,
  onChanges,
}: {
  panel: PanelState;
  needs: NeedsYou | null;
  /** Why the work service stopped starting its agents, whole. */
  held: string | null;
  starting: string | null;
  onStart: (agent: string) => void;
  onChanges: () => void;
}) {
  const t = useTranslations('work.request');
  const tTask = useTranslations('work.task');
  const tRuns = useTranslations('work.runs');
  const { api, task, detail, definition, allowed } = panel;
  const [busy, setBusy] = useState(false);
  if (!needs || needs.kind === 'answer') return null;
  const column = columnOf(definition, task.stage);
  const label = column?.label ?? task.stage;

  const go = async (run: () => Promise<unknown>, refused: string) => {
    setBusy(true);
    try {
      await run();
      panel.done();
    } catch (error) {
      panel.report(error, refused);
    } finally {
      setBusy(false);
    }
  };

  const edges = definition?.edges.filter((edge) => edge.from === task.stage) ?? [];
  const place = (id: string) => definition?.columns.findIndex((c) => c.id === id) ?? -1;
  const forward = edges.filter((edge) => place(edge.to) > place(task.stage));
  // A person's own ways out; with none (a column with no agent, a hold), the ones that go forward.
  const yours = edges.some((edge) => edge.by === 'you') ? edges.filter((edge) => edge.by === 'you') : forward;
  const start =
    (needs.kind === 'by_hand' || needs.kind === 'held') && may(allowed, 'StartRun')
      ? (column?.agents ?? []).filter((agent) => needs.kind === 'held' || agent.start === 'by_hand')
      : [];
  const starts = start.map((agent) => ({
    id: `start-${agent.id}`,
    mark: 'work-run-start',
    label: tRuns('start', { agent: agent.label || agent.id }),
    off: starting !== null,
    run: () => onStart(agent.id),
  }));
  const ways = yours.flatMap((edge) => {
    const to = columnLabel(definition, edge.to);
    const gate = crossesGate(definition, task.stage, edge.to);
    const allowedTo = gate ? may(allowed, 'ApproveStage') : may(allowed, 'MoveTask');
    if (!allowedTo) return [];
    const take = () =>
      gate ? go(() => api.approveStage(task.id, edge.to), tTask('notApproved')) : go(() => api.moveTask(task.id, edge.to), tTask('notMoved'));
    return [
      {
        id: edge.to,
        mark: gate ? 'work-approve' : 'work-next',
        label: gate ? tTask('approveTo', { column: to }) : t('moveTo', { column: to }),
        off: false,
        run: () => void take(),
      },
    ];
  });
  // The main one is first: the way on when the agents of the column did their work, else to start one.
  const last = runsInOrder(detail.runs).find((run) => run.column === task.stage);
  const steps = last?.status === 'exited' ? [...ways, ...starts] : [...starts, ...ways];
  const buttons = steps.map((step, index) => (
    <Button key={step.id} size="sm" variant={index === 0 ? 'primary' : 'secondary'} disabled={busy || step.off} onClick={step.run} data-testid={step.mark}>
      {step.label}
    </Button>
  ));
  if (needs.kind === 'approve' || (needs.kind === 'held' && canSendBack(allowed, definition, task.stage))) {
    buttons.push(
      <Button key="changes" size="sm" variant="ghost" onClick={onChanges} data-testid="work-see-changes">
        {t('seeChanges')}
      </Button>,
    );
  }
  const words = {
    approve: { title: t('approve.title'), reason: t('approve.detail') },
    gate: { title: t('gate.title'), reason: t('gate.detail', { column: label }) },
    by_hand: { title: t('byHand.title'), reason: t('byHand.detail', { column: label }) },
    held: { title: t('held.title'), reason: held ?? needs.text },
  }[needs.kind];
  return <RequestCard data-testid="work-next-step" title={words.title} reason={words.reason} actions={buttons.length > 0 ? buttons : undefined} />;
}
