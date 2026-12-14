'use client';

import { useState } from 'react';
import { Folder } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import {
  calculateFolderSize,
  folderDetailsView,
  folderStatsCache,
  type FolderStatsCache,
  type StatsContext,
} from '../lib/folder-stats';
import { useFolderStatsEntry } from './folder-size';

function countedAt(iso: string | undefined): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

/**
 * A folder's details (#1786 S3): its location, size and file count. The size comes
 * from the rows' answers when they have it; "Calculate size" asks the folder alone
 * while it is unknown, failed, or was cut short at the API's limit.
 */
export function FolderDetailsDialog({
  folder,
  context,
  onClose,
  cache = folderStatsCache,
}: {
  folder: { name: string; path: string };
  context: StatsContext;
  onClose: () => void;
  cache?: FolderStatsCache;
}) {
  const entry = useFolderStatsEntry(context, folder.path, cache);
  const [busy, setBusy] = useState(false);
  const view = folderDetailsView(entry);
  const at = countedAt(entry?.stats?.computed_at);

  const calculate = async () => {
    setBusy(true);
    try {
      await calculateFolderSize(folder.path, context, { cache, refresh: view.refresh });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={folder.name || 'Folder'}
      description="Folder details"
      icon={<Folder size={18} />}
      onClose={onClose}
      data-testid="folder-details-dialog"
      footer={
        <>
          {view.action ? (
            <Button
              variant="secondary"
              disabled={busy}
              onClick={() => void calculate()}
              data-testid="folder-details-calculate"
            >
              {busy ? <Spinner size={14} /> : null}
              {view.action}
            </Button>
          ) : null}
          <Button variant="primary" onClick={onClose}>
            Close
          </Button>
        </>
      }
    >
      <dl className="files-folder-details">
        <dt>Location</dt>
        <dd title={folder.path}>{folder.path || '/'}</dd>
        <dt>Size</dt>
        <dd data-testid="folder-details-size">{busy && !entry ? 'Calculating…' : view.size}</dd>
        <dt>Files</dt>
        <dd data-testid="folder-details-files">{view.files}</dd>
        {at ? (
          <>
            <dt>Counted</dt>
            <dd>at {at}</dd>
          </>
        ) : null}
      </dl>
      {view.error ? (
        <Notice tone="error" className="mt-3">
          {view.error}
        </Notice>
      ) : null}
    </Dialog>
  );
}
