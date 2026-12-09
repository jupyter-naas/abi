'use client';

/**
 * The workspace's schedules, kept up to date: one read of `GET /workspaces/<id>/schedules`,
 * then the workspace's changes (`useWorkEvents`).
 *
 * - A `sync` (each connect, each `reset`) reads the list again.
 * - A change of the collection `schedules` reads that schedule again (`GET /schedules/<id>`),
 *   or removes it when the change says it is deleted (or its read is a 404).
 * - The tasks the list shows (each schedule's last run's task, its latest task) are read with
 *   the board's read of named tasks (`GET /board?task_id=`), and again when a change names one
 *   of them: the list shows whether that task is still open.
 * - Each read merges by version: an older copy never replaces a newer one.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useWorkEvents, type WorkspaceWork } from '@/components/work/workspace-work';
import { MAX_BOARD_TASK_IDS, errorMessage, isWorkError } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import { removeSchedule, shownTaskIds, upsertSchedule } from '@/lib/work/schedules';
import type { Schedule, Task } from '@/lib/work/types';

/** Changes that come within this time share one read of the tasks. */
export const TASK_READ_DELAY_MS = 250;

export interface SchedulesState {
  /** Null until the first read ends. */
  schedules: Schedule[] | null;
  /** The tasks the list shows, by id; a task the caller may not see is not in it. */
  tasks: ReadonlyMap<number, Task>;
  error: string | null;
  reload: () => void;
  /** A schedule a write gave back: it shows at once. */
  note: (schedule: Schedule) => void;
  /** A schedule a write deleted. */
  forget: (id: number) => void;
}

const NO_TASKS: ReadonlyMap<number, Task> = new Map();

export function useSchedules(shared: WorkspaceWork | null): SchedulesState {
  const api = shared?.api ?? null;
  const workspaceId = shared?.workspaceId ?? null;
  const [schedules, setSchedules] = useState<Schedule[] | null>(null);
  const [tasks, setTasks] = useState<ReadonlyMap<number, Task>>(NO_TASKS);
  const [error, setError] = useState<string | null>(null);
  const [reads, setReads] = useState(0);
  const current = useRef<Schedule[] | null>(null);
  current.current = schedules;
  const wantedTasks = useRef(new Set<number>());
  const taskTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      if (taskTimer.current) clearTimeout(taskTimer.current);
    };
  }, []);

  // Another workspace: nothing of the last one stays.
  useEffect(() => {
    setSchedules(null);
    setTasks(NO_TASKS);
    setError(null);
  }, [workspaceId]);

  const reload = useCallback(() => setReads((n) => n + 1), []);

  const readTasks = useCallback(
    async (ids: readonly number[]) => {
      if (!api || !workspaceId || ids.length === 0) return;
      const found = new Map<number, Task>();
      for (let start = 0; start < ids.length; start += MAX_BOARD_TASK_IDS) {
        const part = ids.slice(start, start + MAX_BOARD_TASK_IDS);
        try {
          const board = await api.board(workspaceId, { taskIds: part });
          for (const task of board.tasks) if (part.includes(task.id)) found.set(task.id, task);
        } catch {
          // The tasks are a hint: the list shows their numbers without their column.
          return;
        }
      }
      if (!alive.current) return;
      setTasks((kept) => {
        const next = new Map(kept);
        for (const id of ids) {
          const task = found.get(id);
          if (task) next.set(id, task);
          else next.delete(id);
        }
        return next;
      });
    },
    [api, workspaceId],
  );

  /** Read these tasks soon: the changes within `TASK_READ_DELAY_MS` share one read. */
  const readTasksSoon = useCallback(
    (ids: Iterable<number>) => {
      for (const id of ids) wantedTasks.current.add(id);
      if (taskTimer.current) return;
      taskTimer.current = setTimeout(() => {
        taskTimer.current = null;
        const wanted = [...wantedTasks.current];
        wantedTasks.current.clear();
        void readTasks(wanted);
      }, TASK_READ_DELAY_MS);
    },
    [readTasks],
  );

  useEffect(() => {
    if (!api || !workspaceId) return;
    const controller = new AbortController();
    api.schedules(workspaceId, controller.signal).then(
      (list) => {
        if (controller.signal.aborted) return;
        setSchedules(list.items);
        setError(null);
        void readTasks([...shownTaskIds(list.items)]);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setError(isWorkError(err, 'forbidden') ? 'You may not see the schedules of this workspace.' : errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, reads, readTasks]);

  const note = useCallback(
    (schedule: Schedule) => {
      if (schedule.workspace_id !== workspaceId) return;
      setSchedules((list) => upsertSchedule(list ?? [], schedule));
      readTasksSoon(shownTaskIds([schedule]));
    },
    [workspaceId, readTasksSoon],
  );

  const forget = useCallback((id: number) => {
    setSchedules((list) => (list ? removeSchedule(list, id) : list));
  }, []);

  const readSchedule = useCallback(
    async (id: number) => {
      if (!api) return;
      try {
        note(await api.schedule(id));
      } catch (err) {
        // Gone, or no longer seen by the caller.
        if (isWorkError(err, 'not_found') || isWorkError(err, 'forbidden')) forget(id);
      }
    },
    [api, note, forget],
  );

  useWorkEvents((event) => {
    if (event.type === 'sync') {
      reload();
      return;
    }
    const what = readsOf(event.change);
    for (const [id, heard] of what.schedules) {
      const kept = current.current?.find((s) => s.id === id);
      if (heard.deleted) forget(id);
      else if (!kept || heard.version === null || heard.version > kept.version) void readSchedule(id);
    }
    if (what.tasks.size > 0) {
      const shown = shownTaskIds(current.current ?? []);
      const named = [...what.tasks.keys()].filter((id) => shown.has(id));
      if (named.length > 0) readTasksSoon(named);
    }
  });

  return { schedules, tasks, error, reload, note, forget };
}
