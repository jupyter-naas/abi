'use client';

/**
 * The board's tasks, kept up to date: one read of `GET /board` (all the projects, or one),
 * then the workspace's changes (`useWorkEvents`).
 *
 * - A `sync` (each connect, each `reset`) reads the whole board again.
 * - A change that names a deleted task removes it at once; any other change of a task the
 *   board may show reads the board again (one read for the changes that come together).
 * - Each read merges by version (`replaceTasks`): an older copy never replaces a newer one.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useWorkEvents, type WorkspaceWork } from '@/components/work/workspace-work';
import { errorMessage } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import { removeTask, replaceTasks, type TaskMap } from '@/lib/work/board-model';

/** Changes that come within this time share one read. */
export const BOARD_READ_DELAY_MS = 250;

export interface BoardState {
  tasks: TaskMap;
  /** By project id, what the caller may do on its tasks. */
  allowed: Record<string, string[]>;
  /** True until the first read ends. */
  loading: boolean;
  error: string | null;
  /** Read the board again now. */
  reload: () => void;
}

const EMPTY: TaskMap = new Map();

export function useBoard(
  shared: WorkspaceWork | null,
  params: { projectId: number | null; archived: boolean },
): BoardState {
  const [tasks, setTasks] = useState<TaskMap>(EMPTY);
  const [allowed, setAllowed] = useState<Record<string, string[]>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reads, setReads] = useState(0);
  const current = useRef<TaskMap>(EMPTY);
  current.current = tasks;
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const workspaceId = shared?.workspaceId ?? null;
  const api = shared?.api ?? null;
  const { projectId, archived } = params;

  const reload = useCallback(() => setReads((n) => n + 1), []);
  const readSoon = useCallback(() => {
    if (timer.current) return;
    timer.current = setTimeout(() => {
      timer.current = null;
      reload();
    }, BOARD_READ_DELAY_MS);
  }, [reload]);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  // Another board: nothing of the last one stays.
  useEffect(() => {
    setTasks(EMPTY);
    setAllowed({});
    setLoading(true);
    setError(null);
  }, [workspaceId, projectId, archived]);

  useEffect(() => {
    if (!api || !workspaceId) return;
    const controller = new AbortController();
    const since = current.current;
    api.board(workspaceId, { projectId, archived }, controller.signal).then(
      (board) => {
        if (controller.signal.aborted) return;
        setTasks((map) => replaceTasks(map, board.tasks, since));
        setAllowed(board.allowed);
        setError(null);
        setLoading(false);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setError(errorMessage(err));
        setLoading(false);
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, projectId, archived, reads]);

  useWorkEvents((event) => {
    if (event.type === 'sync') {
      reload();
      return;
    }
    const { change } = event;
    if (change.workspace !== workspaceId) return;
    if (projectId !== null && change.project !== projectId) return;
    const what = readsOf(change);
    if (what.project !== null) {
      readSoon();
      return;
    }
    let other = false;
    for (const [id, task] of what.tasks) {
      if (task.deleted) setTasks((map) => removeTask(map, id, task.version));
      else other = true;
    }
    if (other) readSoon();
  });

  return { tasks, allowed, loading, error, reload };
}
