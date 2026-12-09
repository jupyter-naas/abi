'use client';

/**
 * The cards of what the agent asks: a permission (one button for each option), a question
 * (a form, or a link), and an access request (a host that the session's sandbox denied). A
 * click sends the answer; the card then waits for the answer's event, which shows the answer
 * and who gave it.
 */
import { useId, useState } from 'react';
import { ExternalLink, Globe, HelpCircle, ShieldQuestion } from 'lucide-react';
import { Button, type ButtonProps } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { Spinner } from '@/components/ui/spinner';
import type { AnswerInput } from '@/lib/agent-sessions/types';
import type { AccessRequestView, PermissionRequest, QuestionRequest } from '@/lib/agent-sessions/reducer';
import type { AccessScope, SessionAccessRights } from '@/lib/agent-sessions/sandbox-policy';
import {
  contentSummary,
  initialValues,
  questionContent,
  questionFields,
  type QuestionValues,
} from '@/lib/agent-sessions/question-form';
import { CutNote } from './cut-note';

/** Sends an answer; resolves false when it was refused (the card can be used again). */
export type SendAnswer = (requestId: string, answer: AnswerInput) => Promise<boolean>;

/** Who answered, in words. */
export function answeredBy(by: string | null, currentUserId: string | null): string {
  if (!by) return '';
  if (by === 'service') return 'by the service';
  if (currentUserId && (by === currentUserId || by.endsWith(`:${currentUserId}`) || by.endsWith(`/${currentUserId}`))) return 'by you';
  return 'by another person';
}

/** "Allow once (by you)". */
function withBy(text: string, by: string | null, currentUserId: string | null): string {
  const who = answeredBy(by, currentUserId);
  return who ? `${text} (${who})` : text;
}

function optionVariant(kind: string): ButtonProps['variant'] {
  if (kind === 'allow_once') return 'primary';
  if (kind === 'allow_always') return 'secondary';
  if (kind.startsWith('reject')) return 'destructive-ghost';
  return 'secondary';
}

