'use client';

/** A session's turns, in order, from the view model (`lib/agent-sessions/reducer.ts`). */
import { memo, useState, type ReactNode } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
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
import { Badge } from '@/components/ui/badge';
import { Notice } from '@/components/ui/notice';
import { FileChip } from './file-chip';
import {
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

const TOOL_STATUS: Record<string, { label: string; tone: 'neutral' | 'info' | 'success' | 'destructive' }> = {
  pending: { label: 'Pending', tone: 'neutral' },
  in_progress: { label: 'Running', tone: 'info' },
  completed: { label: 'Done', tone: 'success' },
  failed: { label: 'Failed', tone: 'destructive' },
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
        <span className="agent-session-tool-title">{step.title || step.kind || 'Tool'}</span>
        <Badge variant={status.tone} className="agent-session-tool-status">
          {status.label}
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
              <p className="agent-session-tool-label">Input</p>
              <pre className="agent-session-pre">{json(step.input)}</pre>
            </>
          )}
          {texts.length > 0 && (
            <>
              <p className="agent-session-tool-label">Output</p>
              <pre className="agent-session-pre">{texts.map((t) => t.text).join('\n')}</pre>
            </>
          )}
          {step.output != null && (
            <>
              <p className="agent-session-tool-label">Result</p>
              <pre className="agent-session-pre">{json(step.output)}</pre>
            </>
          )}
          {terminals.map((t) => (
            <p key={t.terminal_id} className="agent-session-tool-label">
              Terminal {t.terminal_id}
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
  return (
    <div className="agent-session-plan" data-plan="">
      <p className="agent-session-plan-title">Plan</p>
      <ul>
        {entries.map((entry, i) => {
          const Icon = entry.status === 'completed' ? CircleCheck : entry.status === 'in_progress' ? CircleDot : Circle;
          return (
            <li key={i} className={`agent-session-plan-entry is-${entry.status}`}>
              <Icon size={13} aria-hidden="true" />
              <span>{entry.content}</span>
              <span className="sr-only">
                {entry.status === 'completed' ? 'done' : entry.status === 'in_progress' ? 'in progress' : 'pending'}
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
  const [open, setOpen] = useState(false);
  return (
    <div className="agent-session-thought">
      <button type="button" className="agent-session-thought-head" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <ChevronRight size={12} aria-hidden="true" className={open ? 'is-open' : undefined} />
        Thinking…
      </button>
      {open && <div className="agent-session-thought-text">{text}</div>}
      {truncated && <CutNote />}
    </div>
  );
}

function ErrorView({ item }: { item: Extract<TimelineItem, { type: 'error' }> }) {
  return (
    <Notice tone="error" className="agent-session-error">
      <p>
        <code>{item.code}</code> {item.message}
      </p>
      {item.stderr && <pre className="agent-session-pre">{item.stderr}</pre>}
      {item.truncated && <CutNote />}
    </Notice>
  );
}

const STATUS_LINES: Record<string, string> = {
  stopped: 'The agent stopped',
  closed: 'The session is closed',
  failed: 'The session failed',
};

function tokensLabel(tokens: TokenUsage | null): string | null {
  if (!tokens) return null;
  const total = tokens.total ?? (tokens.input ?? 0) + (tokens.output ?? 0);
  return total > 0 ? `${total.toLocaleString('en-US')} tokens` : null;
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
  switch (item.type) {
    case 'user':
      return (
        <div className="agent-session-user" data-seq={item.seq}>
          {item.text && <p>{item.text}</p>}
          {item.files.length > 0 && (
            <div className="agent-session-files" aria-label="Files">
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
        <ThoughtView text={item.text} truncated={item.truncated} />
      ) : (
        <div className="agent-session-agent" data-seq={item.seq}>
          <Markdown text={item.text} />
          {item.truncated && <CutNote />}
        </div>
      );
    case 'tool': {
      const step = view.tools[item.toolCallId];
      return step ? <ToolStepView step={step} /> : null;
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
      return <PlanView entries={item.entries} truncated={item.truncated} />;
    case 'mode':
      return (
        <div className="agent-session-chip-row">
          <Badge variant="outline">Mode: {item.mode}</Badge>
        </div>
      );
    case 'status':
      return (
        <p className="agent-session-status-line" data-state={item.state}>
          {STATUS_LINES[item.state] ?? item.state}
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
