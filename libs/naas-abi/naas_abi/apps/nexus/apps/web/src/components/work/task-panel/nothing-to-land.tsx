'use client';

/**
 * At the top of the task page, on each tab: a task that finished with nothing to land, as its
 * project names no repository. The change stream keeps it up to date (`useLanding`). A read that
 * fails says nothing here: the Changes tab says it.
 */
import { useTranslations } from 'next-intl';
import { Notice } from '@/components/ui/notice';
import { nothingToLand } from '@/lib/work/landing';
import type { WorkApi } from '@/lib/work/api';
import type { Task } from '@/lib/work/types';
import { useLanding } from './use-changes';

export function NothingToLand({ api, task }: { api: WorkApi; task: Pick<Task, 'id' | 'project_id'> }) {
  const t = useTranslations('work.landing');
  const landing = useLanding(api, task.id, task.project_id);
  if (!nothingToLand(landing.value?.landing)) return null;
  return (
    <div data-testid="work-nothing-to-land">
      <Notice tone="warning" className="work-panel-notice">
        {t('nothingToLand')}
      </Notice>
    </div>
  );
}
