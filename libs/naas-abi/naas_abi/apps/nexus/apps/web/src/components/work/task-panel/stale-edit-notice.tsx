'use client';

/**
 * What an editor says when its save was refused as stale: someone saved the field after the
 * edit started. Nothing was saved and the draft stays. The stored text shows, and two choices:
 * keep mine (save it over theirs) or take theirs (drop the draft).
 */
import { AlertTriangle } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { timeAgo } from '@/lib/notifications/inbox-model';
import { authorLabel, historyInOrder } from '@/lib/work/task-panel';
import type { TaskEvent, WorkflowDefinition } from '@/lib/work/types';
import type { TextField } from '@/lib/work/text-edit';
import type { StaleEdit } from './use-text-edit';
import { Markdown } from './markdown';

/** The newest edit of `field` in the history: who saved it, and when. */
export function lastEditOf(history: readonly TaskEvent[], field: TextField): TaskEvent | null {
  return historyInOrder(history).find((event) => event.kind === 'edited' && event.field === field) ?? null;
}

export function StaleEditNotice({
  field,
  stale,
  definition,
  saving,
  onKeepMine,
  onTakeTheirs,
}: {
  field: TextField;
  /** The refusal, and the task's read after it: its history says who saved the field. */
  stale: StaleEdit;
  definition: WorkflowDefinition | null | undefined;
  saving: boolean;
  onKeepMine: () => void;
  onTakeTheirs: () => void;
}) {
  const t = useTranslations('work.stale');
  const edit = lastEditOf(stale.read.history, field);
  const who = edit ? authorLabel(edit, definition) : t('someone');
  const when = edit ? ` ${timeAgo(edit.at)}` : '';
  const theirs = stale.stored[field];
  return (
    <Notice tone="warning" icon={<AlertTriangle size={14} aria-hidden="true" />} className="work-panel-stale">
      <p>
        {t.rich('changed', { who, field, when, b: (chunks) => <strong>{chunks}</strong> })}
      </p>
      <div className="work-panel-stale-theirs" data-testid="work-stale-theirs">
        <p className="work-panel-stale-label">{t('saved', { field })}</p>
        {field === 'description' ? (
          theirs ? <Markdown text={theirs} /> : <p className="work-panel-none">{t('noDescription')}</p>
        ) : (
          <p>{theirs}</p>
        )}
      </div>
      <div className="work-panel-stale-actions">
        <Button size="sm" variant="secondary" disabled={saving} onClick={onKeepMine} data-testid="work-stale-keep">
          {t('keepMine')}
        </Button>
        <Button size="sm" variant="ghost" disabled={saving} onClick={onTakeTheirs} data-testid="work-stale-take">
          {t('takeTheirs')}
        </Button>
      </div>
    </Notice>
  );
}
