'use client';

/**
 * The write dialogs of a workspace's Datasets (#1689): New table, Upload CSV, Delete table.
 * One host, mounted with the menu bar, opens what `useDatasetWrites` asks for (the File menu
 * or a CSV dropped on a namespace gallery). After a write: the list refreshes (the KPIs
 * follow), a toast says it, and the page moves (to the new table, or to the namespace after
 * a delete).
 */
import { useId, useMemo, useState, type ChangeEvent } from 'react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { datasetsErrorText, type DatasetsApi, type UploadMode } from '@/components/datasets/datasets-api';
import { datasetsApiFor, useDatasetsStore } from '@/stores/datasets';
import { useWorkspaceStore } from '@/stores/workspace';
import {
  deleteTableMessage,
  newTableProblems,
  uploadProblem,
  useDatasetWrites,
  type WriteDialog,
} from '../lib/dataset-writes';
import { datasetsNamespacePath, datasetsTablePath } from '../lib/datasets-route';

const TEMPLATE = 'id,name\n1,First row\n';

function message(error: unknown): Text {
  return datasetsErrorText(error, msg('common.somethingWentWrong'));
}

/** A CSV field: paste it, or pick a file (read into the field). */
function CsvField({
  value,
  onChange,
  error,
}: {
  value: string;
  onChange: (text: string, fileName?: string) => void;
  error?: Text | null;
}) {
  const t = useTranslations('datasets.writes');
  const text = useText();
  const id = useId();
  const pick = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (file) onChange(await file.text(), file.name);
    event.target.value = '';
  };
  return (
    <Field
      label="CSV"
      htmlFor={id}
      error={error ? text(error) : null}
      hint={t('csvHint')}
    >
      <Textarea
        id={id}
        rows={8}
        value={value}
        spellCheck={false}
        dir="ltr"
        className="font-mono text-xs"
        onChange={(e) => onChange(e.target.value)}
        data-testid="dataset-csv-text"
      />
      <label className="inline-flex cursor-pointer items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
        <input type="file" accept=".csv,text/csv" className="sr-only" onChange={pick} data-testid="dataset-csv-file" />
        {t('chooseFile')}
      </label>
    </Field>
  );
}

function NewTableDialog({
  dialog,
  api,
  onDone,
  onClose,
}: {
  dialog: Extract<WriteDialog, { kind: 'create' }>;
  api: DatasetsApi;
  onDone: (namespace: string, name: string) => void;
  onClose: () => void;
}) {
  const t = useTranslations('datasets.writes');
  const tc = useTranslations('common');
  const text = useText();
  const tables = useDatasetsStore((s) => s.datasets);
  const namespaces = useMemo(() => [...new Set(tables.map((t) => t.namespace))].sort(), [tables]);
  const [namespace, setNamespace] = useState(dialog.namespace);
  const [name, setName] = useState(dialog.name ?? '');
  const [csv, setCsv] = useState(dialog.csv ?? TEMPLATE);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const ids = { namespace: useId(), name: useId(), list: useId() };
  const problems = newTableProblems({ namespace, name, csv }, tables);
  const blocked = Object.keys(problems).length > 0;

  const submit = async () => {
    setTried(true);
    if (blocked || busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.create(namespace.trim(), name.trim(), csv);
      onDone(namespace.trim(), name.trim());
    } catch (err) {
      setError(message(err));
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={t('newTitle')}
      description={t('newDescription')}
      size="lg"
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!busy}
      data-testid="dataset-new-table-dialog"
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {tc('cancel')}
          </Button>
          <Button onClick={() => void submit()} disabled={busy || (tried && blocked)}>
            {busy ? <Spinner size={14} /> : null}
            {t('create')}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-2 gap-3">
        <Field label={t('namespace')} htmlFor={ids.namespace} error={tried && problems.namespace ? text(problems.namespace) : null}>
          <Input
            id={ids.namespace}
            list={ids.list}
            value={namespace}
            placeholder="sales"
            onChange={(e) => setNamespace(e.target.value)}
            data-autofocus={dialog.namespace ? undefined : true}
          />
          <datalist id={ids.list}>
            {namespaces.map((ns) => (
              <option key={ns} value={ns} />
            ))}
          </datalist>
        </Field>
        <Field label={tc('name')} htmlFor={ids.name} error={tried && problems.name ? text(problems.name) : null}>
          <Input
            id={ids.name}
            value={name}
            placeholder="orders"
            onChange={(e) => setName(e.target.value)}
            data-autofocus={dialog.namespace ? true : undefined}
          />
        </Field>
      </div>
      <CsvField
        value={csv}
        error={tried ? problems.csv : null}
        onChange={(text, fileName) => {
          setCsv(text);
          const base = fileName?.replace(/\.csv$/i, '');
          if (base && !name.trim()) setName(base);
        }}
      />
      {error ? <Notice tone="error">{text(error)}</Notice> : null}
    </Dialog>
  );
}

