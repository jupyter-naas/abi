'use client';

/**
 * The text of a session, from the view model (`lib/agent-sessions/reducer.ts`): what the person and the
 * agent said, the agent's steps between two texts folded into one sentence (`tool-steps.tsx`), what
 * failed as a card, and at its end each request that waits for an answer.
 *
 * A turn draws again only when something of it changed: a long session gets each event at the cost of
 * one turn.
 */
import { memo, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { linkedImages, MarkdownImage } from '@/components/markdown/markdown-image';
import Link from 'next/link';
import { SquareTerminal } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate, type Message } from '@/i18n/message';
import { Button, buttonVariants } from '@/components/ui/button';
import { RequestCard } from '@/components/ui/request-card';
import { Spinner } from '@/components/ui/spinner';
import { failuresOf, failureText, failureTitle, wayOn, type Failure, type UserItem } from '@/lib/agent-sessions/failure';
import { giveBackReasonLabel, openRequests, stopReasonLabel, type AgentRequest, type SessionView, type TimelineItem, type TurnView } from '@/lib/agent-sessions/reducer';
import type { SessionAccessRights } from '@/lib/agent-sessions/sandbox-policy';
import { effortLabel, modelLabel } from '@/lib/agent-sessions/settings';
import { askingSteps, blocksOf } from '@/lib/agent-sessions/steps';
import type { ContentBlock } from '@/lib/agent-sessions/types';
import { CutNote } from './cut-note';
import { FileChip } from './file-chip';
import { Fold } from '@/components/ui/fold';
import { FromTerminal } from './from-terminal';
import { AgentRequestCard, AnsweredRequest, useRequestWords, type SendAccessAnswer, type SendAnswer } from './request-cards';
import { PlanFold, StepsFold, ThoughtFold } from './tool-steps';

const markdownComponents: Components = {
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  ),
  img: MarkdownImage,
};

const Markdown = memo(function Markdown({ text }: { text: string }) {
  return (
    <div className="agent-session-markdown">
      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[linkedImages]} components={markdownComponents}>
        {text}
      </ReactMarkdown>
    </div>
  );
});

function giveBackLine(item: Extract<TimelineItem, { type: 'give_back' }>): string {
  const why = translate(
    item.reason === 'button'
      ? msg('agentSessions.timeline.givenBack')
      : msg('agentSessions.timeline.givenBackReason', { reason: giveBackReasonLabel(item.reason) }),
  );
  if (item.import === 'done') {
    return translate(msg('agentSessions.timeline.imported', { why, count: item.count }));
  }
  if (item.import === 'skipped') return translate(msg('agentSessions.timeline.importSkipped', { why }));
  return why;
}

const STATUS_LINES: Record<string, Message> = {
  stopped: msg('agentSessions.timeline.status.stopped'),
  closed: msg('agentSessions.timeline.status.closed'),
  failed: msg('agentSessions.timeline.status.failed'),
};

/** What the person can do about the failure at the end of the session. */
export interface FailureActions {
  /** Sends a message; null while none can be sent, or when the session continues by itself. */
  onSend: ((content: string | ContentBlock[]) => void) | null;
  sending: boolean;
  /** Where a new session starts. */
  newSessionHref?: string;
  /** The task of the session. */
  task?: { id: number; href: string } | null;
}

// To the agent, in the language of its work.
const CONTINUE = 'Continue.';

/** A message as it was sent: its text, and the links of its files. */
function contentOf({ text, files }: UserItem): string | ContentBlock[] {
  const links = files.map(({ uri, name, mimeType, size }): ContentBlock => ({ type: 'resource_link', uri, name, ...(mimeType !== null && { mimeType }), ...(size !== null && { size }) }));
  if (links.length === 0) return text;
  return text ? [{ type: 'text', text }, ...links] : links;
}

