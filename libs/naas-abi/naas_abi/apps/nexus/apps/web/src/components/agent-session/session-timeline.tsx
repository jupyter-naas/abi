'use client';

/** A session's turns, in order, from the view model (`lib/agent-sessions/reducer.ts`). */
import { memo, useState, type ReactNode } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import Link from 'next/link';
import {
  ArrowRightLeft,
  Brain,
  ChevronRight,
  Circle,
  CircleCheck,
  CircleDot,
  FileText,
  Globe,
  Pencil,
  Search,
  SquareTerminal,
  ToggleLeft,
  Trash2,
  Wrench,
} from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate, type Message } from '@/i18n/message';
import { Badge } from '@/components/ui/badge';
import { Notice } from '@/components/ui/notice';
import { FileChip } from './file-chip';
import {
  giveBackReasonLabel,
  stopReasonLabel,
  type PlanEntry,
  type SessionView,
  type TimelineItem,
  type TokenUsage,
  type ToolStep,
  type TurnView,
} from '@/lib/agent-sessions/reducer';
import { DiffView } from './diff-view';
import { CutNote } from './cut-note';
import {
  AccessRequestCard,
  PermissionCard,
  QuestionCard,
  type SendAccessAnswer,
  type SendAnswer,
} from './request-cards';
import type { SessionAccessRights } from '@/lib/agent-sessions/sandbox-policy';
import { effortLabel, modelLabel } from '@/lib/agent-sessions/settings';

const markdownComponents: Components = {
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  ),
};

const Markdown = memo(function Markdown({ text }: { text: string }) {
  return (
    <div className="agent-session-markdown">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
        {text}
      </ReactMarkdown>
    </div>
  );
});

const TOOL_ICONS: Record<string, typeof Wrench> = {
  read: FileText,
  edit: Pencil,
  delete: Trash2,
  move: ArrowRightLeft,
  search: Search,
  execute: SquareTerminal,
  think: Brain,
  fetch: Globe,
  switch_mode: ToggleLeft,
};

const TOOL_STATUS: Record<string, { label: Message; tone: 'neutral' | 'info' | 'success' | 'destructive' }> = {
  pending: { label: msg('agentSessions.timeline.toolStatus.pending'), tone: 'neutral' },
  in_progress: { label: msg('agentSessions.timeline.toolStatus.running'), tone: 'info' },
  completed: { label: msg('common.done'), tone: 'success' },
  failed: { label: msg('agentSessions.timeline.toolStatus.failed'), tone: 'destructive' },
};

