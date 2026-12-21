'use client';

/** Starting a run (with an optional payload) and cancelling one. */
import { useMemo, useState } from 'react';
import { AlertTriangle, Play } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Message } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import type { Failure } from '../data/data-api';
import { Kbd } from '../data/data-ui';
import { CodeView } from '../data/viewers/code-view';
import type { JsonSchema, RunSummary } from './jobs-types';
import { SchemaForm } from './schema-fields';
import {
  buildForm,
  formIssues,
  initialValues,
  toPayload,
  validate,
  type FormState,
  type Issue,
} from './schema-form';

/** The payload must be a JSON object; an error message, or ``null``. */
export function payloadError(text: string): Message | null {
  if (!text.trim()) return null;
  try {
    const value = JSON.parse(text) as unknown;
    return value !== null && typeof value === 'object' && !Array.isArray(value) ? null : msg('settings.platform.system.orchestrations.dialogs.notObject');
  } catch {
    return msg('settings.platform.system.orchestrations.dialogs.notJson');
  }
}

const parseObject = (text: string): Record<string, unknown> => (text.trim() ? (JSON.parse(text) as Record<string, unknown>) : {});

const pretty = (value: unknown) =>
  value && typeof value === 'object' && Object.keys(value as object).length ? JSON.stringify(value, null, 2) : '{}';

/** A pointer as the field it names: "/window/days" is "window.days"; "" is the input itself. */
const where = (path: string, input: string) => (path ? path.slice(1).split('/').join('.') : input);

function IssueList({ issues }: { issues: Issue[] }) {
  const t = useTranslations('settings.platform.system.orchestrations.dialogs');
  const text = useText();
  return (
    <ul className="sf-issues" aria-label={t('problems')}>
      {issues.map((issue, i) => (
        <li key={i} className="data-field-error">
          <code className="data-mono">{where(issue.path, t('inputPath'))}</code> {text(issue.message)}
        </li>
      ))}
    </ul>
  );
}

/**
 * Start a run. A workflow brings its input schema: the dialog renders a form
 * from it (JSON editor on the side), or only the editor when the schema has no
 * form. The input is checked against the schema before anything is sent, and
 * the API's own refusal (422) is shown too.
 */