function FailureCard({ failure, actions }: { failure: Failure; actions: FailureActions | null }) {
  const t = useTranslations('agentSessions.failure');
  const tLine = useTranslations('agentSessions.timeline');
  const { error, lost } = failure;
  const { reason, output } = failureText(error);
  const way = wayOn(failure);
  const over = way === 'new';
  const onSend = actions?.onSend ?? null;
  const goOn = way === 'continue' && onSend ? () => onSend(CONTINUE) : null;
  const again = way === 'again' && onSend && lost ? () => onSend(contentOf(lost)) : null;
  const noLogin = error?.code === 'no_credential';
  const says = [
    reason,
    // While the session waits for a login with room, the service sends the message itself.
    lost && actions && (onSend || over) && t('notReached'),
    over && !failure.start && actions && t('over'),
    goOn && t('goOn'),
  ].filter(Boolean);
  const buttons = (
    <>
      {over && actions?.newSessionHref && (
        <Link href={actions.newSessionHref} className={buttonVariants({ size: 'sm' })} data-testid="agent-session-new-after-failure">
          {t('newSession')}
        </Link>
      )}
      {over && actions?.task && (
        <Link href={actions.task.href} className={buttonVariants({ size: 'sm', variant: 'secondary' })} data-testid="agent-session-open-task">
          {t('openTask', { id: String(actions.task.id) })}
        </Link>
      )}
      {noLogin && (
        <Link href="/account/logins" className={buttonVariants({ size: 'sm', variant: over ? 'secondary' : 'primary' })}>
          {tLine('yourLogins')}
        </Link>
      )}
      {goOn && (
        <Button size="sm" onClick={goOn} disabled={actions?.sending} data-testid="agent-session-continue">
          {actions?.sending && <Spinner size={12} />}
          {t('continue')}
        </Button>
      )}
      {again && (
        <Button size="sm" variant={noLogin ? 'secondary' : 'primary'} onClick={again} disabled={actions?.sending} data-testid="agent-session-send-again">
          {actions?.sending && <Spinner size={12} />}
          {t('sendAgain')}
        </Button>
      )}
    </>
  );
  const any = goOn !== null || again !== null || noLogin || (over && Boolean(actions?.newSessionHref || actions?.task));
  return (
    <RequestCard
      tone="fail"
      data-testid="agent-session-failure"
      data-code={error?.code}
      title={failureTitle(failure)}
      reason={
        says.length > 0
          ? says.map((line, index) => (
              <span key={index} className="block">
                {line}
              </span>
            ))
          : undefined
      }
      actions={any ? buttons : undefined}
    >
      {output && (
        <Fold summary={t('output')}>
          <pre className="agent-session-pre" dir="ltr">
            {output}
          </pre>
        </Fold>
      )}
      {error?.truncated && <CutNote />}
    </RequestCard>
  );
}

