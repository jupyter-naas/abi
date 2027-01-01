'use client';

/**
 * What an agent asks, in the kit's one card (`RequestCard`): a permission (one button for each option),
 * a question (a form, or a link), or network access (a host that the session's sandbox denied). The
 * session and the task show the same card (`AgentRequestCard`). A click sends the answer; the card then
 * waits for the answer's event, and an answered request is one line of the text (`AnsweredRequest`).
 */
import { useId, useState, type ReactNode } from 'react';
import { ExternalLink } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate, type Message } from '@/i18n/message';
import { Button, type ButtonProps } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { RequestCard } from '@/components/ui/request-card';
import { Spinner } from '@/components/ui/spinner';
import type { AnswerInput } from '@/lib/agent-sessions/types';
import { permissionText } from '@/lib/agent-sessions/permission-text';
import type { AccessRequestView, AgentRequest, PermissionOption, PermissionRequest, QuestionRequest, ToolStep } from '@/lib/agent-sessions/reducer';
import type { AccessScope, SessionAccessRights } from '@/lib/agent-sessions/sandbox-policy';
import {
  contentSummary,
  initialValues,
  questionContent,
  questionFields,
  type QuestionField,
  type QuestionValue,
  type QuestionValues,
} from '@/lib/agent-sessions/question-form';
import { safeLink } from '@/lib/work/landing';
import { cn } from '@/lib/utils';
import { CutNote } from './cut-note';
import { Fold } from '@/components/ui/fold';
import { AskedStep } from './step-details';

/** Sends an answer; resolves false when it was refused (the card can be used again). */
export type SendAnswer = (requestId: string, answer: AnswerInput) => Promise<boolean>;

type Answerer = 'service' | 'you' | 'other';

/** Who answered: the service, the viewer, another person; null when nobody is named. */
export function answeredBy(by: string | null, currentUserId: string | null): Answerer | null {
  if (!by) return null;
  if (by === 'service') return 'service';
  if (currentUserId && (by === currentUserId || by.endsWith(`:${currentUserId}`) || by.endsWith(`/${currentUserId}`))) return 'you';
  return 'other';
}

/** "Allow once (by you)". */
function withBy(text: string, by: string | null, currentUserId: string | null): string {
  const who = answeredBy(by, currentUserId);
  return who ? translate(msg('agentSessions.requests.withBy', { answer: text, who })) : text;
}

function optionVariant(kind: string): ButtonProps['variant'] {
  if (kind === 'allow_once') return 'primary';
  if (kind === 'allow_always') return 'secondary';
  if (kind.startsWith('reject')) return 'ghost';
  return 'secondary';
}

const rank = ({ kind }: PermissionOption) => (kind === 'allow_once' ? 0 : kind.startsWith('allow') ? 1 : 2);

/** The answers of a permission, a button each: to allow once first, to reject last. After a click they wait for the answer's event. */
export function PermissionChoices({ request, onAnswer }: { request: PermissionRequest; onAnswer: SendAnswer }) {
  const [sending, setSending] = useState<string | null>(null);
  const choose = async (optionId: string) => {
    setSending(optionId);
    const sent = await onAnswer(request.requestId, { option_id: optionId });
    // Sent: the card keeps "Sending" until the answer's event comes. Refused: usable again.
    if (!sent) setSending(null);
  };
  return (
    <>
      {request.options.toSorted((a, b) => rank(a) - rank(b)).map((option) => (
        <Button
          key={option.id}
          size="sm"
          variant={optionVariant(option.kind)}
          disabled={sending !== null}
          onClick={() => void choose(option.id)}
          data-option-id={option.id}
        >
          {sending === option.id && <Spinner size={12} />}
          {option.name}
        </Button>
      ))}
    </>
  );
}

/** A list of answers this short shows each as a row; a longer one stays a menu. */
export const ROWS_UP_TO = 5;

