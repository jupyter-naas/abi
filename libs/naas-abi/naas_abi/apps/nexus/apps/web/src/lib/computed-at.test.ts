import { describe, expect, it } from 'vitest';
import { createFormatter } from 'next-intl';
import type { Formatter } from '@/i18n/format';
import { computedAgo } from './computed-at';

const NOW = Date.parse('2026-12-02T12:00:00Z');
const en = createFormatter({ locale: 'en', timeZone: 'UTC' }) as Formatter;
const fr = createFormatter({ locale: 'fr', timeZone: 'UTC' }) as Formatter;

describe('computed N min ago', () => {
  it('says how old a server count is, in the page’s language', () => {
    expect(computedAgo(en, '2026-12-02T11:56:00+00:00', NOW)).toBe('4 minutes ago');
    expect(computedAgo(en, '2026-12-02T09:00:00+00:00', NOW)).toBe('3 hours ago');
    expect(computedAgo(en, '2026-11-29T10:00:00+00:00', NOW)).toBe('3 days ago');
    expect(computedAgo(fr, '2026-12-02T11:56:00+00:00', NOW)).toBe('il y a 4 minutes');
  });

  it('never says a count is from the future', () => {
    expect(computedAgo(en, '2026-12-02T12:00:30+00:00', NOW)).toBe('now');
  });

  it('says nothing without a readable date', () => {
    expect(computedAgo(en, null, NOW)).toBeNull();
    expect(computedAgo(en, 'not a date', NOW)).toBeNull();
  });
});