function Item({ item, view, currentUserId, brief, live }: { item: TimelineItem; view: SessionView; currentUserId: string | null; brief: boolean; live: boolean }): ReactNode {
  const tCommon = useTranslations('common');
  const t = useTranslations('agentSessions.timeline');
  switch (item.type) {
    case 'user':
      if (brief) {
        return (
          <Fold data-brief="" data-seq={item.seq} summary={t('brief')}>
            <div className="agent-session-brief" dir="auto">
              {item.text}
            </div>
            {item.truncated && <CutNote />}
          </Fold>
        );
      }
      return (
        <div className="agent-session-user" data-seq={item.seq} data-source={item.fromTerminal ? 'terminal' : undefined} dir="auto">
          {item.fromTerminal && <FromTerminal />}
          {item.text && <p>{item.text}</p>}
          {item.files.length > 0 && (
            <div className="agent-session-files" aria-label={tCommon('files')}>
              {item.files.map((file, index) => (
                // The same link may come twice from an SDK caller: the index keeps each key one.
                <FileChip key={`${index}:${file.uri}`} name={file.name} size={file.size} mimeType={file.mimeType} />
              ))}
            </div>
          )}
          {item.truncated && <CutNote />}
        </div>
      );
    case 'text':
      if (item.role === 'thought') {
        return (
          <div data-source={item.fromTerminal ? 'terminal' : undefined}>
            {item.fromTerminal && <FromTerminal />}
            <ThoughtFold text={item.text} truncated={item.truncated} />
          </div>
        );
      }
      return (
        <div className="agent-session-agent" data-seq={item.seq} data-source={item.fromTerminal ? 'terminal' : undefined}>
          {item.fromTerminal && <FromTerminal />}
          <Markdown text={item.text} />
          {item.truncated && <CutNote />}
        </div>
      );
    case 'plan':
      return (
        <div data-source={item.fromTerminal ? 'terminal' : undefined}>
          {item.fromTerminal && <FromTerminal />}
          <PlanFold entries={item.entries} truncated={item.truncated} atWork={live} />
        </div>
      );
    case 'request': {
      const request = view.requests[item.requestId];
      return request && request.kind !== 'permission' ? <AnsweredRequest request={request} currentUserId={currentUserId} /> : null;
    }
    case 'takeover':
      return (
        <p className="agent-session-status-line" data-kind="takeover">
          <SquareTerminal size={14} aria-hidden="true" />
          {t('takenOver', { cancelled: String(item.turnCancelled) })}
        </p>
      );
    case 'give_back':
      return (
        <p className="agent-session-status-line" data-kind="give_back" data-reason={item.reason}>
          <SquareTerminal size={14} aria-hidden="true" />
          {giveBackLine(item)}
        </p>
      );
    case 'settings':
      return (
        <p className="agent-session-status-line" data-kind="settings">
          {[item.model && t('model', { model: modelLabel(item.model) }), item.effort && t('effort', { effort: effortLabel(item.effort) })].filter(Boolean).join(' · ')}
        </p>
      );
    case 'mode':
      return (
        <p className="agent-session-status-line" data-kind="mode">
          {t('mode', { mode: item.mode })}
        </p>
      );
    case 'status':
      return (
        <p className="agent-session-status-line" data-state={item.state}>
          {translate(STATUS_LINES[item.state] ?? item.state)}
          {item.detail ? ` (${item.detail})` : ''}
        </p>
      );
    case 'error':
      return <FailureCard failure={{ turnId: null, error: item, start: false, lost: null }} actions={null} />;
    case 'unknown':
      return (
        <p className="agent-session-status-line" data-kind={item.kind}>
          <code>{item.kind}</code>
        </p>
      );
    default:
      return null;
  }
}

interface TurnProps {
  turn: TurnView;
  view: SessionView;
  currentUserId: string | null;
  /** The message that is the brief of a task's agent. */
  briefSeq: number | null;
  /** The last block of a session at work. */
  live: boolean;
  /** Items that a failure says. */
  told: ReadonlySet<number>;
  failed: boolean;
  error: Failure['error'];
  start: boolean;
  lost: Failure['lost'];
  /** For the failure that the person can go on from. */
  actions: FailureActions | null;
}

/** Whether nothing of the turn changed between two views. */
function sameTurn(before: TurnProps, now: TurnProps): boolean {
  if (
    before.turn !== now.turn ||
    before.live !== now.live ||
    before.failed !== now.failed ||
    before.error !== now.error ||
    before.start !== now.start ||
    before.lost !== now.lost ||
    before.actions !== now.actions ||
    before.briefSeq !== now.briefSeq ||
    before.currentUserId !== now.currentUserId
  ) {
    return false;
  }
  return now.turn.items.every((item) => {
    if (before.told.has(item.seq) !== now.told.has(item.seq)) return false;
    if (item.type === 'tool') return before.view.tools[item.toolCallId] === now.view.tools[item.toolCallId];
    return item.type !== 'request' || before.view.requests[item.requestId] === now.view.requests[item.requestId];
  });
}

