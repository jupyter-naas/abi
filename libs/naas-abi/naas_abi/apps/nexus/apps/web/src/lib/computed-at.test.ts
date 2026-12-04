import { describe, expect, it } from 'vitest';
import { computedAgo, computedNote } from './computed-at';

const NOW = Date.parse('2026-12-02T12:00:00Z');

describe('computed N min ago', () => {
  it('says how old a server count is', () => {
    expect(computedAgo('2026-12-02T11:59:40+00:00', NOW)).toBe('just now');
    expect(computedAgo('2026-12-02T11:56:00+00:00', NOW)).toBe('4 min ago');
    expect(computedAgo('2026-12-02T09:00:00+00:00', NOW)).toBe('3 h ago');
    expect(computedAgo('2026-12-01T10:00:00+00:00', NOW)).toBe('1 day ago');
    expect(computedAgo('2026-11-29T10:00:00+00:00', NOW)).toBe('3 days ago');
  });

  it('says nothing without a readable date', () => {
    expect(computedAgo(null, NOW)).toBeNull();
    expect(computedAgo('not a date', NOW)).toBeNull();
    expect(computedNote(undefined, NOW)).toBeNull();
    expect(computedNote('2026-12-02T11:56:00Z', NOW)).toBe('Counts computed 4 min ago');
  });
});
