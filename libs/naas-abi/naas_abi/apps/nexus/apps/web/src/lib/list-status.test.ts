import { describe, expect, it } from 'vitest';
import { countBadge, listStatus } from './list-status';

describe('listStatus (#2064)', () => {
  it('is loading while the first read is in flight, whatever it holds', () => {
    expect(listStatus({ loading: true, count: 0 })).toBe('loading');
    expect(listStatus({ loading: true, count: 3 })).toBe('loading');
  });

  it('says the read failed instead of empty', () => {
    expect(listStatus({ loading: false, error: 'Could not load the agents.', count: 0 })).toBe('error');
  });

  it('is empty only once the read answered with no item', () => {
    expect(listStatus({ loading: false, count: 0 })).toBe('empty');
    expect(listStatus({ loading: false, error: null, count: 2 })).toBe('ready');
  });

  it('a read again shows loading, not the last error', () => {
    expect(listStatus({ loading: true, error: 'Timed out', count: 0 })).toBe('loading');
  });
});

describe('countBadge (#2064)', () => {
  it('shows the final count only', () => {
    expect(countBadge('ready', 41, 'agent')).toBe('41 agents');
    expect(countBadge('ready', 1, 'agent')).toBe('1 agent');
    expect(countBadge('empty', 0, 'entry', 'entries')).toBe('0 entries');
  });

  it('shows no number while loading or after a failure', () => {
    expect(countBadge('loading', 38, 'agent')).toBeUndefined();
    expect(countBadge('error', 0, 'agent')).toBeUndefined();
  });
});
