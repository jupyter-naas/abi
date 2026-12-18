import { beforeEach, describe, expect, it, vi } from 'vitest';

const memory = new Map<string, string>();
vi.mock('@/lib/safe-storage', () => ({
  getSafeStorage: () => ({
    getItem: (key: string) => memory.get(key) ?? null,
    setItem: (key: string, value: string) => memory.set(key, value),
    removeItem: (key: string) => memory.delete(key),
    backend: 'memory',
  }),
}));

import { readWatched, useArchiveJobsStore, WATCHED_ARCHIVES_KEY } from './archive-jobs';

beforeEach(() => {
  vi.stubGlobal('window', globalThis);
  memory.clear();
  useArchiveJobsStore.setState({ watched: [], attended: [] });
});

describe('the archives this browser watches', () => {
  it('keeps them in the browser storage, each once, and forgets the last', () => {
    const { watch, unwatch } = useArchiveJobsStore.getState();
    watch('a');
    watch('b');
    watch('a');
    expect(useArchiveJobsStore.getState().watched).toEqual(['a', 'b']);
    expect(JSON.parse(memory.get(WATCHED_ARCHIVES_KEY) ?? '[]')).toEqual(['a', 'b']);
    unwatch('a');
    unwatch('b');
    expect(memory.has(WATCHED_ARCHIVES_KEY)).toBe(false);
  });

  it('marks the ones a dialog shows, in memory only', () => {
    const { attend, release } = useArchiveJobsStore.getState();
    attend('a');
    attend('a');
    expect(useArchiveJobsStore.getState().attended).toEqual(['a']);
    release('a');
    expect(useArchiveJobsStore.getState().attended).toEqual([]);
    expect(memory.size).toBe(0);
  });

  it('reads what storage holds, whatever it holds', () => {
    expect(readWatched(null)).toEqual([]);
    expect(readWatched('not json')).toEqual([]);
    expect(readWatched('{"a":1}')).toEqual([]);
    expect(readWatched('["a", 2, "b"]')).toEqual(['a', 'b']);
  });
});
