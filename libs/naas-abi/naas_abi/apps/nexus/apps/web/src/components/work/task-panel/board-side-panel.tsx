'use client';

/**
 * The board's side panel: the task named by the board's query (`?task=<n>`), beside the board.
 * Closing it takes `task` out of the URL; another task replaces it there. The focus goes into it when
 * it opens, and back to the task's card when it closes. On a phone it covers the board (the task at
 * full screen), and Esc or its back button goes back to the board.
 */
import { useCallback, useEffect, useRef } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { replaceQuery } from '@/lib/router-navigation';
import { boardQueryString, parseBoardQuery, type TaskMap } from '@/lib/work/board-model';
import type { TaskState } from '@/lib/work/types';
import { SideSheet } from '@/components/ui/side-sheet';
import { TaskPanel } from './task-panel';

export function BoardSidePanel({
  order,
  tasks,
  states,
}: {
  order: readonly number[];
  tasks?: TaskMap | null;
  states?: ReadonlyMap<number, TaskState> | null;
}) {
  const t = useTranslations('work.task');
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const query = parseBoardQuery(params?.toString() ?? '');
  const go = useCallback(
    (task: number | null) => {
      const text = boardQueryString({ ...parseBoardQuery(params?.toString() ?? ''), task, newTask: false });
      replaceQuery(router, `${pathname}${text ? `?${text}` : ''}`);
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
  // Into the sheet when it opens; not when another task replaces the one in it (`j`, `k`, `[`, `]`).
  const sheet = useRef<HTMLElement>(null);
  const open = query.task !== null;
  useEffect(() => {
    if (open) sheet.current?.focus({ preventScroll: true });
  }, [open]);
  if (query.task === null) return null;
  return (
    <SideSheet ref={sheet} label={t('taskNumber', { id: query.task })} testId="work-side-sheet">
      <TaskPanel key={query.task} taskId={query.task} size="side" order={order} tasks={tasks} states={states} onClose={close} onOpen={go} />
    </SideSheet>
  );
}
