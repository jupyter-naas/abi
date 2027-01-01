'use client';

/**
 * The schedule's files (each run's task gets a copy) and its hand over (it, and the tasks of
 * its next runs, go to another person who works on its project).
 *
 * Files: everyone who reads the schedule downloads them (through the API, with the sign-in);
 * who may change it (`UpdateSchedule`) adds (25 MB a file, 100 MB a schedule, checked before a
 * byte is sent) and removes them. The tasks made already keep their copy.
 *
 * Hand over: the workspace's members (`GET /api/workspaces/<id>/members`, an admin's read), by
 * their IAM principal, which is what a schedule's owner is. A person who does not work on the
 * project is refused by the API (422): its words show.
 */
import { useEffect, useId, useRef, useState } from 'react';
import { Download, Paperclip, Trash2, UserRound } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Select } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import type { WorkspaceWork } from '@/components/work/workspace-work';
import { authFetch } from '@/stores/auth';
import { timeAgo } from '@/lib/notifications/inbox-model';
import { errorFromBody, errorMessage, isWorkError } from '@/lib/work/api';
import { scheduleFileRefusal } from '@/lib/work/schedules';
import { formatSize, MAX_FILE_BYTES } from '@/lib/work/task-panel';
import { may, type Schedule, type ScheduleFile } from '@/lib/work/types';

/** Fetch with the sign-in: `authFetch` by default (tests give another). */
export type SignedFetch = (url: string, init?: RequestInit) => Promise<Response>;

async function download(fetchFn: SignedFetch, url: string, name: string): Promise<void> {
  const res = await fetchFn(url);
  if (!res.ok) throw errorFromBody(res.status, await res.json().catch(() => null));
  const blob = await res.blob();
  const href = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = href;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}

/** The words for a refused schedule write that is not a form's. */
export function scheduleActionError(error: unknown): string {
  if (isWorkError(error, 'forbidden')) return translate(msg('work.schedules.dialogs.forbidden'));
  if (isWorkError(error, 'not_found')) return translate(msg('work.schedules.dialogs.gone'));
  if (isWorkError(error, 'conflict')) return translate(msg('work.schedules.dialogs.conflict'));
  return errorMessage(error);
}

/**
 * The files of a schedule: each downloads; who may change it adds and removes them, at once (the
 * dialog, and the form of a schedule that exists).
 */
