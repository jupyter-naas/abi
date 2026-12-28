'use client';

/**
 * The workspace's schedules, kept up to date: one read of `GET /workspaces/<id>/schedules`,
 * then the workspace's changes (`useWorkEvents`).
 *
 * - A `sync` (each connect, each `reset`) reads the list again. The read merges into the kept
 *   list (`mergeScheduleList`): it does not put back an older copy, a deleted schedule, or take
 *   away one that a write gave after the read started.
 * - A change of the collection `schedules` reads that schedule again (`GET /schedules/<id>`),
 *   a delete too: a move deletes the old project's document after it writes the new one, and the
 *   sweep deletes the copy a stopped move left. Only a 404 (or a delete by this page) removes
 *   the schedule. The change's document version is not compared with `Schedule.version`: they
 *   are not the same number (a move starts the document's again at 1).
 * - A deleted schedule stays deleted: a read that started before the delete does not bring it back.
 * - The tasks the list shows (each schedule's last run's task, its latest task) are read with
 *   the board's read of named tasks (`GET /board?task_id=`), and again when a change names one
 *   of them: the list shows whether that task is still open.
 * - Each read merges by version: an older copy never replaces a newer one.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { msg, translate } from '@/i18n/message';
import { useWorkEvents, type WorkspaceWork } from '@/components/work/workspace-work';
import { MAX_BOARD_TASK_IDS, errorMessage, isWorkError } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import { mergeScheduleList, removeSchedule, shownTaskIds, upsertSchedule } from '@/lib/work/schedules';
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
  /** A schedule a write deleted: it does not come back. */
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
  /** The schedules deleted: no read brings them back (a schedule id is never used again). */
  const gone = useRef(new Set<number>());
  /** Each write's turn: `wroteAt` holds the turn of the last copy noted for each schedule. */
  const turn = useRef(0);
  const wroteAt = useRef(new Map<number, number>());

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
    gone.current = new Set();
    wroteAt.current = new Map();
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
    const started = turn.current;
    api.schedules(workspaceId, controller.signal).then(
      (list) => {
        if (controller.signal.aborted) return;
        const newer = (id: number) => (wroteAt.current.get(id) ?? 0) > started;
        setSchedules((kept) => mergeScheduleList(kept, list.items, gone.current, newer));
        setError(null);
        void readTasks([...shownTaskIds(list.items)]);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setError(isWorkError(err, 'forbidden') ? translate(msg('work.schedules.mayNotSee')) : errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, reads, readTasks]);

  const note = useCallback(
    (schedule: Schedule) => {
      if (schedule.workspace_id !== workspaceId || gone.current.has(schedule.id)) return;
      turn.current += 1;
      wroteAt.current.set(schedule.id, turn.current);
      setSchedules((list) => upsertSchedule(list ?? [], schedule));
      readTasksSoon(shownTaskIds([schedule]));
    },
    [workspaceId, readTasksSoon],
  );

  /** Off the list; `deleted`: for good (no later read brings it back). */
  const drop = useCallback((id: number, deleted: boolean) => {
    if (deleted) gone.current.add(id);
    setSchedules((list) => (list ? removeSchedule(list, id) : list));
  }, []);
  const forget = useCallback((id: number) => drop(id, true), [drop]);

  const readSchedule = useCallback(
    async (id: number) => {
      if (!api) return;
      try {
        note(await api.schedule(id));
      } catch (err) {
        // Deleted; or no longer seen by the caller (a later grant shows it at the next read).
        if (isWorkError(err, 'not_found')) drop(id, true);
        else if (isWorkError(err, 'forbidden')) drop(id, false);
      }
    },
    [api, note, drop],
  );

  useWorkEvents((event) => {
    // A project's or the workspace's documents changed as a whole (`all`): no document is named, so the
    // list is read again, as after a sync.
    if (event.type === 'sync' || event.change.all) {
      reload();
      return;
    }
    const what = readsOf(event.change);
    // Each document of a schedule, its delete too, reads it again: the read says where it is now.
    for (const id of what.schedules.keys()) if (!gone.current.has(id)) void readSchedule(id);
    if (what.tasks.size > 0) {
      const shown = shownTaskIds(current.current ?? []);
      const named = [...what.tasks.keys()].filter((id) => shown.has(id));
      if (named.length > 0) readTasksSoon(named);
    }
  });

  return { schedules, tasks, error, reload, note, forget };
}
