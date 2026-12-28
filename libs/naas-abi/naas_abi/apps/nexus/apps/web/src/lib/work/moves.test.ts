// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';

import { WorkApiError } from './api';
import type { TaskMap } from './board-model';
import { addMove, applyPending, moveRefusal, planMove, runMove, settleMove, type MoveDeps, type PendingMove, type PendingMoves } from './moves';
import type { Task, TaskDetail, TaskEvent, WorkflowDefinition } from './types';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

function task(id: number, extra: Partial<Task> = {}): Task {
  return {
    id,
    project_id: 1,
    workspace_id: 'ws',
    title: `Task ${id}`,
    description: '',
    stage: 'ready',
    rank: id,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    workflow_id: null,
    parent_id: null,
    subtask_ids: [],
    agents: [],
    archived_at: null,
    owner_id: null,
    summary: '',
    links: [],
    idempotency_key: null,
    version: 1,
    allowed: null,
    ...extra,
  };
}

const DEFINITION = {
  columns: [
    { id: 'ready', label: 'Ready', agents: [] },
    { id: 'review', label: 'Review', agents: [{ id: 'review', label: 'Reviewer' }] },
  ],
  edges: [],
} as unknown as WorkflowDefinition;

const map = (...tasks: Task[]): TaskMap => new Map(tasks.map((t) => [t.id, t]));

function event(by_name: string | null, extra: Partial<TaskEvent> = {}): TaskEvent {
  return { id: 'e', task_id: 1, kind: 'moved', author: '', at: '', by_id: null, by_name, by_you: false, source: null, target: null, field: null, ...extra } as TaskEvent;
}

function detail(t: Task, by: string | null = 'Ada', extra: Partial<TaskEvent> = {}): TaskDetail {
  return { task: t, notes: [], files: [], links: [], history: [event(by, extra)], runs: [] };
}

const conflict = () => new WorkApiError('conflict', 409, 'changed', { code: 'CONFLICT', version: 2 });

/** The board's state as the page keeps it: the tasks read, and the moves shown on top. */
function board(tasks: TaskMap) {
  const state = { tasks, pending: new Map() as PendingMoves, refusals: [] as { title: string; detail?: string }[] };
  const shown = () => applyPending(state.tasks, state.pending);
  const deps = (api: MoveDeps['api']): MoveDeps => ({
    api,
    show: (move) => (state.pending = addMove(state.pending, move)),
    settle: (move) => (state.pending = settleMove(state.pending, move.taskId, move.seq)),
    apply: (read) => {
      const next = new Map(state.tasks);
      for (const t of read) if ((next.get(t.id)?.version ?? 0) <= t.version) next.set(t.id, t);
      state.tasks = next;
    },
    refuse: (refusal) => state.refusals.push(refusal),
    definitionOf: () => DEFINITION,
  });
  return { state, shown, deps };
}

describe('a pending move', () => {
  const tasks = map(task(1), task(2), task(3, { stage: 'review', rank: 1 }));

  it('shows at its place before the route answers, and leaves the tasks read as they were', () => {
    const move = planMove(tasks, 1, 'review', 3, 1) as PendingMove;
    expect(move).toEqual({ taskId: 1, stage: 'review', before: 3, seq: 1, rank: 0 });
    const shown = applyPending(tasks, addMove(new Map(), move));
    expect(shown.get(1)).toMatchObject({ stage: 'review', rank: 0 });
    expect(tasks.get(1)?.stage).toBe('ready');
    expect(applyPending(tasks, new Map())).toBe(tasks);
    expect(planMove(tasks, 99, 'review', null, 1)).toBeNull();
  });

  it('is replaced by a later move of the same task, which an earlier answer does not drop', () => {
    let pending = addMove(new Map(), { taskId: 1, stage: 'review', rank: 2, before: null, seq: 1 });
    pending = addMove(pending, { taskId: 1, stage: 'ready', rank: 5, before: null, seq: 2 });
    expect(pending.get(1)?.seq).toBe(2);
    expect(settleMove(pending, 1, 1)).toBe(pending);
    expect(settleMove(pending, 1, 2).size).toBe(0);
  });
});

