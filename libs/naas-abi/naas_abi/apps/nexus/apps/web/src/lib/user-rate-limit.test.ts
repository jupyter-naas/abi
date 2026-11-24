import { describe, expect, it } from 'vitest';

import { limitFromEnv, UserRateLimit } from './user-rate-limit';

describe('UserRateLimit', () => {
  it('lets a user start at most its limit in a window, then says when to retry', () => {
    let now = 0;
    const limit = new UserRateLimit('test', 2, 60_000, () => now);

    expect(limit.take('ada')).toEqual({ ok: true });
    now = 10_000;
    expect(limit.take('ada')).toEqual({ ok: true });
    expect(limit.take('ada')).toEqual({ ok: false, retryAfter: 50 });
    // Another user has a window of their own.
    expect(limit.take('bob')).toEqual({ ok: true });

    now = 60_000; // the first start left the window
    expect(limit.take('ada')).toEqual({ ok: true });
    expect(limit.take('ada').ok).toBe(false);
  });

  it('does not count a refused start', () => {
    let now = 0;
    const limit = new UserRateLimit('test', 1, 1_000, () => now);
    limit.take('ada');
    for (let i = 0; i < 5; i += 1) expect(limit.take('ada').ok).toBe(false);
    now = 1_000;
    expect(limit.take('ada').ok).toBe(true);
  });

  it('has no limit at 0', () => {
    const limit = new UserRateLimit('test', 0);
    for (let i = 0; i < 100; i += 1) expect(limit.take('ada').ok).toBe(true);
  });

  it('reads its limit from the environment, with a default', () => {
    expect(limitFromEnv('NEXUS_TEST_UNSET_LIMIT', 7)).toBe(7);
    process.env.NEXUS_TEST_LIMIT = '3';
    expect(limitFromEnv('NEXUS_TEST_LIMIT', 7)).toBe(3);
    process.env.NEXUS_TEST_LIMIT = 'lots';
    expect(limitFromEnv('NEXUS_TEST_LIMIT', 7)).toBe(7);
    delete process.env.NEXUS_TEST_LIMIT;
  });
});
