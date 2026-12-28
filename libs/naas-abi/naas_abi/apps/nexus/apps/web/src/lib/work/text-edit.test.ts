import { describe, expect, it, vi } from 'vitest';

import { WorkApiError } from './api';
import { editBase, keepMine, saveText, takeTheirs } from './text-edit';
import { fakeDetail, fakeTask } from './work.testkit';

const stale = (edits: Record<string, number>) =>
  new WorkApiError('conflict', 409, 'Someone changed it since you read it', { code: 'CONFLICT', version: 5, edits });

describe('the stale-edit flow', () => {
  it('sends the edit count the edit started from', async () => {
    const saved = fakeTask(7, { description: 'mine', edits: { description: 3 } });
    const api = { updateTask: vi.fn(async () => saved), task: vi.fn() };
    const outcome = await saveText(api, 7, 'description', 'mine', 2);
    expect(api.updateTask).toHaveBeenCalledWith(7, { description: 'mine', versions: { description: 2 } });
    expect(outcome).toEqual({ kind: 'saved', task: saved });
    expect(api.task).not.toHaveBeenCalled();
  });

  it('on a 409 reads the stored text; keep mine saves again from its count', async () => {
    const theirs = fakeTask(7, { description: 'theirs', edits: { description: 3 }, version: 5 });
    const mine = fakeTask(7, { description: 'mine', edits: { description: 4 }, version: 6 });
    const api = {
      updateTask: vi.fn().mockRejectedValueOnce(stale({ description: 3 })).mockResolvedValueOnce(mine),
      task: vi.fn(async () => fakeDetail(theirs)),
    };
    const first = await saveText(api, 7, 'description', 'mine', 2);
    expect(first.kind).toBe('stale');
    if (first.kind !== 'stale') return;
    expect(first.stored.description).toBe('theirs');
    // The whole read of the refusal: its history names who saved it.
    expect(first.read).toEqual(fakeDetail(theirs));
    expect(first.base).toBe(3);

    const second = await keepMine(api, 7, 'description', 'mine', first);
    expect(api.updateTask).toHaveBeenLastCalledWith(7, { description: 'mine', versions: { description: 3 } });
    expect(second).toEqual({ kind: 'saved', task: mine });
  });

  it('take theirs gives the stored text and the count a new edit starts from', async () => {
    const theirs = fakeTask(7, { title: 'Their title', edits: { title: 1 } });
    const api = { updateTask: vi.fn().mockRejectedValue(stale({ title: 1 })), task: vi.fn(async () => fakeDetail(theirs)) };
    const outcome = await saveText(api, 7, 'title', 'My title', 0);
    if (outcome.kind !== 'stale') throw new Error('not stale');
    expect(takeTheirs('title', outcome)).toEqual({ text: 'Their title', base: 1 });
  });

  it('takes the count of the refusal when the read is older', async () => {
    const api = {
      updateTask: vi.fn().mockRejectedValue(stale({ description: 9 })),
      task: vi.fn(async () => fakeDetail(fakeTask(7, { edits: { description: 8 } }))),
    };
    const outcome = await saveText(api, 7, 'description', 'x', 1);
    expect(outcome.kind === 'stale' && outcome.base).toBe(9);
  });

  it('lets any other refusal through', async () => {
    const api = { updateTask: vi.fn().mockRejectedValue(new WorkApiError('forbidden', 403, 'no')), task: vi.fn() };
    await expect(saveText(api, 7, 'description', 'x', 0)).rejects.toMatchObject({ kind: 'forbidden' });
    expect(api.task).not.toHaveBeenCalled();
  });

  it('starts from 0 for a field never edited', () => {
    expect(editBase(fakeTask(1), 'title')).toBe(0);
  });
});
