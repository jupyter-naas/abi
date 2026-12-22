'use client';

/** Destructive confirmation and the value editor (create or replace), on the kit's dialog. */
import { useState, type KeyboardEvent } from 'react';
import { AlertTriangle, Eye, EyeOff, FileUp, Pencil, Plus, Trash2, UploadCloud } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import { cn } from '@/lib/utils';
import type { Failure, Result, WriteOptions } from './data-api';
import { TTL_UNITS, childId, confirmed, formatBytes, ttlSeconds, type TtlUnit } from './data-model';
import type { ResourceEntry } from './data-types';
import { Kbd } from './data-ui';
import { CopyButton } from '@/components/ui/copy-button';
import type { ServiceView } from './services/types';
import { CodeView } from './viewers/code-view';

function ErrorLine({ failure }: { failure: Failure | null }) {
  if (!failure) return null;
  return (
    <Notice tone="error" icon={<AlertTriangle size={14} aria-hidden="true" />}>
      {failure.reason}
    </Notice>
  );
}

const invalid = (bad: boolean) => (bad ? { 'aria-invalid': true, className: 'border-destructive' } : {});

function ConfirmInput({
  id,
  action,
  value,
  onChange,
}: {
  id: string;
  /** What typing the id confirms: deleting or evicting the entry, or replacing its value. */
  action: 'delete' | 'evict' | 'replace';
  value: string;
  onChange: (value: string) => void;
}) {
  const t = useTranslations('settings.platform.system.data.dialogs');
  return (
    <Field label={t.rich('typeToConfirm', { action, id: () => <code className="font-mono">{id}</code> })}>
      <Input
        {...invalid(Boolean(value) && !confirmed(value, id))}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        autoComplete="off"
        spellCheck={false}
        aria-label={t('typeIdLabel')}
        data-autofocus
      />
    </Field>
  );
}

export function DeleteDialog({
  entry,
  noun,
  verb: verbProp = 'delete',
  warning,
  onConfirm,
  onClose,
}: {
  entry: ResourceEntry;
  noun: string;
  /** ``evict`` (or the former ``Evict``) evicts; anything else deletes. */
  verb?: string;
  warning?: string;
  onConfirm: (typed: string) => Promise<Failure | null>;
  onClose: () => void;
}) {
  const t = useTranslations('settings.platform.system.data.dialogs');
  const tc = useTranslations('common');
  const verb = verbProp.toLowerCase() === 'evict' ? 'evict' : 'delete';
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const ready = confirmed(typed, entry.id) && !busy;
  const submit = async () => {
    if (!ready) return;
    setBusy(true);
    const result = await onConfirm(typed);
    setBusy(false);
    if (result) setFailure(result);
  };
  return (
    <Dialog
      title={t('deleteTitle', { verb, noun })}
      description={entry.name}
      icon={<Trash2 size={18} />}
      tone="danger"
      onClose={onClose}
      onSubmit={submit}
      footer={
        <>
          <span className="data-modal-hint">
            {t('recorded')} · <Kbd>⌘</Kbd>
            <Kbd>↵</Kbd>
          </span>
          <Button variant="secondary" onClick={onClose}>
            {tc('cancel')}
          </Button>
          <Button variant="destructive" disabled={!ready} onClick={submit}>
            {busy ? <Spinner size={14} /> : null}
            {busy ? t('deleting', { verb }) : t('deleteTitle', { verb, noun })}
          </Button>
        </>
      }
    >
      <p className="text-muted-foreground">{warning ? t('warningUndone', { warning }) : t('undone')}</p>
      <div className="data-id-box">
        <code className="data-mono">{entry.id}</code>
        <CopyButton value={entry.id} label={t('copyId')} />
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <ConfirmInput id={entry.id} action={verb} value={typed} onChange={setTyped} />
      </form>
      <ErrorLine failure={failure} />
    </Dialog>
  );
}

export interface EditorRequest {
  mode: 'create' | 'edit';
  parent: string;
  parentLabel: string;
  entry?: ResourceEntry;
  initial: string;
}