/** Short choices, a row each: radio buttons, so the arrow keys move between them; checkboxes where several count. */
function ChoiceRows({ field, value, error, disabled, onChange }: { field: QuestionField; value: string | string[]; error?: string; disabled: boolean; onChange: (value: string | string[]) => void }) {
  const t = useTranslations('agentSessions.requests');
  const name = useId();
  const many = Array.isArray(value);
  // An answer that is not required can be left out again.
  const options = field.required || many ? field.options : [...field.options, { value: '', label: t('noChoice'), about: null }];
  const choose = (option: string) => onChange(many ? (value.includes(option) ? value.filter((each) => each !== option) : [...value, option]) : option);
  return (
    <fieldset className="agent-session-choices" disabled={disabled} aria-describedby={error || field.description ? `${name}-about` : undefined}>
      <legend>{field.label}</legend>
      {options.map((option) => {
        const chosen = many ? value.includes(option.value) : value === option.value;
        return (
          <label key={option.value} data-chosen={chosen ? '' : undefined}>
            <input type={many ? 'checkbox' : 'radio'} name={name} value={option.value} checked={chosen} onChange={() => choose(option.value)} />
            <span className="own-direction" dir="auto">
              {option.label}
              {option.about && <small>{option.about}</small>}
            </span>
          </label>
        );
      })}
      {(error || field.description) && (
        <p id={`${name}-about`} role={error ? 'alert' : undefined} className={cn('text-xs', error ? 'text-destructive' : 'text-muted-foreground')}>
          {error ?? field.description}
        </p>
      )}
    </fieldset>
  );
}

