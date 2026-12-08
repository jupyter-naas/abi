'use client';

/**
 * One task's panel read (`GET /tasks/{id}`: the task with the caller's `allowed`, its notes,
 * files, links, history and runs), kept up to date: a change of the workspace's stream that
 * names the task (or its whole project) reads it again, and so does each `sync`. An older
 * read never replaces a newer one. The drafts being written live in the panel's parts, so a
 * read never drops them.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useWorkEvents } from '@/components/work/workspace-work';
import { errorMessage, isWorkError, type WorkApi } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import type { BoardChange, TaskDetail } from '@/lib/work/types';

/** Changes that come within this time share one read. */
export const TASK_READ_DELAY_MS = 150;

/**
 * Whether a change asks the panel to read its task again: the change names the task, or says
 * that its whole project changed (`all`).
 */
export function taskChangeReads(change: BoardChange, taskId: number, projectId: number | null): boolean {
  const what = readsOf(change);
  return what.tasks.has(taskId) || (projectId !== null && what.project === projectId);
}

export interface TaskDetailState {
  detail: TaskDetail | null;
  /** The read's failure; `gone`: no such task, or the caller may not see it. */
  error: { text: string; gone: boolean } | null;
  /** Read it again now. */
  reload: () => void;
}

export function useTaskDetail(api: WorkApi | null, taskId: number | null): TaskDetailState {
  const [detail, setDetail] = useState<TaskDetail | null>(null);
  const [error, setError] = useState<{ text: string; gone: boolean } | null>(null);
  const [reads, setReads] = useState(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const reload = useCallback(() => setReads((n) => n + 1), []);
  const readSoon = useCallback(() => {
    if (timer.current) return;
    timer.current = setTimeout(() => {
      timer.current = null;
      reload();
    }, TASK_READ_DELAY_MS);
  }, [reload]);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  useEffect(() => {
    setDetail(null);
    setError(null);
  }, [taskId]);

  useEffect(() => {
    if (!api || taskId === null) return;
    const controller = new AbortController();
    api.task(taskId, controller.signal).then(
      (read) => {
        if (controller.signal.aborted) return;
        setDetail((kept) => (kept && kept.task.id === read.task.id && kept.task.version > read.task.version ? kept : read));
        setError(null);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        const gone = isWorkError(err, 'not_found') || isWorkError(err, 'forbidden');
        setError({ text: errorMessage(err), gone });
      },
    );
    return () => controller.abort();
  }, [api, taskId, reads]);

  const projectId = detail?.task.project_id ?? null;
  useWorkEvents((event) => {
    if (event.type === 'sync') return reload();
    if (taskId !== null && taskChangeReads(event.change, taskId, projectId)) readSoon();
  });

  return { detail, error, reload };
}
