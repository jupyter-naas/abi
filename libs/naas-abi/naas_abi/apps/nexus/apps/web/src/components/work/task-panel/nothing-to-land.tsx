'use client';

/**
 * At the top of the task page, on each tab: a task that finished with nothing to land, as its
 * project names no repository. A read that fails says nothing here: the Changes tab says it.
 */
import { useTranslations } from 'next-intl';
import { Notice } from '@/components/ui/notice';
import { nothingToLand } from '@/lib/work/landing';
import type { TaskLandingState } from '@/lib/work/types';

export function NothingToLand({ state }: { state: TaskLandingState | null }) {
  const t = useTranslations('work.landing');
  if (!nothingToLand(state?.landing)) return null;
  return (
    <div data-testid="work-nothing-to-land">
      <Notice tone="warning">{t('nothingToLand')}</Notice>
    </div>
  );
}
