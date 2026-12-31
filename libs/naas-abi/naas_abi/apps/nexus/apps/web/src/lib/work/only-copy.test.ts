// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { registerTestCatalog } from '@/i18n/testing';
import { WorkApiError } from './api';
import { onlyCopyLines, readOnlyCopies, warns } from './only-copy';
import { fakeKept, fakeLanding } from './work.testkit';
import type { KeptSandbox, TaskLandingState } from './types';

registerTestCatalog();

type Answer = 'only' | 'landed' | 'failed' | 'none' | Error | 'never';

/** `held`: what a look into the sandboxes of a task finds (`only_copy` of each), none when not given. */
function api(answers: Record<number, Answer>, held: Record<number, Array<boolean | null> | Error | 'never'> = {}) {
  return {
    checkSandboxes: vi.fn(async (id: number): Promise<{ items: KeptSandbox[] }> => {
      const found = held[id] ?? [];
      if (found instanceof Error) throw found;
      if (found === 'never') return new Promise<never>(() => {});
      return { items: found.map((only_copy, i) => fakeKept({ run_id: `r${i}`, why: null, only_copy })) };
    }),
    landing: vi.fn(async (id: number): Promise<TaskLandingState> => {
      const answer = answers[id];
      if (answer instanceof Error) throw answer;
      if (answer === 'never') return new Promise<never>(() => {});
      const landing = answer === 'none' ? null : fakeLanding(id, { status: answer === 'failed' ? 'failed' : 'landed', nothing: answer === 'only' ? 'no_repository' : null });
      return { task_id: id, landing, pull_request: null, opening: false, starting: false };
    }),
  };
}

const gone = new WorkApiError('not_found', 404, 'No task');
const down = new WorkApiError('unavailable', 503, 'No answer');
const forbidden = new WorkApiError('forbidden', 403, 'Access denied');

describe('readOnlyCopies', () => {
  it('counts the task and its subtasks that finished with nothing to land', async () => {
    const copies = await readOnlyCopies(api({ 1: 'only', 2: 'only', 3: 'landed', 4: 'only', 5: 'none' }), { id: 1, subtask_ids: [2, 3, 4, 5] }, 'archive');
    expect(copies).toEqual({ own: true, unpushed: false, subtasks: 2, unread: false });
  });

  it('finds nothing to say of tasks that landed or never did', async () => {
    const copies = await readOnlyCopies(api({ 1: 'landed', 2: 'none' }), { id: 1, subtask_ids: [2] }, 'archive');
    expect(warns(copies)).toBe(false);
    expect(onlyCopyLines(copies)).toEqual([]);
  });

  it.each([down, forbidden, gone])('says that it did not read the task (%s)', async (error) => {
    expect(await readOnlyCopies(api({ 1: error }), { id: 1, subtask_ids: [] }, 'archive')).toEqual({ own: false, unpushed: false, subtasks: 0, unread: true });
  });

  it('keeps what it read when one subtask is not read, and passes over a deleted one', async () => {
    expect(await readOnlyCopies(api({ 1: 'only', 2: down, 3: gone }), { id: 1, subtask_ids: [2, 3] }, 'archive')).toEqual({ own: true, unpushed: false, subtasks: 0, unread: true });
    expect(await readOnlyCopies(api({ 1: 'only', 3: gone }), { id: 1, subtask_ids: [3] }, 'archive')).toEqual({ own: true, unpushed: false, subtasks: 0, unread: false });
  });

  it('says that a sandbox holds work that is not on the forge, once for a task that says it is the only copy', async () => {
    const one = { id: 1, subtask_ids: [] };
    expect(await readOnlyCopies(api({ 1: 'failed' }, { 1: [false, true] }), one, 'delete')).toEqual({ own: false, unpushed: true, subtasks: 0, unread: false });
    expect(await readOnlyCopies(api({ 1: 'landed' }, { 1: [false] }), one, 'delete')).toEqual({ own: false, unpushed: false, subtasks: 0, unread: false });
    expect(await readOnlyCopies(api({ 1: 'only' }, { 1: [true] }), one, 'delete')).toEqual({ own: true, unpushed: false, subtasks: 0, unread: false });
  });

  it.each([[[null]], [down], [forbidden], ['never' as const]])('says that it could not look into a sandbox (%s)', async (held) => {
    const copies = await readOnlyCopies(api({ 1: 'landed' }, { 1: held }), { id: 1, subtask_ids: [] }, 'archive', 50);
    expect(copies).toEqual({ own: false, unpushed: false, subtasks: 0, unread: true });
  });

  it('counts a subtask whose work is not settled only when the task is deleted: an archive leaves it', async () => {
    const family = () => api({ 1: 'landed', 2: 'failed', 3: 'landed' }, { 2: [true], 3: [true] });
    expect((await readOnlyCopies(family(), { id: 1, subtask_ids: [2, 3] }, 'archive')).subtasks).toBe(1);
    expect((await readOnlyCopies(family(), { id: 1, subtask_ids: [2, 3] }, 'delete')).subtasks).toBe(2);
  });

  it('does not wait for ever', async () => {
    expect(await readOnlyCopies(api({ 1: 'never' }), { id: 1, subtask_ids: [] }, 'archive', 5)).toEqual({ own: false, unpushed: false, subtasks: 0, unread: true });
  });
});

describe('onlyCopyLines', () => {
  it('says that it is still being read', () => {
    expect(onlyCopyLines(null)).toEqual(['Checking whether the only copy of its work goes too…']);
  });

  it('says one line for each: the task, its subtasks, and what was not read', () => {
    const lines = onlyCopyLines({ own: true, unpushed: false, subtasks: 1, unread: true });
    expect(lines).toHaveLength(3);
    expect(onlyCopyLines({ own: false, unpushed: true, subtasks: 0, unread: false })).toEqual([
      'A sandbox of this task holds work that is not on the forge: commits that were not pushed, or files that were not committed. That work goes too. You cannot get it back.',
    ]);
    expect(lines[1]).toBe('The only copy of the work of 1 subtask goes too.');
  });

  it('is there in French', () => {
    registerTestCatalog('fr');
    expect(onlyCopyLines({ own: false, unpushed: false, subtasks: 2, unread: false })).toEqual(['La seule copie du travail de 2 sous-tâches part aussi.']);
    registerTestCatalog();
  });
});
