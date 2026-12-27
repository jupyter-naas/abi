'use client';

/**
 * The task's files: download, add (25 MB a file, 100 MB a task, checked before a byte is sent)
 * and remove. A file downloads through the API with the sign-in, never as a bare link.
 */
import { useRef, useState } from 'react';
import { Download, Paperclip, Trash2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { authFetch } from '@/stores/auth';
import { timeAgo } from '@/lib/notifications/inbox-model';
import { errorFromBody, errorMessage } from '@/lib/work/api';
import { fileRefusal, formatSize, MAX_FILE_BYTES } from '@/lib/work/task-panel';
import { may, type TaskFile } from '@/lib/work/types';
import type { PanelState } from './panel-state';

/** Fetch with the sign-in: `authFetch` by default (tests give another). */
export type DownloadFetch = (url: string) => Promise<Response>;

async function download(fetchFn: DownloadFetch, url: string, name: string): Promise<void> {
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

export function TaskFiles({ panel, fetchFile = authFetch }: { panel: PanelState; fetchFile?: DownloadFetch }) {
  const t = useTranslations('work.files');
  const tCommon = useTranslations('common');
  const { api, task, detail, allowed } = panel;
  const input = useRef<HTMLInputElement>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [uploading, setUploading] = useState<string | null>(null);
  const [removing, setRemoving] = useState<TaskFile | null>(null);
  const [busy, setBusy] = useState(false);
  const files = detail.files;
  const held = files.reduce((sum, file) => sum + file.size, 0);
  const canAdd = may(allowed, 'AddFile');

  const add = async (picked: File[]) => {
    if (picked.length === 0) return;
    // Before the upload: a file the service refuses is never sent.
    const refused = fileRefusal(picked, held);
    setRefusal(refused);
    if (refused) return;
    try {
      for (const file of picked) {
        setUploading(file.name);
        await api.addFile(task.id, file.name, file, file.type);
      }
      panel.done();
    } catch (error) {
      panel.report(error, t('notAdded'));
      panel.reload();
    } finally {
      setUploading(null);
    }
  };

  const remove = async () => {
    if (!removing) return;
    setBusy(true);
    try {
      await api.removeFile(task.id, removing.id);
      setRemoving(null);
      panel.done();
    } catch (error) {
      setRemoving(null);
      panel.report(error, t('notRemoved'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="work-panel-section" aria-labelledby="work-panel-files">
      <h2 id="work-panel-files" className="work-panel-section-title">
        {tCommon('files')}{' '} {files.length > 0 && <span className="work-panel-count">{files.length}</span>}
      </h2>
      {files.length === 0 ? (
        <p className="work-panel-none">{t('none')}</p>
      ) : (
        <ul className="work-panel-rows" aria-label={tCommon('files')}>
          {files.map((file) => (
            <li key={file.id} className="work-panel-file" data-testid="work-file">
              <button
                type="button"
                className="work-panel-file-name"
                title={t('download', { name: file.name })}
                onClick={() =>
                  void download(fetchFile, api.filePath(task.id, file.id), file.name).catch((error: unknown) =>
                    toast({ tone: 'error', title: t('notDownloaded'), detail: errorMessage(error) }),
                  )
                }
              >
                <Download size={12} aria-hidden="true" />
                <span>{file.name}</span>
              </button>
              <span className="work-panel-row-meta">
                {formatSize(file.size)} · {timeAgo(file.added_at)}
              </span>
              {canAdd && (
                <Button
                  size="icon"
                  variant="destructive-ghost"
                  aria-label={t('remove', { name: file.name })}
                  onClick={() => setRemoving(file)}
                >
                  <Trash2 size={14} aria-hidden="true" />
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {refusal && (
        <Notice tone="error" className="work-panel-notice">
          {refusal}
        </Notice>
      )}
      {canAdd && (
        <div className="work-panel-actions">
          <input
            ref={input}
            type="file"
            multiple
            hidden
            data-testid="work-file-input"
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
          <span className="work-panel-hint">{t('upTo', { max: formatSize(MAX_FILE_BYTES) })}</span>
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
    </section>
  );
}
