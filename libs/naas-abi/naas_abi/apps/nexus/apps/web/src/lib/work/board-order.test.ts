import { describe, expect, it } from 'vitest';

import { columnOrder, neighbours, readBoardOrder, rememberBoardOrder } from './board-order';
import { FAKE_DEFINITION, fakeTask } from './work.testkit';

function memory() {
  const items = new Map<string, string>();
  return { getItem: (key: string) => items.get(key) ?? null, setItem: (key: string, value: string) => void items.set(key, value) };
}

describe('the board order', () => {
  it('is saved for a workspace and read back', () => {
    const store = memory();
    rememberBoardOrder('ws', [3, 1, 2], store);
    expect(readBoardOrder('ws', store)).toEqual([3, 1, 2]);
    expect(readBoardOrder('other', store)).toBeNull();
  });

  it('reads nothing from a broken value', () => {
    const store = memory();
    store.setItem('work.board.order.ws', '{"not":"a list"}');
    expect(readBoardOrder('ws', store)).toBeNull();
  });

  it('gives the previous and next task, null at the ends', () => {
    expect(neighbours([3, 1, 2], 1)).toEqual({ previous: 3, next: 2 });
    expect(neighbours([3, 1, 2], 3)).toEqual({ previous: null, next: 1 });
    expect(neighbours([3, 1, 2], 9)).toEqual({ previous: null, next: null });
    expect(neighbours(null, 1)).toEqual({ previous: null, next: null });
  });

  it("falls back on the board's own order: column, then rank", () => {
    const tasks = [
      fakeTask(1, { stage: 'qa', rank: 1 }),
      fakeTask(2, { stage: 'incoming', rank: 2 }),
      fakeTask(3, { stage: 'incoming', rank: 1 }),
      fakeTask(4, { stage: 'scoping', archived_at: '2026-12-01T00:00:00Z' }),
    ];
    expect(columnOrder(tasks, () => FAKE_DEFINITION)).toEqual([3, 2, 1]);
  });
});
