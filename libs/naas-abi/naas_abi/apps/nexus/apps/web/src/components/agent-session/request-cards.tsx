'use client';

/**
 * The cards of what the agent asks: a permission (one button for each option) and a question
 * (a form, or a link). A click sends the answer; the card then waits for the answer's event,
 * which shows the answer and who gave it.
 */
import { useId, useState } from 'react';
import { ExternalLink, HelpCircle, ShieldQuestion } from 'lucide-react';
import { Button, type ButtonProps } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { Spinner } from '@/components/ui/spinner';
import type { AnswerInput } from '@/lib/agent-sessions/types';
import type { PermissionRequest, QuestionRequest } from '@/lib/agent-sessions/reducer';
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
