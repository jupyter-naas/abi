'use client';

/**
 * The board's tasks, kept up to date: one read of `GET /board` (all the projects, or one),
 * then the workspace's changes (`useWorkEvents`).
 *
 * - A `sync` (each connect, each `reset`) reads the whole board again.
 * - A change that names a deleted task removes it at once. A change that names tasks reads
 *   those tasks again, with their card states (`GET /board?task_id=`), and not the rest of
 *   their projects: one read for the tasks named within 250 ms. A change of this page's own
 *   write is read too: the write's answer gives the task, not its card state (a hold it
 *   lifted, its runs).
 * - A change of a whole project (`all`) reads that project's tasks again.
 * - Each read merges by version (`replaceTasks`, `replaceNamedTasks`): an older copy never
 *   replaces a newer one.
 * - With each read, the caller's agent sessions that wait for the caller's answer are read
 *   again (the "Needs you" reason `answer`): a session's state is not on the work stream.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useWorkEvents, type WorkspaceWork } from '@/components/work/workspace-work';
import { authFetch } from '@/stores/auth';
import { createAgentSessionsApi } from '@/lib/agent-sessions/api';
import { MAX_BOARD_TASK_IDS, errorMessage } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import { mergeTasks, removeTask, replaceTasks, type TaskMap } from '@/lib/work/board-model';
import type { Board, Task, TaskState } from '@/lib/work/types';

/** Changes of one project that come within this time share one read. */
export const BOARD_READ_DELAY_MS = 250;

export interface BoardState {
  tasks: TaskMap;
  /** By project id, what the caller may do on its tasks. */
  allowed: Record<string, string[]>;
  /** By task id, what its card shows beyond the task (held, runs, comes after). */
  states: ReadonlyMap<number, TaskState>;
  /** The caller's agent sessions that wait for the caller's answer. */
  waiting: ReadonlySet<string>;
  /** The caller's id as a task's `owner_id` gives it, from the board read; null until then. */
  you: string | null;
  /** True until the first read ends. */
  loading: boolean;
  /** True once a read of the whole board ended well: before, "no task" is not known. */
  read: boolean;
  error: string | null;
  /** Read the board again now. */
  reload: () => void;
  /** Merge tasks a write gave back (by version). */
  apply: (tasks: Task[]) => void;
}

const EMPTY: TaskMap = new Map();
const NO_STATES: ReadonlyMap<number, TaskState> = new Map();
const NO_SESSIONS: ReadonlySet<string> = new Set();

/** `states` with the read's states of the tasks it read; with `project`, only that project's tasks change. */
export function mergeStates(
  states: ReadonlyMap<number, TaskState>,
  board: Pick<Board, 'tasks' | 'states'>,
  project: number | null,
  tasks: TaskMap,
): ReadonlyMap<number, TaskState> {
  const next = new Map<number, TaskState>();
  if (project !== null) {
    for (const [id, state] of states) {
      const task = tasks.get(id);
      if (task && task.project_id !== project) next.set(id, state);
    }
  }
  for (const state of board.states ?? []) next.set(state.task_id, state);
  return next;
}

/**
 * Whether a read of the tasks `ids` that did not bring task `id` removes it: unless the kept
 * copy is newer than the read (`since`: the kept versions when the read began).
 */
function goneAfterRead(map: TaskMap, since: TaskMap, id: number): boolean {
  const kept = map.get(id);
  if (!kept) return true;
  const before = since.get(id);
  return before !== undefined && kept.version <= before.version;
}

/**
 * `states` with the read's states of the tasks `ids`. A named task the read leaves out loses its
 * state only when its card goes too (`replaceNamedTasks`): a card kept as newer keeps its state.
 */
export function mergeNamedStates(
  states: ReadonlyMap<number, TaskState>,
  board: Pick<Board, 'states'>,
  ids: Iterable<number>,
  map: TaskMap,
  since: TaskMap,
): ReadonlyMap<number, TaskState> {
  const next = new Map(states);
  const brought = new Set((board.states ?? []).map((state) => state.task_id));
  for (const id of ids) if (!brought.has(id) && goneAfterRead(map, since, id)) next.delete(id);
  for (const state of board.states ?? []) next.set(state.task_id, state);
  return next;
}

