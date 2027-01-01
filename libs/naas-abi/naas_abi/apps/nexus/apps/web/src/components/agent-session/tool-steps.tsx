'use client';

/**
 * What the agent did between two texts, in one sentence ("Read 3 files, ran 1 command. 1 failed."), with
 * each step one click away: its input, its output and the lines that it changed.
 */
import { memo, useMemo, useState } from 'react';
import { ArrowRightLeft, Brain, ChevronRight, FileText, Globe, Pencil, Search, SquareTerminal, ToggleLeft, Trash2, Wrench } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { StateSign } from '@/components/ui/state-sign';
import type { PlanEntry, SessionView, TimelineItem, ToolStep } from '@/lib/agent-sessions/reducer';
import { changeCount, summaryOf, testCount, type TestCount } from '@/lib/agent-sessions/steps';
import { CutNote } from './cut-note';
import { DiffView } from './diff-view';
import { Fold } from './fold';
import { FromTerminal } from './from-terminal';
import { answeredBy, permissionAnswer } from './request-cards';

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

function json(value: unknown): string {
  if (typeof value === 'string') return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

/** "1 failed, 5 passed.", in red when one failed. */
function Tests({ count }: { count: TestCount }) {
  const t = useTranslations('agentSessions.steps');
  return (
    <span className={count.failed > 0 ? 'agent-session-bad' : 'agent-session-good'}>
      {count.failed > 0 ? t('testsFailed', { failed: count.failed, passed: count.passed }) : t('testsPassed', { passed: count.passed })}
    </span>
  );
}

function StepResult({ step, answer }: { step: ToolStep; answer: string | null }) {
  const t = useTranslations('agentSessions.timeline');
  const tests = testCount(step);
  const lines = step.diffs.map(changeCount);
  const added = lines.reduce((sum, each) => sum + each.added, 0);
  const removed = lines.reduce((sum, each) => sum + each.removed, 0);
  return (
    <span className="agent-session-tool-result">
      {answer && <span>{answer}</span>}
      {step.status === 'failed' && !tests && <span className="agent-session-bad">{t('toolStatus.failed')}</span>}
      {tests && <Tests count={tests} />}
      {lines.length > 0 && (
        <span dir="ltr">
          <span className="agent-session-good">+{added}</span> <span className="agent-session-bad">−{removed}</span>
        </span>
      )}
      {(step.status === 'pending' || step.status === 'in_progress') && (
        <StateSign state={step.status === 'pending' ? 'wait' : 'run'} size={13} label={t(step.status === 'pending' ? 'toolStatus.pending' : 'toolStatus.running')} />
      )}
    </span>
  );
}

function ToolRow({ step, answer }: { step: ToolStep; answer: string | null }) {
  const t = useTranslations('agentSessions.timeline');
  const [open, setOpen] = useState(false);
  const Icon = TOOL_ICONS[step.kind ?? ''] ?? Wrench;
  const texts = step.content.filter((item) => item.type === 'text' && item.text);
  const terminals = step.content.filter((item) => item.type === 'terminal');
  const hasDetails = step.input != null || step.output != null || texts.length > 0 || terminals.length > 0 || step.diffs.length > 0 || step.locations.length > 0;
  return (
    <li className="agent-session-tool" data-tool-call-id={step.toolCallId} data-status={step.status}>
      <button type="button" className="agent-session-tool-head touch-target" aria-expanded={hasDetails ? open : undefined} disabled={!hasDetails} onClick={() => setOpen((was) => !was)}>
        <Icon size={14} aria-hidden="true" className="agent-session-tool-icon" />
        <span className="agent-session-tool-title" dir="ltr">
          {step.title || step.kind || t('tool')}
        </span>
        <StepResult step={step} answer={answer} />
        {hasDetails && <ChevronRight size={12} aria-hidden="true" className="agent-session-chevron" data-open={open ? '' : undefined} />}
      </button>
      {step.truncated && <CutNote />}
      {open && (
        <div className="agent-session-tool-details">
          {step.locations.length > 0 && (
            <ul className="agent-session-tool-locations" dir="ltr">
              {step.locations.map((place, index) => (
                <li key={index}>
                  {place.path}
                  {place.line != null ? `:${place.line}` : ''}
                </li>
              ))}
            </ul>
          )}
          {step.input != null && (
            <>
              <p className="agent-session-tool-label">{t('input')}</p>
              <pre className="agent-session-pre">{json(step.input)}</pre>
            </>
          )}
          {texts.length > 0 && (
            <>
              <p className="agent-session-tool-label">{t('output')}</p>
              <pre className="agent-session-pre">{texts.map((each) => each.text).join('\n')}</pre>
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
          {step.diffs.map((change) => (
            <DiffView key={change.seq} change={change} />
          ))}
        </div>
      )}
    </li>
  );
}

/** The entries of a plan, each with its sign. */
/** `atWork`: the agent works now; without it, the step that it began waits. */
export function PlanList({ entries, atWork }: { entries: readonly PlanEntry[]; atWork: boolean }) {
  const t = useTranslations('agentSessions.timeline');
  return (
    <ul className="agent-session-plan">
      {entries.map((entry, index) => (
        <li key={index}>
          <StateSign
            state={entry.status === 'completed' ? 'done' : entry.status === 'in_progress' && atWork ? 'run' : 'wait'}
            label={t('planStatus', { status: entry.status })}
            className="mt-1"
          />
          <span className="own-direction" dir="auto">
            {entry.content}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function PlanFold({ entries, truncated, atWork }: { entries: readonly PlanEntry[]; truncated: boolean; atWork: boolean }) {
  const t = useTranslations('agentSessions.timeline');
  const tFacts = useTranslations('agentSessions.facts');
  const done = entries.filter((entry) => entry.status === 'completed').length;
  return (
    <Fold data-plan="" summary={`${t('plan')}: ${tFacts('planDone', { done, total: entries.length })}`}>
      <PlanList entries={entries} atWork={atWork} />
      {truncated && <CutNote />}
    </Fold>
  );
}

export function ThoughtFold({ text, truncated }: { text: string; truncated: boolean }) {
  const t = useTranslations('agentSessions.timeline');
  return (
    <Fold data-thought="" summary={t('thought')}>
      <div className="agent-session-thought" dir="auto">
        {text}
      </div>
      {truncated && <CutNote />}
    </Fold>
  );
}

interface StepsProps {
  items: readonly TimelineItem[];
  view: Pick<SessionView, 'tools' | 'requests'>;
  /** Its turn runs: a step that has no end yet is at work now. */
  live: boolean;
  fromTerminal: boolean;
  currentUserId: string | null;
}

/** The same steps, none of them changed: an event of a long turn draws only what it changed. */
function sameSteps(before: StepsProps, now: StepsProps): boolean {
  return (
    before.live === now.live &&
    before.currentUserId === now.currentUserId &&
    before.items.length === now.items.length &&
    now.items.every((item, index) => {
      if (before.items[index] !== item) return false;
      if (item.type === 'tool') return before.view.tools[item.toolCallId] === now.view.tools[item.toolCallId];
      return item.type !== 'request' || before.view.requests[item.requestId] === now.view.requests[item.requestId];
    })
  );
}

export const StepsFold = memo(function StepsFold({ items, view, live, fromTerminal, currentUserId }: StepsProps) {
  const t = useTranslations('agentSessions.steps');
  const { sentence, failed, tests, answered, now } = useMemo(() => summaryOf(items, view, live), [items, view, live]);
  const by = new Map(answered.map((request) => [request.toolCallId, request]));
  const steps = new Set(items.flatMap((item) => (item.type === 'tool' ? [item.toolCallId] : [])));
  const [only] = answered;
  const kind = only?.options.find((option) => option.id === only.answer?.optionId)?.kind ?? '';
  const decision = !only?.answer || only.answer.outcome === 'cancelled' ? null : kind.startsWith('allow') ? 'allowed' : kind.startsWith('reject') ? 'rejected' : null;
  return (
    <Fold
      data-steps=""
      data-source={fromTerminal ? 'terminal' : undefined}
      summary={
        <>
          {fromTerminal && <FromTerminal />}
          {sentence}
          {tests && (
            <>
              {' '}
              <Tests count={tests} />
            </>
          )}
          {failed > 0 && <span className="agent-session-bad"> {t('failed', { count: failed })}</span>}
          {answered.length === 1 && (
            <span data-answer="">
              {' '}
              {decision ? t(decision, { who: answeredBy(only.answer?.by ?? null, currentUserId) ?? 'other' }) : permissionAnswer(only, currentUserId)}
            </span>
          )}
          {answered.length > 1 && <span data-answer=""> {t('answered', { count: answered.length })}</span>}
          {now && (
            <span className="agent-session-now">
              <StateSign state="run" size={13} hidden />
              <bdi dir="ltr">{now.title || now.kind}</bdi>
            </span>
          )}
        </>
      }
    >
      <ul className="agent-session-steps">
        {items.map((item) => {
          if (item.type === 'tool') {
            const step = view.tools[item.toolCallId];
            const request = by.get(item.toolCallId);
            return step ? <ToolRow key={item.seq} step={step} answer={request ? permissionAnswer(request, currentUserId) : null} /> : null;
          }
          if (item.type === 'request') {
            const request = view.requests[item.requestId];
            // With its step in the list, the step says the answer.
            if (request?.kind !== 'permission' || (request.toolCallId && steps.has(request.toolCallId))) return null;
            return (
              <li key={item.seq} className="agent-session-tool" data-request-id={request.requestId}>
                <span className="agent-session-tool-head">
                  <span className="agent-session-tool-title" dir="ltr">
                    {request.title}
                  </span>
                  <span className="agent-session-tool-result">{permissionAnswer(request, currentUserId)}</span>
                </span>
              </li>
            );
          }
          if (item.type === 'plan') return <li key={item.seq}><PlanFold entries={item.entries} truncated={item.truncated} atWork={live} /></li>;
          return item.type === 'text' ? <li key={item.seq}><ThoughtFold text={item.text} truncated={item.truncated} /></li> : null;
        })}
      </ul>
    </Fold>
  );
}, sameSteps);