export function PermissionCard({
  request,
  readOnly,
  currentUserId,
  onAnswer,
}: {
  request: PermissionRequest;
  readOnly: boolean;
  currentUserId: string | null;
  onAnswer: SendAnswer;
}) {
  const [sending, setSending] = useState<string | null>(null);
  const open = !request.answer && !request.closed;
  const answer = request.answer;
  const chosen = answer?.optionId ? request.options.find((o) => o.id === answer.optionId) : undefined;

  const choose = async (optionId: string) => {
    setSending(optionId);
    const sent = await onAnswer(request.requestId, { option_id: optionId });
    // Sent: the card keeps "Sending" until the answer's event comes. Refused: usable again.
    if (!sent) setSending(null);
  };

  return (
    <div className={`agent-session-card${open ? ' is-open' : ''}`} data-request-id={request.requestId} data-kind="permission">
      <div className="agent-session-card-head">
        <ShieldQuestion size={14} aria-hidden="true" />
        <span className="agent-session-card-title">{request.title || 'The agent asks for permission'}</span>
      </div>
      {request.truncated && <CutNote />}
      {open && !readOnly && (
        <div className="agent-session-card-actions">
          {request.options.map((option) => (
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
        </div>
      )}
      {open && readOnly && <p className="agent-session-card-note">Waits for an answer</p>}
      {answer && (
        <p className="agent-session-card-answer" data-answer="">
          {answer.outcome === 'cancelled'
            ? 'Cancelled'
            : withBy(chosen?.name ?? answer.optionId ?? 'Answered', answer.by, currentUserId)}
        </p>
      )}
      {!answer && request.closed && <p className="agent-session-card-answer">Closed with no answer</p>}
    </div>
  );
}

function QuestionFieldInput({
  field,
  value,
  error,
  disabled,
  onChange,
}: {
  field: ReturnType<typeof questionFields>[number];
  value: string | boolean;
  error?: string;
  disabled: boolean;
  onChange: (value: string | boolean) => void;
}) {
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
  return (
    <Field label={field.label} htmlFor={id} hint={field.description ?? undefined} error={error}>
      {field.type === 'enum' ? (
        <Select id={id} value={String(value)} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
          <option value="">Choose…</option>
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

export function QuestionCard({
  request,
  readOnly,
  currentUserId,
  onAnswer,
}: {
  request: QuestionRequest;
  readOnly: boolean;
  currentUserId: string | null;
  onAnswer: SendAnswer;
}) {
  const [values, setValues] = useState<QuestionValues>(() => initialValues(request.schema));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [sending, setSending] = useState<string | null>(null);
  const open = !request.answer && !request.closed;
  const fields = questionFields(request.schema);
  const answer = request.answer;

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
    <div className={`agent-session-card${open ? ' is-open' : ''}`} data-request-id={request.requestId} data-kind="question">
      <div className="agent-session-card-head">
        <HelpCircle size={14} aria-hidden="true" />
        <span className="agent-session-card-title">{request.message || 'The agent has a question'}</span>
      </div>
      {request.truncated && <CutNote />}
      {request.url && (
        <a className="agent-session-card-link" href={request.url} target="_blank" rel="noopener noreferrer">
          <ExternalLink size={12} aria-hidden="true" />
          Open the link
        </a>
      )}
      {open && !readOnly && (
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
              value={values[field.name] ?? ''}
              error={errors[field.name]}
              disabled={sending !== null}
              onChange={(value) => setValues((current) => ({ ...current, [field.name]: value }))}
            />
          ))}
          <div className="agent-session-card-actions">
            <Button type="submit" size="sm" disabled={sending !== null}>
              {sending === 'accept' && <Spinner size={12} />}
              Accept
            </Button>
            <Button size="sm" variant="secondary" disabled={sending !== null} onClick={() => void send('decline')}>
              {sending === 'decline' && <Spinner size={12} />}
              Decline
            </Button>
            <Button size="sm" variant="ghost" disabled={sending !== null} onClick={() => void send('cancel')}>
              {sending === 'cancel' && <Spinner size={12} />}
              Cancel
            </Button>
          </div>
        </form>
      )}
      {open && readOnly && <p className="agent-session-card-note">Waits for an answer</p>}
      {answer && (
        <p className="agent-session-card-answer" data-answer="">
          {answer.action === 'accept'
            ? withBy(answer.content ? `Answered: ${contentSummary(answer.content)}` : 'Answered', answer.by, currentUserId)
            : answer.action === 'decline'
              ? withBy('Declined', answer.by, currentUserId)
              : 'Cancelled'}
        </p>
      )}
      {!answer && request.closed && <p className="agent-session-card-answer">Closed with no answer</p>}
    </div>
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
    return answer.reason ? `Closed with no answer: ${answer.reason}` : 'Closed with no answer';
  }
  const text =
    answer.outcome === 'approved'
      ? answer.scope === 'workspace'
        ? 'Allowed in this workspace'
        : answer.scope === 'project'
          ? 'Allowed in the project'
          : 'Allowed in this sandbox'
      : 'Rejected';
  return withBy(text, answer.by, currentUserId);
}

/** What the card says while its answer event has not come: after a send, or a send that found
 *  the request answered or closed. */
const SETTLED_NOTE: Record<Exclude<AccessAnswerResult, 'failed'>, string> = {
  sent: 'Your answer was sent.',
  not_open: 'This request is not open any more.',
};

export function AccessRequestCard({
  request,
  readOnly,
  currentUserId,
  rights,
  onAnswer,
}: {
  request: AccessRequestView;
  readOnly: boolean;
  currentUserId: string | null;
  /** What the caller may answer; null while it is not read (no button then). */
  rights: SessionAccessRights | null;
  onAnswer: SendAccessAnswer;
}) {
  const [sending, setSending] = useState<string | null>(null);
  // A send that the service took, or that found the request not open: no button after it.
  const [settled, setSettled] = useState<Exclude<AccessAnswerResult, 'failed'> | null>(null);
  const open = !request.answer && !request.closed;
  const actionable = open && !readOnly && settled === null && rights !== null;
  const where = request.port === null ? request.host : `${request.host}:${request.port}`;
  const rule = [request.rule.protocol === 'tcp' ? 'TCP' : 'HTTP', request.rule.access].filter(Boolean).join(', ');

  const send = async (key: string, decision: 'approve' | 'reject', scope?: AccessScope) => {
    setSending(key);
    const result = await onAnswer(request.requestId, decision, scope);
    setSending(null);
    if (result !== 'failed') setSettled(result);
  };

  return (
    <div className={`agent-session-card${open ? ' is-open' : ''}`} data-request-id={request.requestId} data-kind="access">
      <div className="agent-session-card-head">
        <Globe size={14} aria-hidden="true" />
        <span className="agent-session-card-title">The agent&apos;s sandbox asks for network access</span>
      </div>
      <dl className="agent-session-card-facts">
        <dt>Host</dt>
        <dd>
          <code>{where}</code>
        </dd>
        <dt>Process</dt>
        <dd>
          <code>{request.binary || 'not named'}</code>
        </dd>
        <dt>Rule</dt>
        <dd>{rule}</dd>
      </dl>
      {actionable && (rights.approve || rights.reject) && (
        <div className="agent-session-card-actions">
          {rights.approve && (
            <Button size="sm" disabled={sending !== null} onClick={() => void send('sandbox', 'approve', 'sandbox')}>
              {sending === 'sandbox' && <Spinner size={12} />}
              Allow in this sandbox
            </Button>
          )}
          {rights.approve && rights.allow_in_workspace && (
            <Button
              size="sm"
              variant="secondary"
              disabled={sending !== null}
              onClick={() => void send('workspace', 'approve', 'workspace')}
            >
              {sending === 'workspace' && <Spinner size={12} />}
              Allow in this workspace
            </Button>
          )}
          {rights.reject && (
            <Button size="sm" variant="destructive-ghost" disabled={sending !== null} onClick={() => void send('reject', 'reject')}>
              {sending === 'reject' && <Spinner size={12} />}
              Reject
            </Button>
          )}
        </div>
      )}
      {actionable && !rights.approve && (
        <p className="agent-session-card-note">
          {rights.reject ? 'A workspace admin must approve it. You can reject it.' : 'A workspace admin must approve it.'}
        </p>
      )}
      {open && readOnly && <p className="agent-session-card-note">Waits for an answer</p>}
      {open && !readOnly && settled !== null && <p className="agent-session-card-note">{SETTLED_NOTE[settled]}</p>}
      {request.answer && (
        <p className="agent-session-card-answer" data-answer="">
          {accessAnswerLabel(request, currentUserId)}
        </p>
      )}
      {!request.answer && request.closed && <p className="agent-session-card-answer">Closed with no answer</p>}
    </div>
  );
}