function QuestionFieldInput({
  field,
  value,
  error,
  disabled,
  onChange,
}: {
  field: QuestionField;
  value: QuestionValue;
  error?: string;
  disabled: boolean;
  onChange: (value: QuestionValue) => void;
}) {
  const t = useTranslations('agentSessions.requests');
  const id = useId();
  if (field.type === 'boolean') {
    return (
      <Checkbox
        checked={value === true}
        disabled={disabled}
        onCheckedChange={(checked) => onChange(checked)}
        label={field.label}
      />
    );
  }
  // A menu takes one answer: where several count, a long list has its rows too.
  if (field.type === 'many' || (field.type === 'enum' && field.options.length <= ROWS_UP_TO)) {
    return <ChoiceRows field={field} value={Array.isArray(value) ? value : String(value)} error={error} disabled={disabled} onChange={onChange} />;
  }
  return (
    <Field label={field.label} htmlFor={id} hint={field.description ?? undefined} error={error}>
      {field.type === 'enum' ? (
        <Select id={id} value={String(value)} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
          <option value="">{t('choose')}</option>
          {field.options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </Select>
      ) : (
        <Input
          id={id}
          type={field.type === 'string' ? 'text' : 'number'}
          step={field.type === 'integer' ? 1 : 'any'}
          value={String(value)}
          disabled={disabled}
          required={field.required}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
    </Field>
  );
}

/** The form of a question: its fields, then answer, do not answer, or cancel. */
export function QuestionForm({ request, onAnswer, link }: { request: QuestionRequest; onAnswer: SendAnswer; link?: ReactNode }) {
  const t = useTranslations('agentSessions.requests');
  const tCommon = useTranslations('common');
  const [values, setValues] = useState<QuestionValues>(() => initialValues(request.schema));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [sending, setSending] = useState<string | null>(null);
  const fields = questionFields(request.schema);

  const send = async (action: 'accept' | 'decline' | 'cancel') => {
    let input: AnswerInput;
    if (action === 'accept') {
      const result = questionContent(request.schema, values);
      if ('errors' in result) {
        setErrors(result.errors);
        return;
      }
      setErrors({});
      input = { action: 'accept', content: result.content };
    } else {
      input = { action };
    }
    setSending(action);
    const sent = await onAnswer(request.requestId, input);
    if (!sent) setSending(null);
  };

  return (
    <form
      className="agent-session-card-form"
      onSubmit={(e) => {
        e.preventDefault();
        void send('accept');
      }}
    >
      {fields.map((field) => (
        <QuestionFieldInput
          key={field.name}
          field={field}
          value={values[field.name] ?? (field.type === 'many' ? [] : '')}
          error={errors[field.name]}
          disabled={sending !== null}
          onChange={(value) => setValues((current) => ({ ...current, [field.name]: value }))}
        />
      ))}
      <div className="agent-session-card-actions">
        <Button type="submit" size="sm" disabled={sending !== null}>
          {sending === 'accept' && <Spinner size={12} />}
          {t('accept')}
        </Button>
        <Button size="sm" variant="secondary" disabled={sending !== null} onClick={() => void send('decline')}>
          {sending === 'decline' && <Spinner size={12} />}
          {t('decline')}
        </Button>
        <Button size="sm" variant="ghost" disabled={sending !== null} onClick={() => void send('cancel')}>
          {sending === 'cancel' && <Spinner size={12} />}
          {tCommon('cancel')}
        </Button>
        {link}
      </div>
    </form>
  );
}

/** What became of an access answer: `sent`; `failed` (refused: the card can be used again);
 *  `not_open` (answered or closed meanwhile: its event shows the result when there is one). */
export type AccessAnswerResult = 'sent' | 'failed' | 'not_open';

/** Sends the answer of an access request. */
export type SendAccessAnswer = (
  requestId: string,
  decision: 'approve' | 'reject',
  scope?: AccessScope,
) => Promise<AccessAnswerResult>;

/** An access request's answer, in words: "Allowed in this sandbox (by you)", "Closed with no
 *  answer: The sandbox is gone". */
export function accessAnswerLabel(request: AccessRequestView, currentUserId: string | null): string {
  const answer = request.answer;
  if (!answer) return '';
  if (answer.outcome === 'closed') {
    return answer.reason ? translate(msg('agentSessions.requests.closedReason', { reason: answer.reason })) : translate(msg('agentSessions.requests.closed'));
  }
  const text =
    answer.outcome === 'approved'
      ? answer.scope === 'workspace'
        ? translate(msg('agentSessions.requests.allowedWorkspace'))
        : answer.scope === 'project'
          ? translate(msg('agentSessions.requests.allowedProject'))
          : translate(msg('agentSessions.requests.allowedSandbox'))
      : translate(msg('agentSessions.requests.rejected'));
  return withBy(text, answer.by, currentUserId);
}

/** What the card says while its answer event has not come: after a send, or a send that found
 *  the request answered or closed. */
const SETTLED_NOTE: Record<Exclude<AccessAnswerResult, 'failed'>, Message> = {
  sent: msg('agentSessions.requests.sent'),
  not_open: msg('agentSessions.requests.notOpen'),
};

/** Who a card speaks of: the agent of the session, or an agent of a task by its name. */
function useAsker(agent: string | undefined): string {
  const t = useTranslations('agentSessions.requests');
  return agent ?? t('theAgent');
}

export function AccessRequestCard({
  request,
  readOnly,
  agent,
  rights,
  onAnswer,
  link,
}: {
  request: AccessRequestView;
  readOnly: boolean;
  /** The agent's name, where there may be more than one. */
  agent?: string;
  /** What the caller may answer; null while it is not read (no button then). */
  rights: SessionAccessRights | null;
  onAnswer: SendAccessAnswer;
  /** The way to the session, on another page. */
  link?: ReactNode;
}) {
  const t = useTranslations('agentSessions.requests');
  const tWork = useTranslations('work.request');
  const tCommon = useTranslations('common');
  const asker = useAsker(agent);
  const [sending, setSending] = useState<string | null>(null);
  // A send that the service took, or that found the request not open: no button after it.
  const [settled, setSettled] = useState<Exclude<AccessAnswerResult, 'failed'> | null>(null);
  const actionable = !readOnly && settled === null && rights !== null;

  const send = async (key: string, decision: 'approve' | 'reject', scope?: AccessScope) => {
    setSending(key);
    const result = await onAnswer(request.requestId, decision, scope);
    setSending(null);
    if (result !== 'failed') setSettled(result);
  };
  const answers = actionable && (rights.approve || rights.reject) && (
    <>
      {rights.approve && (
        <Button size="sm" disabled={sending !== null} onClick={() => void send('sandbox', 'approve', 'sandbox')}>
          {sending === 'sandbox' && <Spinner size={12} />}
          {t('allowSandbox')}
        </Button>
      )}
      {rights.approve && rights.allow_in_workspace && (
        <Button size="sm" variant="secondary" disabled={sending !== null} onClick={() => void send('workspace', 'approve', 'workspace')}>
          {sending === 'workspace' && <Spinner size={12} />}
          {t('allowWorkspace')}
        </Button>
      )}
      {rights.reject && (
        <Button size="sm" variant="ghost" disabled={sending !== null} onClick={() => void send('reject', 'reject')}>
          {sending === 'reject' && <Spinner size={12} />}
          {t('reject')}
        </Button>
      )}
    </>
  );

  return (
    <RequestCard
      tone={readOnly && !link ? 'wait' : 'need'}
      title={tWork('wantsAccess', { agent: asker })}
      command={whereOf(request)}
      data-request-id={request.requestId}
      data-kind="access"
      data-testid={link ? 'work-request' : undefined}
      actions={answers || link ? (
        <>
          {answers}
          {link}
        </>
      ) : undefined}
    >
      <dl className="agent-session-card-facts">
        <dt>{tCommon('process')}</dt>
        <dd dir="ltr">{request.binary ? <code>{request.binary}</code> : t('notNamed')}</dd>
        <dt>{t('rule')}</dt>
        <dd>{ruleOf(request)}</dd>
      </dl>
      {actionable && !rights.approve && <p className="agent-session-note">{rights.reject ? t('adminMustApproveRejectable') : t('adminMustApprove')}</p>}
      {readOnly && !link && <p className="agent-session-note">{t('waits')}</p>}
      {!readOnly && settled !== null && <p className="agent-session-note">{translate(SETTLED_NOTE[settled])}</p>}
    </RequestCard>
  );
}

const whereOf = ({ host, port }: AccessRequestView) => (port === null ? host : `${host}:${port}`);
const ruleOf = ({ rule }: AccessRequestView) => [rule.protocol === 'tcp' ? 'TCP' : 'HTTP', rule.access].filter(Boolean).join(', ');

/** A question this short is the title of its card. */
const TITLE_LENGTH = 160;
const isTitle = (message: string) => message.length > 0 && message.length <= TITLE_LENGTH && !message.includes('\n');

/** An open request of an agent, with its answers; `readOnly`: another person answers it. */
export function AgentRequestCard({
  request,
  step,
  readOnly = false,
  agent,
  link,
  onAnswer,
  rights = null,
  onAccessAnswer,
}: {
  request: AgentRequest;
  /** The step it asks for, as read: the card shows what the agent wrote for it. */
  step: ToolStep | null;
  readOnly?: boolean;
  agent?: string;
  link?: ReactNode;
  onAnswer: SendAnswer;
  rights?: SessionAccessRights | null;
  onAccessAnswer?: SendAccessAnswer;
}) {
  const t = useTranslations('agentSessions.requests');
  const tWork = useTranslations('work.request');
  const asker = useAsker(agent);
  const marks = { 'data-request-id': request.requestId, 'data-kind': request.kind, 'data-testid': link ? 'work-request' : 'agent-session-request' };
  const tone = readOnly ? 'wait' : 'need';
  const waits = readOnly && <p className="agent-session-note">{t('waits')}</p>;
  if (request.kind === 'access') {
    return <AccessRequestCard request={request} readOnly={readOnly || !onAccessAnswer} agent={agent} rights={rights} onAnswer={onAccessAnswer ?? NO_ANSWER} link={link} />;
  }
  if (request.kind === 'permission') {
    const { asked, reason, runs } = permissionText(request, step);
    return (
      <RequestCard
        {...marks}
        tone={tone}
        title={runs ? tWork('wantsToRun', { agent: asker }) : tWork('asksPermission', { agent: asker })}
        reason={reason}
        command={asked ?? undefined}
        actions={
          readOnly ? (
            link
          ) : (
            <>
              <PermissionChoices request={request} onAnswer={onAnswer} />
              {link}
            </>
          )
        }
      >
        {step && <AskedStep step={step} runs={runs} />}
        {(request.truncated || step?.truncated) && <CutNote />}
        {waits}
      </RequestCard>
    );
  }
  const page = safeLink(request.url);
  // In the session it is clear who asks; in a task, the card names the agent.
  const titled = agent === undefined && isTitle(request.message);
  return (
    <RequestCard {...marks} tone={tone} title={titled ? request.message : tWork('asks', { agent: asker })} reason={titled ? undefined : request.message || undefined}>
      {request.truncated && <CutNote />}
      {page && (
        <a className="agent-session-card-link touch-target" href={page} target="_blank" rel="noopener noreferrer">
          <ExternalLink size={12} aria-hidden="true" />
          {tWork('openLink')}
        </a>
      )}
      {!readOnly && <QuestionForm request={request} onAnswer={onAnswer} link={link} />}
      {waits}
    </RequestCard>
  );
}

const NO_ANSWER: SendAccessAnswer = async () => 'failed';

/** What a request asks for, for a screen reader that hears of it once. */
export function useRequestWords(): (request: AgentRequest, step: ToolStep | null) => string {
  const tWork = useTranslations('work.request');
  const agent = useAsker(undefined);
  return (request, step) => {
    if (request.kind === 'access') return `${tWork('wantsAccess', { agent })}: ${whereOf(request)}`;
    if (request.kind === 'question') return `${tWork('asks', { agent })}: ${request.message}`;
    const { asked, runs } = permissionText(request, step);
    return [runs ? tWork('wantsToRun', { agent }) : tWork('asksPermission', { agent }), asked].filter(Boolean).join(': ');
  };
}

/** The answer of a permission, in words: "Allow once (by you)". */
export function permissionAnswer(request: PermissionRequest, currentUserId: string | null): string {
  const answer = request.answer;
  if (!answer) return translate(msg('agentSessions.requests.closed'));
  if (answer.outcome === 'cancelled') return translate(msg('agentSessions.requests.cancelled'));
  const chosen = request.options.find((option) => option.id === answer.optionId);
  return withBy(chosen?.name ?? answer.optionId ?? translate(msg('agentSessions.requests.answered')), answer.by, currentUserId);
}

function questionAnswer({ answer }: QuestionRequest, currentUserId: string | null): string {
  if (!answer) return translate(msg('agentSessions.requests.closed'));
  if (answer.action === 'accept') return withBy(translate(msg('agentSessions.requests.answered')), answer.by, currentUserId);
  return answer.action === 'decline' ? withBy(translate(msg('agentSessions.requests.declined')), answer.by, currentUserId) : translate(msg('agentSessions.requests.cancelled'));
}

/** A question or a network access that is not open any more: one line, with what was asked behind it. */
export function AnsweredRequest({ request, currentUserId }: { request: QuestionRequest | AccessRequestView; currentUserId: string | null }) {
  const tCommon = useTranslations('common');
  const t = useTranslations('agentSessions.requests');
  if (request.kind === 'access') {
    const said = request.answer ? accessAnswerLabel(request, currentUserId) : t('closed');
    return (
      <Fold
        data-request-id={request.requestId}
        summary={
          <>
            <bdi dir="ltr">{whereOf(request)}</bdi>. <span data-answer="">{said}</span>
          </>
        }
      >
        <dl className="agent-session-card-facts">
          <dt>{tCommon('process')}</dt>
          <dd dir="ltr">{request.binary || t('notNamed')}</dd>
          <dt>{t('rule')}</dt>
          <dd>{ruleOf(request)}</dd>
        </dl>
      </Fold>
    );
  }
  const labels = new Map(questionFields(request.schema).map((field) => [field.name, field.label]));
  const content = request.answer?.action === 'accept' ? Object.entries(request.answer.content ?? {}) : [];
  const summary = content.length === 1 ? String(typeof content[0][1] === 'string' ? content[0][1] : JSON.stringify(content[0][1])) : contentSummary(Object.fromEntries(content));
  return (
    <Fold
      data-request-id={request.requestId}
      summary={
        <span data-answer="">
          {questionAnswer(request, currentUserId)}
          {summary && (
            <>
              {': '}
              <bdi className="agent-session-answer">{summary}</bdi>
            </>
          )}
        </span>
      }
    >
      <p className="agent-session-asked own-direction" dir="auto">
        {request.message}
      </p>
      {request.truncated && <CutNote />}
      {content.length > 0 && (
        <dl className="agent-session-card-facts">
          {content.map(([name, value]) => (
            <div key={name} className="contents">
              <dt>{labels.get(name) ?? name}</dt>
              <dd dir="auto">{typeof value === 'string' ? value : JSON.stringify(value)}</dd>
            </div>
          ))}
        </dl>
      )}
    </Fold>
  );
}