export function TriggerDialog({
  job,
  moduleId,
  initialPayload,
  rerun,
  schema = null,
  workflow = false,
  onSubmit,
  onClose,
}: {
  job: string;
  moduleId: string;
  initialPayload: unknown;
  rerun: boolean;
  /** The workflow's input schema; null for a plain job or a workflow that declares none. */
  schema?: JsonSchema | null;
  workflow?: boolean;
  onSubmit: (payload: Record<string, unknown>) => Promise<Failure | null>;
  onClose: () => void;
}) {
  const t = useTranslations('settings.platform.system.orchestrations.dialogs');
  const tc = useTranslations('common');
  const tText = useText();
  const fields = useMemo(() => buildForm(schema), [schema]);
  const [mode, setMode] = useState<'form' | 'json'>(fields ? 'form' : 'json');
  const [form, setForm] = useState<FormState>(() => ({ values: initialValues(fields ?? [], initialPayload), drafts: {} }));
  const [text, setText] = useState(() => pretty(initialPayload));
  const [busy, setBusy] = useState(false);
  const [attempted, setAttempted] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [switchError, setSwitchError] = useState<string | null>(null);

  const syntax = mode === 'json' ? payloadError(text) : null;
  const issues: Issue[] = useMemo(() => {
    if (!schema) return [];
    if (mode === 'form' && fields) return formIssues(schema, fields, form);
    return syntax ? [] : validate(schema, parseObject(text));
  }, [schema, fields, mode, form, text, syntax]);

  const switchTo = (next: 'form' | 'json') => {
    if (next === mode || !fields) return;
    setSwitchError(null);
    if (next === 'json') {
      setText(pretty(toPayload(fields, form.values)));
    } else {
      const error = payloadError(text);
      if (error) return setSwitchError(t('fixJson', { error: tText(error) }));
      setForm({ values: initialValues(fields, parseObject(text)), drafts: {} });
    }
    setMode(next);
  };

  const submit = async () => {
    if (syntax || busy) return;
    if (issues.length) {
      setAttempted(true);
      return;
    }
    setBusy(true);
    setFailure(null);
    const payload = mode === 'form' && fields ? toPayload(fields, form.values) : parseObject(text);
    const result = await onSubmit(payload);
    setBusy(false);
    if (result) {
      setFailure(result);
      setAttempted(true);
    }
  };

  // What the API refused (cleared as soon as the input changes).
  const refused = failure?.errors?.length ? failure.errors : [];
  const shown = attempted ? (refused.length && !issues.length ? refused : issues) : [];
  return (
    <Dialog
      title={rerun ? t('runAgain', { job }) : t('runNow', { job })}
      description={<span className="data-mono">{moduleId}</span>}
      icon={<Play size={18} />}
      size="lg"
      onClose={onClose}
      onSubmit={submit}
      footer={
        <>
          <span className="data-modal-hint">
            {t('audit')} <Kbd>⌘</Kbd>
            <Kbd>↵</Kbd>
          </span>
          <Button variant="secondary" onClick={onClose}>
            {tc('cancel')}
          </Button>
          <Button disabled={Boolean(syntax) || busy} onClick={submit}>
            {busy ? <Spinner size={14} /> : <Play size={14} aria-hidden="true" />} {busy ? t('starting') : t('run')}
          </Button>
        </>
      }
    >
      {workflow ? (
        <p className="text-muted-foreground">
          {t('workflowIntro')}
        </p>
      ) : (
        <p className="text-muted-foreground">
          {t.rich('jobIntro', { code: (chunks) => <code className="data-mono">{chunks}</code> })}
        </p>
      )}
      {fields && (
        <Tabs
          variant="segmented"
          label={t('editor')}
          className="w-fit"
          value={mode}
          onChange={switchTo}
          items={[
            { id: 'form', label: t('form') },
            { id: 'json', label: t('json') },
          ]}
        />
      )}
      {schema && !fields && (
        <Notice tone="info">
          {t('noForm')}
        </Notice>
      )}
      {mode === 'form' && fields ? (
        <SchemaForm fields={fields} state={form} issues={shown} onState={(next) => {
            setForm(next);
            setFailure(null);
          }} />
      ) : (
        <div className="jobs-payload-editor">
          <CodeView
            value={text}
            language="json"
            readOnly={false}
            onChange={(next) => {
              setText(next);
              setFailure(null);
            }}
          />
        </div>
      )}
      {switchError && <p className="data-field-error">{switchError}</p>}
      {syntax && <p className="data-field-error">{tText(syntax)}</p>}
      {mode === 'json' && shown.length > 0 && <IssueList issues={shown} />}
      {failure && (
        <Notice tone="error" icon={<AlertTriangle size={14} aria-hidden="true" />}>
          {failure.reason}
        </Notice>
      )}
    </Dialog>
  );
}

export function CancelDialog({
  run,
  onConfirm,
  onClose,
}: {
  run: RunSummary;
  onConfirm: () => Promise<Failure | null>;
  onClose: () => void;
}) {
  const t = useTranslations('settings.platform.system.orchestrations.dialogs');
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const submit = async () => {
    setBusy(true);
    const result = await onConfirm();
    setBusy(false);
    if (result) setFailure(result);
  };
  return (
    <ConfirmDialog
      open
      title={t('cancelTitle', { job: run.job })}
      confirmLabel={busy ? t('cancelling') : t('cancelRun')}
      cancelLabel={t('keepRunning')}
      busy={busy}
      error={failure?.reason}
      onConfirm={submit}
      onCancel={onClose}
    >
      <p className="text-muted-foreground">
        {t.rich('cancelBody', { run: run.run_id, code: (chunks) => <code className="data-mono">{chunks}</code> })}
      </p>
    </ConfirmDialog>
  );
}
