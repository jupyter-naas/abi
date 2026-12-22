'use client';

import { useState } from 'react';
import { Folder } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { parseDate, type Formatter } from '@/i18n/format';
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

function countedAt(format: Formatter, iso: string | undefined): string | null {
  const date = parseDate(iso);
  if (!date) return null;
  return format.dateTime(date, { hour: '2-digit', minute: '2-digit' });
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
  const t = useTranslations('files.folderDetails');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const at = countedAt(format, entry?.stats?.computed_at);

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
      title={folder.name || tc('folder')}
      description={t('title')}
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
              {t('calculate')}
            </Button>
          ) : null}
          <Button variant="primary" onClick={onClose}>
            {tc('close')}
          </Button>
        </>
      }
    >
      <dl className="files-folder-details">
        <dt>{t('location')}</dt>
        <dd title={folder.path}>{folder.path || '/'}</dd>
        <dt>{tc('size')}</dt>
        <dd data-testid="folder-details-size">{busy && !entry ? t('calculating') : text(view.size)}</dd>
        <dt>{tc('files')}</dt>
        <dd data-testid="folder-details-files">{text(view.files)}</dd>
        {at ? (
          <>
            <dt>{t('counted')}</dt>
            <dd>{t('countedAt', { time: at })}</dd>
          </>
        ) : null}
      </dl>
      {view.error ? (
        <Notice tone="error" className="mt-3">
          {text(view.error)}
        </Notice>
      ) : null}
    </Dialog>
  );
}
