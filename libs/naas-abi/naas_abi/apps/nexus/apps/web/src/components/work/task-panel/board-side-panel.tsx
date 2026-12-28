'use client';

/**
 * The board's side panel: the task named by the board's query (`?task=<n>`), beside the board.
 * Closing it takes `task` out of the URL; another task replaces it there. On a phone it covers
 * the board (the task at full screen), and Esc or its close button goes back to the board.
 */
import { useCallback } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { boardQueryString, parseBoardQuery, type TaskMap } from '@/lib/work/board-model';
import { TaskPanel } from './task-panel';

export function BoardSidePanel({ order, tasks }: { order: readonly number[]; tasks?: TaskMap | null }) {
  const t = useTranslations('work.task');
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const query = parseBoardQuery(params?.toString() ?? '');
  const go = useCallback(
    (task: number | null) => {
      const text = boardQueryString({ ...parseBoardQuery(params?.toString() ?? ''), task, newTask: false });
      router.replace(`${pathname}${text ? `?${text}` : ''}`, { scroll: false });
    },
    [params, pathname, router],
  );
  const close = useCallback(() => {
    const id = query.task;
    go(null);
    // The focus goes back to the task's card or row, if the board shows it.
    if (id !== null) {
      requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-task-id="${id}"]`)?.focus());
    }
  }, [go, query.task]);
  if (query.task === null) return null;
  return (
    <aside className="work-board-aside" aria-label={t('taskNumber', { id: query.task })}>
      <TaskPanel key={query.task} taskId={query.task} size="side" order={order} tasks={tasks} onClose={close} onOpen={go} />
    </aside>
  );
}
