'use client';

import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import type { OfficeKind } from './office-kinds';

/**
 * A save was refused because someone else saved first (#1301). The draft stays on screen, unsaved,
 * until the person picks one version: nothing is merged and nothing is dropped on its own.
 */
export function OfficeConflictNotice({
  noun,
  busy,
  onLoadLatest,
  onKeepMine,
}: Pick<OfficeKind, 'noun'> & {
  busy: boolean;
  onLoadLatest: () => void;
  onKeepMine: () => void;
}) {
  const t = useTranslations('documents.office.conflict');
  return (
    <Notice
      tone="warning"
      className="items-center border-x-0 border-t-0 px-4 text-xs"
      action={
        <div className="flex items-center gap-2 py-1">
          <Button size="sm" variant="secondary" disabled={busy} onClick={onLoadLatest} data-action="load-latest">
            {t('loadLatest')}
          </Button>
          <Button size="sm" variant="secondary" disabled={busy} onClick={onKeepMine} data-action="keep-mine">
            {t('keepMine')}
          </Button>
        </div>
      }
    >
      {t('message', { noun })}
    </Notice>
  );
}