export function EditorDialog({
  request,
  view,
  writeFormat,
  expiry = false,
  onSave,
  onClose,
}: {
  request: EditorRequest;
  view: ServiceView;
  writeFormat: string;
  /** The service takes an expiry on create (``capabilities.expiry``). */
  expiry?: boolean;
  onSave: (
    id: string,
    body: Blob | string,
    confirm?: string,
    options?: WriteOptions,
  ) => Promise<Result<ResourceEntry>>;
  onClose: () => void;
}) {
  const t = useTranslations('settings.platform.system.data.dialogs');
  const tc = useTranslations('common');
  const text = useText();
  const editing = request.mode === 'edit';
  const spec = view.editor ?? { language: () => 'plaintext' };
  const [name, setName] = useState('');
  const [value, setValue] = useState(request.initial);
  const [file, setFile] = useState<File | null>(null);
  const [tab, setTab] = useState<'write' | 'upload'>('write');
  const [typed, setTyped] = useState('');
  const [mustConfirm, setMustConfirm] = useState<string | null>(editing ? (request.entry?.id ?? null) : null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [shown, setShown] = useState(!spec.secret);
  const [ttlAmount, setTtlAmount] = useState('');
  const [ttlUnit, setTtlUnit] = useState<TtlUnit>('minutes');
  const compact = typeof spec.compact === 'function' ? spec.compact(request.entry) : Boolean(spec.compact);

  const id = editing ? (request.entry?.id ?? '') : childId(request.parent, name || (file?.name ?? ''));
  const language = spec.language(id || name, request.entry);
  const nameError = !editing && name ? (spec.validateName?.(name) ?? null) : null;
  const valueError = tab === 'write' && value ? (spec.validate?.(value) ?? null) : null;
  const hasName = editing || Boolean(name.trim() || (tab === 'upload' && file));
  const asksExpiry = expiry && !editing;
  const ttl = asksExpiry ? ttlSeconds(ttlAmount, ttlUnit) : undefined;
  const ready =
    hasName &&
    !nameError &&
    !valueError &&
    ttl !== null &&
    !busy &&
    (tab === 'write' || file !== null) &&
    (mustConfirm === null || confirmed(typed, mustConfirm));

  const save = async () => {
    if (!ready) return;
    setBusy(true);
    setFailure(null);
    const body: Blob | string = tab === 'upload' && file ? file : value;
    const options = asksExpiry ? (ttl ? { ttlSeconds: ttl } : {}) : undefined;
    const result = await onSave(id, body, mustConfirm ? typed : undefined, options);
    setBusy(false);
    if (result.ok) return;
    if (result.status === 409 && result.confirm) {
      setMustConfirm(result.confirm);
      setTyped('');
      setFailure({ ...result, reason: t('replaceConfirm', { id: result.confirm }) });
      return;
    }
    setFailure(result);
  };
  // ⌘/Ctrl+S saves too (the kit dialog submits on ⌘/Ctrl+Enter).
  const saveKey = (event: KeyboardEvent) => {
    if ((event.metaKey || event.ctrlKey) && event.key === 's') {
      event.preventDefault();
      void save();
    }
  };

  const viewLabel = text(view.label);
  const title = editing ? t('editTitle', { name: request.entry?.name ?? '' }) : t('newTitle', { one: text(view.noun.one) });
  return (
    <Dialog
      // On the whole dialog: the footer buttons and the panel itself, not only the fields.
      onKeyDown={saveKey}
      title={title}
      description={
        editing ? (
          <code className="data-mono">{request.entry?.id}</code>
        ) : request.parent ? (
          t('inParent', { parent: request.parentLabel })
        ) : (
          viewLabel
        )
      }
      icon={editing ? <Pencil size={18} /> : <Plus size={18} />}
      size={compact ? 'md' : 'xl'}
      onClose={onClose}
      onSubmit={save}
      footer={
        <>
          <span className="data-modal-hint">
            {writeFormat ? t('format', { format: writeFormat }) : t('savedAsText')} ·{' '}
            {t.rich('saveKeys', { keys: () => (<><Kbd>⌘</Kbd><Kbd>S</Kbd></>) })}
          </span>
          <Button variant="secondary" onClick={onClose}>
            {tc('cancel')}
          </Button>
          <Button disabled={!ready} onClick={save}>
            {busy ? <Spinner size={14} /> : null}
            {busy ? tc('saving') : mustConfirm ? t('replace') : editing ? tc('save') : tc('create')}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {!editing && (
          <label className="data-editor-name">
            <span className="data-editor-name-prefix">{request.parent ? `${request.parentLabel} /` : tc('name')}</span>
            <Input
              {...invalid(Boolean(nameError))}
              value={name}
              placeholder={spec.namePlaceholder ? text(spec.namePlaceholder) : t('namePlaceholder', { one: text(view.noun.one) })}
              onChange={(e) => setName(e.target.value)}
              autoComplete="off"
              spellCheck={false}
              aria-label={tc('name')}
              data-autofocus
            />
          </label>
        )}
        {nameError && <p className="data-field-error">{text(nameError)}</p>}
        {spec.allowUpload && (
          <Tabs
            variant="segmented"
            label={t('valueSource')}
            className="w-fit"
            value={tab}
            onChange={setTab}
            items={[
              { id: 'write', label: t('write'), icon: <Pencil size={13} aria-hidden="true" /> },
              { id: 'upload', label: t('uploadFile'), icon: <FileUp size={13} aria-hidden="true" /> },
            ]}
          />
        )}
        {tab === 'write' && compact ? (
          <Field label={t('value')}>
            <span className="data-editor-value-row">
              <Textarea
                className={cn('data-editor-textarea', !shown && 'data-editor-textarea-hidden')}
                value={value}
                rows={3}
                onChange={(e) => setValue(e.target.value)}
                autoComplete="off"
                spellCheck={false}
                aria-label={t('value')}
                data-autofocus={editing ? true : undefined}
              />
              {spec.secret && (
                <Button
                  variant="secondary"
                  size="icon"
                  aria-label={shown ? t('hideValue') : t('showValue')}
                  title={shown ? t('hideValue') : t('showValue')}
                  onClick={() => setShown(!shown)}
                >
                  {shown ? <EyeOff size={14} aria-hidden="true" /> : <Eye size={14} aria-hidden="true" />}
                </Button>
              )}
            </span>
          </Field>
        ) : tab === 'write' ? (
          <div className="data-editor-code">
            <CodeView value={value} language={language} readOnly={false} onChange={setValue} />
          </div>
        ) : (
          <label className="data-dropzone">
            <UploadCloud size={22} aria-hidden="true" />
            <span>{file ? `${file.name} · ${formatBytes(file.size)}` : t('chooseFile')}</span>
            <input
              type="file"
              className="sr-only"
              aria-label={t('fileToUpload')}
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </label>
        )}
        {valueError && <p className="data-field-error">{text(valueError)}</p>}
        {asksExpiry && (
          <div className="data-editor-expiry">
            <label className="text-xs text-muted-foreground" htmlFor="data-editor-expiry">
              {t('expiresAfter')}
            </label>
            <Input
              id="data-editor-expiry"
              {...invalid(ttl === null)}
              value={ttlAmount}
              placeholder={t('never')}
              inputMode="numeric"
              onChange={(e) => setTtlAmount(e.target.value)}
              aria-label={t('expiresAfter')}
            />
            <Select value={ttlUnit} onChange={(e) => setTtlUnit(e.target.value as TtlUnit)} aria-label={t('expiryUnit')}>
              {(Object.keys(TTL_UNITS) as TtlUnit[]).map((unit) => (
                <option key={unit} value={unit}>
                  {t('ttlUnit', { unit })}
                </option>
              ))}
            </Select>
          </div>
        )}
        {ttl === null && <p className="data-field-error">{t('expiryInvalid')}</p>}
        {mustConfirm && <ConfirmInput id={mustConfirm} action="replace" value={typed} onChange={setTyped} />}
        <ErrorLine failure={failure} />
      </div>
    </Dialog>
  );
}

/** A service's own creation form (a composer, an uploader) in the same frame. */
export function CreateDialog({
  view,
  parent,
  parentLabel,
  onSave,
  onClose,
}: {
  view: ServiceView;
  parent: string;
  parentLabel: string;
  onSave: (id: string, body: Blob | string) => Promise<Result<ResourceEntry>>;
  onClose: () => void;
}) {
  const t = useTranslations('settings.platform.system.data.dialogs');
  const text = useText();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const submit = async (id: string, body: Blob | string) => {
    setBusy(true);
    setFailure(null);
    const result = await onSave(id, body);
    setBusy(false);
    if (!result.ok) setFailure(result);
    return result.ok;
  };
  return (
    <Dialog
      title={view.createLabel ? text(view.createLabel) : t('newTitle', { one: text(view.noun.one) })}
      description={parent ? t('inParent', { parent: parentLabel }) : text(view.label)}
      icon={<Plus size={18} />}
      size="lg"
      onClose={onClose}
    >
      {view.create?.({ parent, busy, submit, close: onClose })}
      <ErrorLine failure={failure} />
    </Dialog>
  );
}
