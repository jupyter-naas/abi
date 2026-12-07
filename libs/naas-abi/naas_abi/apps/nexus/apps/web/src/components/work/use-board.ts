'use client';

/**
 * The board's tasks, kept up to date: one read of `GET /board` (all the projects, or one),
 * then the workspace's changes (`useWorkEvents`).
 *
 * - A `sync` (each connect, each `reset`) reads the whole board again.
 * - A change that names a deleted task removes it at once. A change of a task whose card the
 *   board already has at that version (the answer of this page's own write came first) reads
 *   nothing. Any other change reads the tasks of the project it names again (one read for the
 *   changes of a project that come within 250 ms).
 * - Each read merges by version (`replaceTasks`): an older copy never replaces a newer one.
 * - With each read, the caller's agent sessions that wait for the caller's answer are read
 *   again (the "Needs you" reason `answer`): a session's state is not on the work stream.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useWorkEvents, type WorkspaceWork } from '@/components/work/workspace-work';
import { authFetch } from '@/stores/auth';
import { createAgentSessionsApi } from '@/lib/agent-sessions/api';
import { errorMessage } from '@/lib/work/api';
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
  /** True until the first read ends. */
  loading: boolean;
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

/** Whether every task a change names is on the board at that version or a newer one: nothing to read. */
export function changeKnown(reads: ReturnType<typeof readsOf>, tasks: TaskMap): boolean {
  if (reads.project !== null || reads.tasks.size === 0) return false;
  for (const [id, change] of reads.tasks) {
    const kept = tasks.get(id);
    if (change.deleted || change.version === null || !kept || kept.version < change.version) return false;
  }
  return true;
}

export function useBoard(
  shared: WorkspaceWork | null,
  params: { projectId: number | null; archived: boolean },
): BoardState {
  const [tasks, setTasks] = useState<TaskMap>(EMPTY);
  const [allowed, setAllowed] = useState<Record<string, string[]>>({});
  const [states, setStates] = useState<ReadonlyMap<number, TaskState>>(NO_STATES);
  const [waiting, setWaiting] = useState<ReadonlySet<string>>(NO_SESSIONS);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reads, setReads] = useState(0);
  const current = useRef<TaskMap>(EMPTY);
  current.current = tasks;
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());
  const reading = useRef(new Set<AbortController>());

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
    return () => {
      pending.forEach((timer) => clearTimeout(timer));
      pending.clear();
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
        setError(null);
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
    let other = what.project !== null;
    for (const [id, task] of what.tasks) {
      if (task.deleted) setTasks((map) => removeTask(map, id, task.version));
      else other = true;
    }
    if (other && !changeKnown(what, current.current)) readSoon(change.project);
  });

  const apply = useCallback((written: Task[]) => setTasks((map) => mergeTasks(map, written)), []);

  return { tasks, allowed, states, waiting, loading, error, reload, apply };
}