function UploadCsvDialog({
  dialog,
  api,
  onDone,
  onClose,
}: {
  dialog: Extract<WriteDialog, { kind: 'upload' }>;
  api: DatasetsApi;
  onDone: (mode: UploadMode) => void;
  onClose: () => void;
}) {
  const t = useTranslations('datasets.writes');
  const tc = useTranslations('common');
  const text = useText();
  const [csv, setCsv] = useState(dialog.csv ?? '');
  const [mode, setMode] = useState<UploadMode>('append');
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const modeId = useId();
  const problem = uploadProblem(csv);

  const submit = async () => {
    setTried(true);
    if (problem || busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.upload(dialog.namespace, dialog.name, csv, mode);
      onDone(mode);
    } catch (err) {
      setError(message(err));
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={t('uploadTitle', { name: dialog.name })}
      description={t('uploadDescription')}
      size="lg"
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!busy}
      data-testid="dataset-upload-dialog"
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {tc('cancel')}
          </Button>
          <Button
            variant={mode === 'replace' ? 'destructive' : 'primary'}
            onClick={() => void submit()}
            disabled={busy || (tried && problem !== null)}
          >
            {busy ? <Spinner size={14} /> : null}
            {mode === 'replace' ? t('replaceRows') : t('addRows')}
          </Button>
        </>
      }
    >
      <Field label={t('existingRows')} htmlFor={modeId}>
        <Select id={modeId} value={mode} onChange={(e) => setMode(e.target.value as UploadMode)}>
          <option value="append">{t('modeAppend')}</option>
          <option value="replace">{t('modeReplace')}</option>
        </Select>
      </Field>
      <CsvField value={csv} error={tried ? problem : null} onChange={(text) => setCsv(text)} />
      {error ? <Notice tone="error">{text(error)}</Notice> : null}
    </Dialog>
  );
}

function DeleteTableDialog({
  dialog,
  api,
  onDone,
  onClose,
}: {
  dialog: Extract<WriteDialog, { kind: 'delete' }>;
  api: DatasetsApi;
  onDone: () => void;
  onClose: () => void;
}) {
  const rows = useDatasetsStore(
    (s) => s.datasets.find((t) => t.namespace === dialog.namespace && t.name === dialog.name)?.rows,
  );
  const t = useTranslations('datasets.writes');
  const text = useText();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.drop(dialog.namespace, dialog.name);
      onDone();
    } catch (err) {
      setError(message(err));
      setBusy(false);
    }
  };
  return (
    <ConfirmDialog
      open
      title={t('deleteTitle')}
      description={text(deleteTableMessage(dialog.name, rows))}
      confirmLabel={t('deleteTitle')}
      busy={busy}
      error={error ? text(error) : null}
      onConfirm={() => void confirm()}
      onCancel={busy ? () => undefined : onClose}
    />
  );
}

/** Opens the dialog `useDatasetWrites` holds, for the current workspace. */
export function DatasetWriteDialogs() {
  const router = useRouter();
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const fetchDatasets = useDatasetsStore((s) => s.fetchDatasets);
  const dialog = useDatasetWrites((s) => s.dialog);
  const close = useDatasetWrites((s) => s.close);
  const bump = useDatasetWrites((s) => s.bump);
  const api = useMemo(() => (workspaceId ? datasetsApiFor(workspaceId) : null), [workspaceId]);

  if (!dialog || !api) return null;
  const done = () => {
    close();
    void fetchDatasets(workspaceId);
  };

  if (dialog.kind === 'create') {
    return (
      <NewTableDialog
        dialog={dialog}
        api={api}
        onClose={close}
        onDone={(namespace, name) => {
          done();
          toast.success(msg('datasets.writes.created'), `${namespace}.${name}`);
          router.push(datasetsTablePath(workspaceId, namespace, name));
        }}
      />
    );
  }
  if (dialog.kind === 'upload') {
    return (
      <UploadCsvDialog
        dialog={dialog}
        api={api}
        onClose={close}
        onDone={(mode) => {
          done();
          bump();
          toast.success(msg(mode === 'replace' ? 'datasets.writes.replaced' : 'datasets.writes.added'), `${dialog.namespace}.${dialog.name}`);
        }}
      />
    );
  }
  return (
    <DeleteTableDialog
      dialog={dialog}
      api={api}
      onClose={close}
      onDone={() => {
        done();
        toast.success(msg('datasets.writes.deleted'), `${dialog.namespace}.${dialog.name}`);
        router.push(datasetsNamespacePath(workspaceId, dialog.namespace));
      }}
    />
  );
}
