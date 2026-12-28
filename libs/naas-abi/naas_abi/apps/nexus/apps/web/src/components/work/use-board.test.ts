// @vitest-environment jsdom
import { act, createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mount, type Mounted } from '@/lib/testing/mount';
import type { WorkApi } from '@/lib/work/api';
import { fakeTask } from '@/lib/work/work.testkit';
import type { Board, BoardChange, ProjectList, Task, TaskState, WorkflowList } from '@/lib/work/types';
import { BOARD_READ_DELAY_MS, useBoard, type BoardState } from './use-board';
import { WorkspaceWorkProvider, useWorkspaceWork } from './workspace-work';

const follow = vi.hoisted(() => ({ onChange: null as null | ((change: BoardChange) => void) }));

vi.mock('@/lib/work/changes', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/work/changes')>();
  return {
    ...real,
    followChanges: vi.fn(({ onChange, signal }: { onChange: (change: BoardChange) => void; signal: AbortSignal }) => {
      follow.onChange = onChange;
      return new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve()));
    }),
  };
});

// No agent session waits for an answer here.
vi.mock('@/stores/auth', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/stores/auth')>();
  return { ...real, authFetch: vi.fn(async () => Promise.reject(new Error('off'))) };
});

const state = (task_id: number, held: string | null = null): TaskState => ({ task_id, held, after: [], after_hold: null, runs: [] });

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  follow.onChange = null;
  vi.useRealTimers();
});

/** The board of the workspace with `board` as its reads, and the state it last gave. */
async function render(board: WorkApi['board']) {
  const api = {
    projects: async (): Promise<ProjectList> => ({ items: [], allowed: [] }),
    workflows: async (): Promise<WorkflowList> => ({ items: [], allowed: [] }),
    board,
  } as unknown as WorkApi;
  const seen: { current: BoardState | null } = { current: null };
  function Consumer() {
    seen.current = useBoard(useWorkspaceWork(), { projectId: null, archived: false });
    return null;
  }
  function Tree() {
    return createElement(WorkspaceWorkProvider, { workspaceId: 'ws', enabled: true, api }, createElement(Consumer));
  }
  mounted = await mount(Tree, {});
  await mounted.flush();
  return seen;
}

async function change(change: BoardChange) {
  await act(async () => follow.onChange?.(change));
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, BOARD_READ_DELAY_MS + 20));
  });
  await mounted?.flush();
}

const card = (id: number, version: number): BoardChange => ({
  workspace: 'ws',
  project: 1,
  documents: [{ collection: 'task_cards', id: String(id), version }],
});

describe('useBoard', () => {
  it("reads a held task's card again after this page's own move, and the hold is gone", async () => {
    let stored: { task: Task; state: TaskState } = { task: fakeTask(1, { stage: 'ready', version: 4 }), state: state(1, 'Sent back 3 times.') };
    const other = fakeTask(2, { version: 1 });
    const reads: Array<readonly number[] | undefined> = [];
    const board = vi.fn(async (_ws: string, params: { taskIds?: readonly number[] } = {}): Promise<Board> => {
      reads.push(params.taskIds);
      const all = [stored.task, other];
      const tasks = params.taskIds ? all.filter((t) => params.taskIds?.includes(t.id)) : all;
      const states = tasks.map((t) => (t.id === 1 ? stored.state : state(t.id)));
      return { tasks, states, allowed: { '1': ['MoveTask'] } };
    });
    const seen = await render(board as unknown as WorkApi['board']);
    expect(seen.current?.states.get(1)?.held).toBe('Sent back 3 times.');
    const first = reads.length;

    // The page moves it: the write's answer gives the task at version 5, with no card state.
    stored = { task: fakeTask(1, { stage: 'in_progress', version: 5 }), state: state(1) };
    await act(async () => seen.current?.apply([stored.task]));
    expect(seen.current?.tasks.get(1)?.stage).toBe('in_progress');
    expect(seen.current?.states.get(1)?.held).toBe('Sent back 3 times.');

    // Its change comes at the same version: the task alone is read again, with its state.
    await change(card(1, 5));
    expect(reads.slice(first)).toEqual([[1]]);
    expect(seen.current?.states.get(1)?.held).toBeNull();
    expect(seen.current?.tasks.get(2)).toEqual(other);
  });

  it("gives the caller's id as the board read names a task's owner, not the Nexus user id", async () => {
    const mine = fakeTask(1, { owner_id: 'principal-max' });
    const board = vi.fn(async (): Promise<Board> => ({ tasks: [mine], states: [state(1)], allowed: {}, you: 'principal-max' }));
    const seen = await render(board as unknown as WorkApi['board']);
    expect(seen.current?.you).toBe('principal-max');
    expect(seen.current?.tasks.get(1)?.owner_id).toBe(seen.current?.you);
  });

  it('reads the tasks named within the delay at once, and the project of a change of it all', async () => {
    const reads: Array<{ projectId?: number | null; taskIds?: readonly number[] }> = [];
    const board = vi.fn(async (_ws: string, params: { projectId?: number | null; taskIds?: readonly number[] } = {}): Promise<Board> => {
      reads.push(params);
      return { tasks: [], states: [], allowed: {} };
    });
    await render(board as unknown as WorkApi['board']);
    reads.length = 0;

    await act(async () => {
      follow.onChange?.(card(3, 2));
      follow.onChange?.({ workspace: 'ws', project: 1, documents: [{ collection: 'runs', id: '2:build' }] });
    });
    await change(card(3, 3));
    expect(reads.map((r) => r.taskIds)).toEqual([[2, 3]]);

    reads.length = 0;
    await change({ workspace: 'ws', project: 1, documents: [], all: true });
    expect(reads).toHaveLength(1);
    expect(reads[0].projectId).toBe(1);
    expect(reads[0].taskIds).toBeUndefined();
  });
});