export function ScheduleFiles({
  shared,
  schedule,
  onChanged,
  onBusy,
  fetchFile = authFetch,
}: {
  shared: WorkspaceWork;
  schedule: Schedule;
  /** The schedule read again after a file was added or removed. */
  onChanged: (schedule: Schedule) => void;
  /** A file is on its way, or none is any more. */
  onBusy?: (busy: boolean) => void;
  fetchFile?: SignedFetch;
}) {
  const t = useTranslations('work.schedules.dialogs');
  const tCommon = useTranslations('common');
  const tForm = useTranslations('work.schedules.form');
  const input = useRef<HTMLInputElement>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [uploading, setUploading] = useState<string | null>(null);
  const [removing, setRemoving] = useState<ScheduleFile | null>(null);
  const [busy, setBusy] = useState(false);
  const canChange = may(schedule.allowed, 'UpdateSchedule');
  const files = schedule.files;
  const held = files.reduce((sum, file) => sum + file.size, 0);

  const readAgain = async () => {
    try {
      onChanged(await shared.api.schedule(schedule.id));
    } catch {
      // The change stream reads it again.
    }
  };

  const add = async (picked: File[]) => {
    if (picked.length === 0) return;
    const refused = scheduleFileRefusal(picked, held);
    setRefusal(refused);
    if (refused) return;
    onBusy?.(true);
    let added = 0;
    try {
      for (const file of picked) {
        setUploading(file.name);
        await shared.api.addScheduleFile(schedule.id, file.name, file, file.type);
        added += 1;
      }
    } catch (error) {
      // The files after the one that failed are not sent: each that is not there is named.
      const missing = picked.slice(added).map((file) => file.name);
      const title = tForm('filesNotAdded', { title: schedule.title, count: missing.length });
      const detail = `${missing.join(', ')}. ${isWorkError(error, 'too_large') ? error.message : scheduleActionError(error)}`;
      if (alive.current) setRefusal(`${title}: ${detail}`);
      else toast.error(title, detail); // The person left the page meanwhile.
    } finally {
      setUploading(null);
      await readAgain();
      onBusy?.(false);
    }
  };

  const remove = async () => {
    if (!removing) return;
    setBusy(true);
    onBusy?.(true);
    try {
      await shared.api.removeScheduleFile(schedule.id, removing.id);
    } catch (error) {
      setRefusal(scheduleActionError(error));
    } finally {
      setBusy(false);
      setRemoving(null);
      await readAgain();
      onBusy?.(false);
    }
  };

  return (
    <div>
      {files.length === 0 ? (
        <p className="work-schedule-none">{t('noFile')}</p>
      ) : (
        <ul className="work-schedule-files" aria-label={tCommon('files')}>
          {files.map((file) => (
            <li key={file.id} className="work-schedule-file" data-testid="work-schedule-file">
              <button
                type="button"
                className="work-schedule-file-name touch-target"
                title={t('download', { name: file.name })}
                onClick={() =>
                  void download(fetchFile, shared.api.scheduleFilePath(schedule.id, file.id), file.name).catch(
                    (error: unknown) => toast.error(t('notDownloaded'), errorMessage(error)),
                  )
                }
              >
                <Download size={12} aria-hidden="true" />
                <span>{file.name}</span>
              </button>
              <span className="work-schedule-meta">
                {formatSize(file.size)} · {timeAgo(file.added_at)}
              </span>
              {canChange && (
                <Button
                  size="icon"
                  variant="destructive-ghost"
                  aria-label={t('remove', { name: file.name })}
                  onClick={() => setRemoving(file)}
                  data-testid="work-schedule-file-remove"
                >
                  <Trash2 size={14} aria-hidden="true" />
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {refusal && (
        <Notice tone="error" className="work-schedule-notice">
          <span data-testid="work-schedule-files-problem">{refusal}</span>
        </Notice>
      )}
      {canChange && (
        <div className="work-schedule-files-add">
          <input
            ref={input}
            type="file"
            multiple
            hidden
            data-testid="work-schedule-file-input"
            onChange={(event) => {
              const picked = Array.from(event.target.files ?? []);
              event.target.value = '';
              void add(picked);
            }}
          />
          <Button size="sm" variant="secondary" disabled={uploading !== null} onClick={() => input.current?.click()}>
            {uploading ? <Spinner size={12} /> : <Paperclip size={12} aria-hidden="true" />}
            {uploading ? t('adding', { name: uploading }) : t('add')}
          </Button>
          <span className="work-schedule-meta">{t('upTo', { max: formatSize(MAX_FILE_BYTES) })}</span>
        </div>
      )}
      <ConfirmDialog
        open={removing !== null}
        title={t('removeTitle')}
        description={removing ? t('removeDetail', { name: removing.name }) : undefined}
        confirmLabel={tCommon('remove')}
        busy={busy}
        onConfirm={() => void remove()}
        onCancel={() => setRemoving(null)}
      />
    </div>
  );
}

export function ScheduleFilesDialog({
  onClose,
  ...files
}: Omit<Parameters<typeof ScheduleFiles>[0], 'onBusy'> & { onClose: () => void }) {
  const t = useTranslations('work.schedules.dialogs');
  const tCommon = useTranslations('common');
  const [busy, setBusy] = useState(false);
  return (
    <Dialog
      title={t('filesOf', { title: files.schedule.title })}
      description={t('filesHint')}
      icon={<Paperclip size={18} aria-hidden="true" />}
      onClose={onClose}
      dismissible={!busy}
      size="md"
      data-testid="work-schedule-files"
      footer={
        <Button variant="secondary" onClick={onClose} disabled={busy}>
          {tCommon('close')}
        </Button>
      }
    >
      <ScheduleFiles {...files} onBusy={setBusy} />
    </Dialog>
  );
}

/** A member the schedule can go to: their IAM principal, their Nexus id, and their name. */
export interface Candidate {
  principalId: string;
  /** A person of the first sign-in has another id here (`user-…`), and a schedule that they made names them by it. */
  userId: string | null;
  label: string;
}

/** The members of `GET /api/workspaces/<id>/members` a schedule can go to: not the viewers, by name. */
export function candidatesOf(rows: unknown): Candidate[] {
  const items = Array.isArray(rows) ? rows : [];
  const found = new Map<string, Candidate>();
  for (const row of items) {
    if (!row || typeof row !== 'object') continue;
    const m = row as Record<string, unknown>;
    const principalId = typeof m.principal_id === 'string' && m.principal_id ? m.principal_id : null;
    if (!principalId || m.level === 'viewer') continue;
    const label = (typeof m.name === 'string' && m.name) || (typeof m.email === 'string' && m.email) || principalId;
    found.set(principalId, { principalId, userId: typeof m.user_id === 'string' && m.user_id ? m.user_id : null, label });
  }
  return [...found.values()].sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }));
}

export function HandOverDialog({
  shared,
  schedule,
  onSaved,
  onClose,
  fetchMembers = authFetch,
}: {
  shared: WorkspaceWork;
  schedule: Schedule;
  onSaved: (schedule: Schedule) => void;
  onClose: () => void;
  fetchMembers?: SignedFetch;
}) {
  const t = useTranslations('work.schedules.dialogs');
  const tCommon = useTranslations('common');
  const selectId = useId();
  const [candidates, setCandidates] = useState<Candidate[] | null>(null);
  const [readError, setReadError] = useState<string | null>(null);
  const [owner, setOwner] = useState('');
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchMembers(`/api/workspaces/${encodeURIComponent(shared.workspaceId)}/members?roles=false`, { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) throw errorFromBody(res.status, await res.json().catch(() => null));
        return res.json();
      })
      .then(
        (rows: unknown) => {
          if (controller.signal.aborted) return;
          setCandidates(candidatesOf(rows).filter((c) => c.principalId !== schedule.owner_id && c.userId !== schedule.owner_id));
        },
        (error: unknown) => {
          if (!controller.signal.aborted) setReadError(t('membersNotRead', { error: errorMessage(error) }));
        },
      );
    return () => controller.abort();
  }, [fetchMembers, shared.workspaceId, schedule.owner_id]);

  const submit = async () => {
    if (!owner || saving) return;
    setSaving(true);
    setProblem(null);
    try {
      const saved = await shared.api.handOverSchedule(schedule.id, owner);
      onSaved(saved);
      toast.success(t('handedOver'), saved.title);
      onClose();
    } catch (error) {
      setProblem(isWorkError(error, 'invalid') ? error.message : scheduleActionError(error));
      setSaving(false);
    }
  };

  return (
    <Dialog
      title={t('handOverTitle')}
      description={t('handOverDetail')}
      icon={<UserRound size={18} aria-hidden="true" />}
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!saving}
      size="sm"
      data-testid="work-schedule-hand-over"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            {tCommon('cancel')}
          </Button>
          <Button onClick={() => void submit()} disabled={!owner || saving} data-testid="work-schedule-hand-over-save">
            {t('handOver')}
          </Button>
        </>
      }
    >
      {readError && <Notice tone="error">{readError}</Notice>}
      {!readError && candidates === null && <Spinner size={14} />}
      {candidates !== null && (
        <Field label={t('newOwner')} htmlFor={selectId} error={problem}>
          <Select
            id={selectId}
            value={owner}
            onChange={(event) => {
              setOwner(event.target.value);
              setProblem(null);
            }}
            data-testid="work-schedule-owner"
          >
            <option value="">{t('choosePerson')}</option>
            {candidates.map((c) => (
              <option key={c.principalId} value={c.principalId}>
                {c.label}
              </option>
            ))}
          </Select>
        </Field>
      )}
    </Dialog>
  );
}