function json(value: unknown): string {
  if (typeof value === 'string') return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function ToolStepView({ step }: { step: ToolStep }) {
  const t = useTranslations('agentSessions.timeline');
  const [open, setOpen] = useState(false);
  const Icon = TOOL_ICONS[step.kind ?? ''] ?? Wrench;
  const status = TOOL_STATUS[step.status] ?? { label: step.status, tone: 'neutral' as const };
  const texts = step.content.filter((item) => item.type === 'text' && item.text);
  const terminals = step.content.filter((item) => item.type === 'terminal');
  const hasDetails = step.input != null || step.output != null || texts.length > 0 || terminals.length > 0;
  return (
    <div className="agent-session-tool" data-tool-call-id={step.toolCallId} data-status={step.status}>
      <button
        type="button"
        className="agent-session-tool-head"
        aria-expanded={hasDetails ? open : undefined}
        disabled={!hasDetails}
        onClick={() => setOpen((v) => !v)}
      >
        <Icon size={13} aria-hidden="true" className="agent-session-tool-icon" />
        <span className="agent-session-tool-title">{step.title || step.kind || t('tool')}</span>
        <Badge variant={status.tone} className="agent-session-tool-status">
          {translate(status.label)}
        </Badge>
        {hasDetails && <ChevronRight size={12} aria-hidden="true" className={open ? 'is-open' : undefined} />}
      </button>
      {step.locations.length > 0 && (
        <ul className="agent-session-tool-locations">
          {step.locations.map((loc, i) => (
            <li key={i}>
              {loc.path}
              {loc.line != null ? `:${loc.line}` : ''}
            </li>
          ))}
        </ul>
      )}
      {step.truncated && <CutNote />}
      {open && (
        <div className="agent-session-tool-details">
          {step.input != null && (
            <>
              <p className="agent-session-tool-label">{t('input')}</p>
              <pre className="agent-session-pre">{json(step.input)}</pre>
            </>
          )}
          {texts.length > 0 && (
            <>
              <p className="agent-session-tool-label">{t('output')}</p>
              <pre className="agent-session-pre">{texts.map((t) => t.text).join('\n')}</pre>
            </>
          )}
          {step.output != null && (
            <>
              <p className="agent-session-tool-label">{t('result')}</p>
              <pre className="agent-session-pre">{json(step.output)}</pre>
            </>
          )}
          {terminals.map((terminal) => (
            <p key={terminal.terminal_id} className="agent-session-tool-label">
              {t('terminal', { terminal_id: terminal.terminal_id ?? '' })}
            </p>
          ))}
        </div>
      )}
      {step.diffs.map((change) => (
        <DiffView key={change.seq} change={change} />
      ))}
    </div>
  );
}

function PlanView({ entries, truncated }: { entries: PlanEntry[]; truncated: boolean }) {
  const t = useTranslations('agentSessions.timeline');
  return (
    <div className="agent-session-plan" data-plan="">
      <p className="agent-session-plan-title">{t('plan')}</p>
      <ul>
        {entries.map((entry, i) => {
          const Icon = entry.status === 'completed' ? CircleCheck : entry.status === 'in_progress' ? CircleDot : Circle;
          return (
            <li key={i} className={`agent-session-plan-entry is-${entry.status}`}>
              <Icon size={13} aria-hidden="true" />
              <span>{entry.content}</span>
              <span className="sr-only">
                {t('planStatus', { status: entry.status })}
              </span>
            </li>
          );
        })}
      </ul>
      {truncated && <CutNote />}
    </div>
  );
}

function ThoughtView({ text, truncated }: { text: string; truncated: boolean }) {
  const t = useTranslations('agentSessions.timeline');
  const [open, setOpen] = useState(false);
  return (
    <div className="agent-session-thought">
      <button type="button" className="agent-session-thought-head" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <ChevronRight size={12} aria-hidden="true" className={open ? 'is-open' : undefined} />
        {t('thinking')}
      </button>
      {open && <div className="agent-session-thought-text">{text}</div>}
      {truncated && <CutNote />}
    </div>
  );
}

function ErrorView({ item }: { item: Extract<TimelineItem, { type: 'error' }> }) {
  const t = useTranslations('agentSessions.timeline');
  return (
    <Notice tone="error" className="agent-session-error">
      <p>
        <code>{item.code}</code> {item.message}
      </p>
      {item.code === 'no_credential' && (
        <p>
          <Link href="/account/logins" className="agent-session-link">
            {t('yourLogins')}
          </Link>
        </p>
      )}
      {item.stderr && <pre className="agent-session-pre">{item.stderr}</pre>}
      {item.truncated && <CutNote />}
    </Notice>
  );
}

/** The mark of an item that the owner did in the agent's TUI (`source: "terminal"`). */
function FromTerminal() {
  const t = useTranslations('agentSessions.timeline');
  return (
    <span className="agent-session-from-terminal" data-testid="agent-session-from-terminal">
      <SquareTerminal size={11} aria-hidden="true" />
      {t('fromTerminal')}
    </span>
  );
}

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

function tokensLabel(tokens: TokenUsage | null): string | null {
  if (!tokens) return null;
  const total = tokens.total ?? (tokens.input ?? 0) + (tokens.output ?? 0);
  return total > 0 ? translate(msg('agentSessions.timeline.tokens', { count: total })) : null;
}

interface ItemProps {
  item: TimelineItem;
  view: SessionView;
  readOnly: boolean;
  currentUserId: string | null;
  onAnswer: SendAnswer;
  /** What the caller may answer of the access requests (null: not read yet). */
  accessRights?: SessionAccessRights | null;
  onAccessAnswer?: SendAccessAnswer;
}

const NO_ACCESS_ANSWER: SendAccessAnswer = async () => 'failed';

function Item({ item, view, readOnly, currentUserId, onAnswer, accessRights = null, onAccessAnswer }: ItemProps): ReactNode {
  const tCommon = useTranslations('common');
  const t = useTranslations('agentSessions.timeline');
  switch (item.type) {
    case 'user':
      return (
        <div className="agent-session-user" data-seq={item.seq} data-source={item.fromTerminal ? 'terminal' : undefined}>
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
      return item.role === 'thought' ? (
        item.fromTerminal ? (
          <div data-source="terminal">
            <FromTerminal />
            <ThoughtView text={item.text} truncated={item.truncated} />
          </div>
        ) : (
          <ThoughtView text={item.text} truncated={item.truncated} />
        )
      ) : (
        <div className="agent-session-agent" data-seq={item.seq} data-source={item.fromTerminal ? 'terminal' : undefined}>
          {item.fromTerminal && <FromTerminal />}
          <Markdown text={item.text} />
          {item.truncated && <CutNote />}
        </div>
      );
    case 'tool': {
      const step = view.tools[item.toolCallId];
      if (!step) return null;
      return item.fromTerminal ? (
        <div data-source="terminal">
          <FromTerminal />
          <ToolStepView step={step} />
        </div>
      ) : (
        <ToolStepView step={step} />
      );
    }
    case 'request': {
      const request = view.requests[item.requestId];
      if (!request) return null;
      if (request.kind === 'access') {
        return (
          <AccessRequestCard
            request={request}
            readOnly={readOnly || !onAccessAnswer}
            currentUserId={currentUserId}
            rights={accessRights}
            onAnswer={onAccessAnswer ?? NO_ACCESS_ANSWER}
          />
        );
      }
      return request.kind === 'permission' ? (
        <PermissionCard request={request} readOnly={readOnly} currentUserId={currentUserId} onAnswer={onAnswer} />
      ) : (
        <QuestionCard request={request} readOnly={readOnly} currentUserId={currentUserId} onAnswer={onAnswer} />
      );
    }
    case 'plan':
      return item.fromTerminal ? (
        <div data-source="terminal">
          <FromTerminal />
          <PlanView entries={item.entries} truncated={item.truncated} />
        </div>
      ) : (
        <PlanView entries={item.entries} truncated={item.truncated} />
      );
    case 'takeover':
      return (
        <p className="agent-session-status-line agent-session-terminal-row" data-kind="takeover">
          <SquareTerminal size={12} aria-hidden="true" />
          {t('takenOver', { cancelled: String(item.turnCancelled) })}
        </p>
      );
    case 'give_back':
      return (
        <p className="agent-session-status-line agent-session-terminal-row" data-kind="give_back" data-reason={item.reason}>
          <SquareTerminal size={12} aria-hidden="true" />
          {giveBackLine(item)}
        </p>
      );
    case 'settings':
      return (
        <div className="agent-session-chip-row">
          {item.model && <Badge variant="outline">{t('model', { model: modelLabel(item.model) })}</Badge>}
          {item.effort && <Badge variant="outline">{t('effort', { effort: effortLabel(item.effort) })}</Badge>}
        </div>
      );
    case 'mode':
      return (
        <div className="agent-session-chip-row">
          <Badge variant="outline">{t('mode', { mode: item.mode })}</Badge>
        </div>
      );
    case 'status':
      return (
        <p className="agent-session-status-line" data-state={item.state}>
          {translate(STATUS_LINES[item.state] ?? item.state)}
          {item.detail ? ` (${item.detail})` : ''}
        </p>
      );
    case 'error':
      return <ErrorView item={item} />;
    default:
      return (
        <div className="agent-session-unknown" data-kind={item.kind}>
          <Badge variant="outline" mono>
            {item.kind}
          </Badge>
        </div>
      );
  }
}

function TurnBlock({ turn, ...rest }: { turn: TurnView } & Omit<ItemProps, 'item'>) {
  const tokens = tokensLabel(turn.tokens);
  return (
    <section className={turn.id ? 'agent-session-turn' : 'agent-session-between'} data-turn-id={turn.id ?? undefined}>
      {/* The key is the item's seq (one item for each event), not its place: a new plan
          moves the plan to the end, and the items after the old one keep their state. */}
      {turn.items.map((item) => (
        <Item key={`${item.type}-${item.seq}`} item={item} {...rest} />
      ))}
      {turn.end && (
        <p className={`agent-session-turn-end is-${turn.end.stopReason}`} data-stop-reason={turn.end.stopReason}>
          {stopReasonLabel(turn.end.stopReason)}
          {tokens ? ` · ${tokens}` : ''}
        </p>
      )}
    </section>
  );
}

export function SessionTimeline({
  view,
  readOnly,
  currentUserId,
  onAnswer,
  accessRights = null,
  onAccessAnswer,
}: {
  view: SessionView;
  readOnly: boolean;
  currentUserId: string | null;
  onAnswer: SendAnswer;
  accessRights?: SessionAccessRights | null;
  onAccessAnswer?: SendAccessAnswer;
}) {
  return (
    <>
      {view.turns.map((turn, i) => (
        <TurnBlock
          key={turn.id ?? `between-${i}`}
          turn={turn}
          view={view}
          readOnly={readOnly}
          currentUserId={currentUserId}
          onAnswer={onAnswer}
          accessRights={accessRights}
          onAccessAnswer={onAccessAnswer}
        />
      ))}
    </>
  );
}