const TurnBlock = memo(function TurnBlock({ turn, view, currentUserId, briefSeq, live, told, failed, error, start, lost, actions }: TurnProps) {
  const blocks = blocksOf(turn, view, askingSteps(view));
  const end = turn.end?.stopReason ?? null;
  // The line of the session says it already.
  const stopSaid = end === 'cancelled' && turn.items.some((item) => item.type === 'status' && item.state === 'stopped');
  return (
    <section className={turn.id ? 'agent-session-turn' : 'agent-session-between'} data-turn-id={turn.id ?? undefined}>
      {/* The key is the item's seq (one item for each event), not its place: a new plan
          moves the plan to the end, and the items after the old one keep their state. */}
      {blocks.map((block) =>
        block.type === 'steps' ? (
          <StepsFold key={`steps-${block.seq}`} items={block.items} view={view} live={live && !end} fromTerminal={block.fromTerminal} currentUserId={currentUserId} />
        ) : told.has(block.item.seq) ? null : (
          <Item key={`${block.item.type}-${block.item.seq}`} item={block.item} view={view} currentUserId={currentUserId} brief={block.item.seq === briefSeq} live={live && !end} />
        ),
      )}
      {end !== null && end !== 'end_turn' && end !== 'error' && !stopSaid && (
        <p className="agent-session-status-line" data-stop-reason={end}>
          {stopReasonLabel(end)}
        </p>
      )}
      {failed && <FailureCard failure={{ turnId: turn.id, error, start, lost }} actions={actions} />}
    </section>
  );
}, sameTurn);

/** The first message of a task's agent: its brief, not the words of a person. */
function briefOf(view: SessionView): number | null {
  for (const turn of view.turns) for (const item of turn.items) if (item.type === 'user' && !item.fromTerminal) return item.seq;
  return null;
}

/** Says each request to a screen reader one time, when it comes; the same words a second time are a new text. */
function Announcer({ requests, view }: { requests: readonly AgentRequest[]; view: SessionView }) {
  const words = useRequestWords();
  const said = useRef(new Set<string>());
  const [saying, setSaying] = useState<{ text: string; count: number } | null>(null);
  useEffect(() => {
    if (requests.length === 0) setSaying(null);
    const fresh = requests.filter((request) => !said.current.has(request.requestId));
    if (fresh.length === 0) return;
    for (const request of fresh) said.current.add(request.requestId);
    const text = fresh.map((request) => words(request, request.toolCallId ? (view.tools[request.toolCallId] ?? null) : null)).join('. ');
    setSaying({ text, count: said.current.size });
  }, [requests, view, words]);
  return (
    <p role="status" className="sr-only" data-testid="agent-session-announcer">
      {saying && <span key={saying.count}>{saying.text}</span>}
    </p>
  );
}

export function SessionTimeline({
  view,
  readOnly,
  currentUserId,
  onAnswer,
  accessRights = null,
  onAccessAnswer,
  brief = false,
  failureActions = null,
}: {
  view: SessionView;
  readOnly: boolean;
  currentUserId: string | null;
  onAnswer: SendAnswer;
  /** What the caller may answer of the access requests (null: not read yet). */
  accessRights?: SessionAccessRights | null;
  onAccessAnswer?: SendAccessAnswer;
  /** The session of a task's agent: its first message is its brief. */
  brief?: boolean;
  failureActions?: FailureActions | null;
}) {
  const failures = useMemo(() => failuresOf(view), [view]);
  const briefSeq = useMemo(() => (brief ? briefOf(view) : null), [brief, view]);
  const open = useMemo(() => openRequests(view), [view]);
  const last = view.turns.length - 1;
  return (
    <>
      {view.turns.map((turn, place) => {
        const failure = failures.at.get(place) ?? null;
        return (
          <TurnBlock
            key={turn.id ?? `between-${place}`}
            turn={turn}
            view={view}
            currentUserId={currentUserId}
            briefSeq={briefSeq}
            live={place === last && view.state === 'running'}
            told={failures.told}
            failed={failure !== null}
            error={failure?.error ?? null}
            start={failure?.start ?? false}
            lost={failure?.lost ?? null}
            actions={failure !== null && failure === failures.last ? failureActions : null}
          />
        );
      })}
      {open.map((request) => (
        <AgentRequestCard
          key={request.requestId}
          request={request}
          step={request.toolCallId ? (view.tools[request.toolCallId] ?? null) : null}
          readOnly={readOnly}
          onAnswer={onAnswer}
          rights={accessRights}
          onAccessAnswer={onAccessAnswer}
        />
      ))}
      <Announcer requests={open} view={view} />
    </>
  );
}