/**
 * `map` with a read of the tasks `ids` (`GET /board?task_id=`). A named task the read does not
 * bring is gone from the board (deleted, archived, out of the caller's sight), unless the kept
 * copy is newer than the read (`since`: the kept versions when the read began). The other
 * tasks stay as they are.
 */
export function replaceNamedTasks(map: TaskMap, read: readonly Task[], since: TaskMap, ids: Iterable<number>): TaskMap {
  let next = mergeTasks(map, read);
  const brought = new Set(read.map((task) => task.id));
  for (const id of ids) {
    if (brought.has(id) || !next.has(id) || !goneAfterRead(next, since, id)) continue;
    next = removeTask(next, id);
  }
  return next;
}

/** The ids in groups of at most `size`: one read for each. */
export function inGroups(ids: Iterable<number>, size = MAX_BOARD_TASK_IDS): number[][] {
  const all = [...ids].sort((a, b) => a - b);
  const groups: number[][] = [];
  for (let at = 0; at < all.length; at += size) groups.push(all.slice(at, at + size));
  return groups;
}

export function useBoard(
  shared: WorkspaceWork | null,
  params: { projectId: number | null; archived: boolean },
): BoardState {
  const [tasks, setTasks] = useState<TaskMap>(EMPTY);
  const [allowed, setAllowed] = useState<Record<string, string[]>>({});
  const [states, setStates] = useState<ReadonlyMap<number, TaskState>>(NO_STATES);
  const [waiting, setWaiting] = useState<ReadonlySet<string>>(NO_SESSIONS);
  const [you, setYou] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [read, setRead] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reads, setReads] = useState(0);
  const current = useRef<TaskMap>(EMPTY);
  current.current = tasks;
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());
  const reading = useRef(new Set<AbortController>());
  /** The tasks named since the last read of named tasks began, and its timer. */
  const named = useRef(new Set<number>());
  const namedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** By task id, the newest read of it: an older read that ends later does not change its card. */
  const newestRead = useRef(new Map<number, number>());
  const readCount = useRef(0);

  const workspaceId = shared?.workspaceId ?? null;
  const api = shared?.api ?? null;
  const sessions = useMemo(() => createAgentSessionsApi(authFetch), []);
  const { projectId, archived } = params;

  const readWaiting = useCallback(
    (signal: AbortSignal) => {
      if (!workspaceId || archived) return;
      sessions.list({ workspaceId, state: 'waiting', limit: 100, signal }).then(
        (page) => {
          if (!signal.aborted) setWaiting(new Set(page.items.map((session) => session.id)));
        },
        // Agent sessions may be off for the caller: no session waits then.
        () => undefined,
      );
    },
    [sessions, workspaceId, archived],
  );

  const reload = useCallback(() => setReads((n) => n + 1), []);

  /** Read one project's tasks again (a change named it). */
  const readProject = useCallback(
    (project: number) => {
      if (!api || !workspaceId) return;
      const controller = new AbortController();
      reading.current.add(controller);
      const since = current.current;
      api.board(workspaceId, { projectId: project, archived }, controller.signal).then(
        (board) => {
          reading.current.delete(controller);
          if (controller.signal.aborted) return;
          setTasks((map) => replaceTasks(map, board.tasks, since, project));
          // A task never changes project: the tasks kept say which states are another project's.
          setStates((kept) => mergeStates(kept, board, project, current.current));
          setAllowed((kept) => ({ ...kept, ...board.allowed }));
        },
        () => {
          // A failed read of one project: the next change or sync reads it again.
          reading.current.delete(controller);
        },
      );
      readWaiting(controller.signal);
    },
    [api, workspaceId, archived, readWaiting],
  );

  /** Read these tasks again, with their card states (changes named them). */
  const readTasks = useCallback(
    (ids: number[]) => {
      if (!api || !workspaceId || ids.length === 0) return;
      const controller = new AbortController();
      reading.current.add(controller);
      const since = current.current;
      const read = ++readCount.current;
      for (const id of ids) newestRead.current.set(id, read);
      /** The ids whose newest read is this one: it decides their cards. */
      const own = () => {
        const mine = ids.filter((id) => newestRead.current.get(id) === read);
        for (const id of mine) newestRead.current.delete(id);
        return new Set(mine);
      };
      api.board(workspaceId, { projectId, archived, taskIds: ids }, controller.signal).then(
        (board) => {
          reading.current.delete(controller);
          if (controller.signal.aborted) return;
          const mine = own();
          const tasks = board.tasks.filter((task) => mine.has(task.id));
          const states = (board.states ?? []).filter((state) => mine.has(state.task_id));
          setTasks((map) => replaceNamedTasks(map, tasks, since, mine));
          setStates((kept) => mergeNamedStates(kept, { states }, mine, current.current, since));
          setAllowed((kept) => ({ ...kept, ...board.allowed }));
        },
        () => {
          // A failed read: the next change or sync reads these tasks again.
          reading.current.delete(controller);
          own();
        },
      );
      readWaiting(controller.signal);
    },
    [api, workspaceId, projectId, archived, readWaiting],
  );

  const readTasksSoon = useCallback(
    (ids: Iterable<number>) => {
      for (const id of ids) named.current.add(id);
      if (namedTimer.current !== null || named.current.size === 0) return;
      namedTimer.current = setTimeout(() => {
        namedTimer.current = null;
        const ids = named.current;
        named.current = new Set();
        for (const group of inGroups(ids)) readTasks(group);
      }, BOARD_READ_DELAY_MS);
    },
    [readTasks],
  );

  const readSoon = useCallback(
    (project: number) => {
      if (timers.current.has(project)) return;
      timers.current.set(
        project,
        setTimeout(() => {
          timers.current.delete(project);
          readProject(project);
        }, BOARD_READ_DELAY_MS),
      );
    },
    [readProject],
  );

  // Leaving the page (or another board): no read stays in flight, no timer fires.
  useEffect(() => {
    const pending = timers.current;
    const inFlight = reading.current;
    const newest = newestRead.current;
    return () => {
      pending.forEach((timer) => clearTimeout(timer));
      pending.clear();
      if (namedTimer.current !== null) clearTimeout(namedTimer.current);
      namedTimer.current = null;
      named.current = new Set();
      newest.clear();
      inFlight.forEach((controller) => controller.abort());
      inFlight.clear();
    };
  }, [api, workspaceId, projectId, archived]);

  // Another board: nothing of the last one stays.
  useEffect(() => {
    setTasks(EMPTY);
    setAllowed({});
    setStates(NO_STATES);
    setWaiting(NO_SESSIONS);
    setLoading(true);
    setRead(false);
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
        setStates((kept) => mergeStates(kept, board, null, current.current));
        setAllowed(board.allowed);
        setYou(board.you ?? null);
        setError(null);
        setRead(true);
        setLoading(false);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setError(errorMessage(err));
        setLoading(false);
      },
    );
    readWaiting(controller.signal);
    return () => controller.abort();
  }, [api, workspaceId, projectId, archived, reads, readWaiting]);

  useWorkEvents((event) => {
    if (event.type === 'sync') {
      reload();
      return;
    }
    const { change } = event;
    if (change.workspace !== workspaceId || change.project === null) return;
    if (projectId !== null && change.project !== projectId) return;
    const what = readsOf(change);
    const ids: number[] = [];
    for (const [id, task] of what.tasks) {
      if (task.deleted) setTasks((map) => removeTask(map, id, task.version));
      else ids.push(id);
    }
    if (what.project !== null) readSoon(what.project);
    else readTasksSoon(ids);
  });

  const apply = useCallback((written: Task[]) => setTasks((map) => mergeTasks(map, written)), []);

  return { tasks, allowed, states, waiting, you, loading, read, error, reload, apply };
}
