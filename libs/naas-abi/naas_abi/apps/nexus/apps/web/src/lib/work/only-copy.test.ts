// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { registerTestCatalog } from '@/i18n/testing';
import { WorkApiError } from './api';
import { onlyCopyLines, readOnlyCopies, warns } from './only-copy';
import { fakeLanding } from './work.testkit';
import type { TaskLandingState } from './types';

registerTestCatalog();

type Answer = 'only' | 'landed' | 'none' | Error | 'never';

function api(answers: Record<number, Answer>) {
  return {
    landing: vi.fn(async (id: number): Promise<TaskLandingState> => {
      const answer = answers[id];
      if (answer instanceof Error) throw answer;
      if (answer === 'never') return new Promise<never>(() => {});
      const landing = answer === 'none' ? null : fakeLanding(id, { status: 'landed', nothing: answer === 'only' ? 'no_repository' : null });
      return { task_id: id, landing, pull_request: null, opening: false, starting: false };
    }),
  };
}

const gone = new WorkApiError('not_found', 404, 'No task');
const down = new WorkApiError('unavailable', 503, 'No answer');
const forbidden = new WorkApiError('forbidden', 403, 'Access denied');

describe('readOnlyCopies', () => {
  it('counts the task and its subtasks that finished with nothing to land', async () => {
    const copies = await readOnlyCopies(api({ 1: 'only', 2: 'only', 3: 'landed', 4: 'only', 5: 'none' }), { id: 1, subtask_ids: [2, 3, 4, 5] });
    expect(copies).toEqual({ own: true, subtasks: 2, unread: false });
  });

  it('finds nothing to say of tasks that landed or never did', async () => {
    const copies = await readOnlyCopies(api({ 1: 'landed', 2: 'none' }), { id: 1, subtask_ids: [2] });
    expect(warns(copies)).toBe(false);
    expect(onlyCopyLines(copies)).toEqual([]);
  });

  it.each([down, forbidden, gone])('says that it did not read the task (%s)', async (error) => {
    expect(await readOnlyCopies(api({ 1: error }), { id: 1, subtask_ids: [] })).toEqual({ own: false, subtasks: 0, unread: true });
  });

  it('keeps what it read when one subtask is not read, and passes over a deleted one', async () => {
    expect(await readOnlyCopies(api({ 1: 'only', 2: down, 3: gone }), { id: 1, subtask_ids: [2, 3] })).toEqual({ own: true, subtasks: 0, unread: true });
    expect(await readOnlyCopies(api({ 1: 'only', 3: gone }), { id: 1, subtask_ids: [3] })).toEqual({ own: true, subtasks: 0, unread: false });
  });

  it('does not wait for ever', async () => {
    expect(await readOnlyCopies(api({ 1: 'never' }), { id: 1, subtask_ids: [] }, 5)).toEqual({ own: false, subtasks: 0, unread: true });
  });
});

describe('onlyCopyLines', () => {
  it('says that it is still being read', () => {
    expect(onlyCopyLines(null)).toEqual(['Checking whether the only copy of its work goes too…']);
  });

  it('says one line for each: the task, its subtasks, and what was not read', () => {
    const lines = onlyCopyLines({ own: true, subtasks: 1, unread: true });
    expect(lines).toHaveLength(3);
    expect(lines[1]).toBe('The only copy of the work of 1 subtask goes too.');
  });

  it('is there in French', () => {
    registerTestCatalog('fr');
    expect(onlyCopyLines({ own: false, subtasks: 2, unread: false })).toEqual(['La seule copie du travail de 2 sous-tâches part aussi.']);
    registerTestCatalog();
  });
});
