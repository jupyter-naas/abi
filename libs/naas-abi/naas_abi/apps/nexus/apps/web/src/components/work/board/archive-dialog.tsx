'use client';

/**
 * The board's question before Archive: the task leaves the board. It also says when the only copy
 * of a task's work goes with it (`lib/work/only-copy.ts`), read as the dialog opens: Archive waits
 * for that read.
 */
import { useTranslations } from 'next-intl';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { useOnlyCopies } from '@/components/work/use-only-copies';
import type { WorkApi } from '@/lib/work/api';
import { onlyCopyLines } from '@/lib/work/only-copy';
import type { Task } from '@/lib/work/types';

export function ArchiveDialog({
  api,
  task,
  busy,
  onConfirm,
  onCancel,
}: {
  api: WorkApi | null;
  /** The task to archive; null: the dialog is closed. */
  task: Pick<Task, 'id' | 'title' | 'subtask_ids'> | null;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const t = useTranslations('work.board');
  const tCommon = useTranslations('common');
  const copies = useOnlyCopies(api, task);
  return (
    <ConfirmDialog
      open={task !== null}
      title={task ? t('archiveTitle', { id: task.id }) : tCommon('archive')}
      description={task ? [t('archiveDetail', { title: task.title }), ...onlyCopyLines(copies)].join('\n') : undefined}
      confirmLabel={tCommon('archive')}
      destructive={copies !== null && (copies.own || copies.subtasks > 0)}
      busy={busy || copies === null}
      onConfirm={onConfirm}
      onCancel={onCancel}
    />
  );
}