describe('runMove', () => {
  it('shows the move at once and keeps the answer of the route', async () => {
    const { state, shown, deps } = board(map(task(1), task(2, { stage: 'review' })));
    let release!: (t: Task) => void;
    const moveTask = vi.fn(() => new Promise<Task>((resolve) => (release = resolve)));
    const running = runMove(deps({ moveTask, task: vi.fn() }), task(1), planMove(state.tasks, 1, 'review', null, 1)!);
    expect(shown().get(1)?.stage).toBe('review');
    expect(moveTask).toHaveBeenCalledWith(1, 'review', null);
    release(task(1, { stage: 'review', rank: 9, version: 2 }));
    expect(await running).toMatchObject({ version: 2 });
    expect(state.pending.size).toBe(0);
    expect(shown().get(1)).toMatchObject({ stage: 'review', rank: 9 });
    expect(state.refusals).toEqual([]);
  });

  it('undoes a refused move and says why', async () => {
    const { state, shown, deps } = board(map(task(1)));
    const refused = new WorkApiError('forbidden', 403, 'Only the owner may move it.');
    const result = await runMove(deps({ moveTask: vi.fn().mockRejectedValue(refused), task: vi.fn() }), task(1), planMove(state.tasks, 1, 'review', null, 1)!);
    expect(result).toBeNull();
    expect(shown().get(1)?.stage).toBe('ready');
    expect(state.pending.size).toBe(0);
    expect(state.refusals).toEqual([{ title: 'You may not move #1', detail: 'Only the owner may move it.' }]);
  });

  it('reads the task again after a 409, keeps it, and says which change won', async () => {
    const { state, shown, deps } = board(map(task(1)));
    const read = vi.fn().mockResolvedValue(detail(task(1, { stage: 'review', version: 3 })));
    const result = await runMove(deps({ moveTask: vi.fn().mockRejectedValue(conflict()), task: read }), task(1), planMove(state.tasks, 1, 'ready', null, 1)!);
    expect(result).toBeNull();
    expect(read).toHaveBeenCalledWith(1);
    expect(shown().get(1)).toMatchObject({ stage: 'review', version: 3 });
    expect(state.refusals).toEqual([
      { title: '#1 changed by Ada before your move', detail: 'That change was kept: the task is in Review. Your move was not made.' },
    ]);
  });

  it('still undoes the move when the read after a 409 fails', async () => {
    const { state, shown, deps } = board(map(task(1)));
    await runMove(
      deps({ moveTask: vi.fn().mockRejectedValue(conflict()), task: vi.fn().mockRejectedValue(new Error('offline')) }),
      task(1),
      planMove(state.tasks, 1, 'review', null, 1)!,
    );
    expect(shown().get(1)?.stage).toBe('ready');
    expect(state.refusals).toEqual([{ title: '#1 changed since you read it', detail: 'Your move was not made.' }]);
  });
});

describe('moveRefusal', () => {
  it('names the change that won, with or without its author', () => {
    expect(moveRefusal(conflict(), task(1), detail(task(1, { stage: 'review' }), null), DEFINITION).title).toBe('#1 changed before your move');
    expect(moveRefusal(conflict(), task(1), detail(task(1, { stage: 'gone' })), null).detail).toBe(
      'That change was kept: the task is in gone. Your move was not made.',
    );
  });

  it('names the author of the newest change only, never an older line\'s', () => {
    const stage = task(1, { stage: 'qa' });
    const named = event('Max', { id: 'old', by_id: 'usr_max', by_you: true, at: '2026-12-01T10:00:00Z' });
    const newest = (extra: Partial<TaskEvent>) => ({
      task: stage,
      history: [named, event(null, { id: 'new', at: '2026-12-01T11:00:00Z', ...extra })],
    });
    // A person the reader may not see (one who left): no "by".
    expect(moveRefusal(conflict(), task(1), newest({ author: 'you', by_id: 'usr_gone' }), DEFINITION).title).toBe(
      '#1 changed before your move',
    );
    // An id given as the name is no name either.
    expect(
      moveRefusal(conflict(), task(1), newest({ author: 'you', by_id: 'usr_gone', by_name: 'usr_gone' }), DEFINITION).title,
    ).toBe('#1 changed before your move');
    // Work and an agent are named as the panel names them.
    expect(moveRefusal(conflict(), task(1), newest({ author: 'work', by_id: 'work', by_name: 'work' }), DEFINITION).title).toBe(
      '#1 changed by Work before your move',
    );
    expect(moveRefusal(conflict(), task(1), newest({ author: 'review', by_id: 'work' }), DEFINITION).title).toBe(
      '#1 changed by Reviewer before your move',
    );
    // The newest line's person, by name.
    expect(moveRefusal(conflict(), task(1), newest({ author: 'you', by_id: 'usr_ada', by_name: 'Ada' }), DEFINITION).title).toBe(
      '#1 changed by Ada before your move',
    );
  });

  it('says "you" for the reader\'s own change, and never names a person by their id', () => {
    const mine = detail(task(1, { stage: 'review' }), null, { by_id: 'usr_a', by_you: true });
    expect(moveRefusal(conflict(), task(1), mine, DEFINITION).title).toBe('#1 changed by you before your move');
    const unseen = detail(task(1, { stage: 'review' }), 'usr_a', { by_id: 'usr_a' });
    expect(moveRefusal(conflict(), task(1), unseen, DEFINITION).title).toBe('#1 changed before your move');
  });

  it('gives the reason of any other refusal', () => {
    const invalid = new WorkApiError('invalid', 422, 'No edge from Ready to Done.');
    expect(moveRefusal(invalid, task(1))).toEqual({ title: '#1 did not move', detail: 'No edge from Ready to Done.' });
  });
});
