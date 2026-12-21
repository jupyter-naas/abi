import { describe, expect, it } from 'vitest';
import { createFormatter } from 'next-intl';
import type { Formatter } from '@/i18n/format';
import { formatBucket, formatDateTime, formatDuration, formatNumber, safeTimeZone } from './format';

const en = createFormatter({ locale: 'en', timeZone: 'UTC' }) as Formatter;
const fr = createFormatter({ locale: 'fr', timeZone: 'UTC' }) as Formatter;
const plain = (text: string) => text.replace(/[\u00a0\u202f]/g, ' ');

describe('formatBucket', () => {
  it('labels an hourly bucket by its wall-clock hour, never shifted to the browser timezone', () => {
    expect(formatBucket(fr, '2026-11-19T00', 'hour')).toBe('00:00');
    expect(formatBucket(fr, '2026-11-19T23', 'hour')).toBe('23:00');
    expect(formatBucket(en, '2026-11-19T07', 'hour', true)).toMatch(/19.*07:00/);
  });

  it('labels a daily bucket by its day, in the page’s language', () => {
    expect(formatBucket(en, '2026-11-01', 'day')).toBe('Nov 1');
    expect(formatBucket(fr, '2026-11-01', 'day')).toBe('1 nov.');
  });

  it('leaves an unknown bucket as is', () => {
    expect(formatBucket(en, 'week-47', 'day')).toBe('week-47');
  });
});

describe('times in the organization timezone', () => {
  it('formats in the given IANA timezone', () => {
    const iso = '2026-11-19T23:30:00Z';
    expect(formatDateTime(en, iso, 'Asia/Tokyo')).toMatch(/20/); // Nov 20, 08:30 in Tokyo
    expect(formatDateTime(en, iso, 'UTC')).toMatch(/19/);
  });

  it('ignores an unknown timezone name', () => {
    expect(safeTimeZone('Not/AZone')).toBeUndefined();
    expect(safeTimeZone('Europe/Paris')).toBe('Europe/Paris');
    expect(safeTimeZone(null)).toBeUndefined();
  });
});

describe('figures in the page’s language', () => {
  it('writes durations and counts with the language’s units and decimal mark', () => {
    expect(plain(formatDuration(en, 3900))).toBe('1h 5m');
    expect(formatDuration(en, 0)).toBe('—');
    expect(plain(formatNumber(en, 1250))).toBe('1.3K');
    expect(plain(formatNumber(fr, 1250))).toBe('1,3 k');
  });
});
