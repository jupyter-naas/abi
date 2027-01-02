import { describe, expect, it } from 'vitest';
import { testFormatter } from '@/i18n/testing';
import { dateTime, duration, fileSize, formatter, isoDateTime, mediumDate, parseDate, relativeTime, shortDate } from './format';

const en = testFormatter();
const fr = testFormatter('fr');
const NOW = Date.UTC(2026, 11, 21, 12, 0, 0);
// Intl separates with narrow and regular no-break spaces: compare on plain spaces.
const plain = (text: string) => text.replace(/[\u00a0\u202f]/g, ' ');

describe('formatting in the page’s language (#2138)', () => {
  it('reads the API’s dates, naive ones as UTC', () => {
    expect(parseDate('2026-12-21T10:00:00')?.toISOString()).toBe('2026-12-21T10:00:00.000Z');
    expect(parseDate('2026-12-21T10:00:00+01:00')?.toISOString()).toBe('2026-12-21T09:00:00.000Z');
    expect(parseDate('not a date')).toBeNull();
    expect(parseDate(null)).toBeNull();
  });

  it('says how long ago, in the language', () => {
    expect(relativeTime(en, '2026-12-21T11:57:00Z', NOW)).toBe('3 minutes ago');
    expect(relativeTime(fr, '2026-12-21T11:57:00Z', NOW)).toBe('il y a 3 minutes');
    expect(relativeTime(fr, '2026-12-19T12:00:00Z', NOW)).toBe('il y a 2 jours');
    expect(relativeTime(en, null, NOW)).toBe('');
  });

  it('writes dates the way the language does', () => {
    expect(shortDate(en, '2026-12-21T10:00:00Z')).toBe('Dec 21');
    expect(shortDate(fr, '2026-12-21T10:00:00Z')).toBe('21 déc.');
    expect(mediumDate(fr, '2026-12-21T10:00:00Z')).toBe('21 déc. 2026');
    expect(plain(dateTime(en, '2026-12-21T15:04:00Z'))).toBe('Dec 21, 2026, 3:04 PM');
    expect(plain(dateTime(fr, '2026-12-21T15:04:00Z'))).toBe('21 déc. 2026, 15:04');
  });

  it('writes an ISO date and time, in the reader’s time zone', () => {
    expect(isoDateTime(new Date(2026, 0, 5, 9, 4, 59))).toBe('2026-01-05 09:04');
    expect(isoDateTime(new Date(2026, 11, 21, 0, 0).toISOString())).toBe('2026-12-21 00:00');
    expect(isoDateTime('not a date')).toBe('');
    expect(isoDateTime(null)).toBe('');
  });

  it('writes sizes and durations with the language’s units and decimal mark', () => {
    expect(plain(fileSize(en, 1_250_000))).toBe('1.3 MB');
    expect(plain(fileSize(fr, 1_250_000))).toBe('1,3 Mo');
    expect(plain(fileSize(en, 512))).toBe('512 byte');
    expect(plain(duration(en, 350))).toBe('350ms');
    expect(plain(duration(fr, 1500))).toBe('1,5s');
    expect(plain(duration(en, 180_000))).toBe('3m');
    expect(duration(en, undefined)).toBe('');
  });

  it('gives code outside components the formatter of a language', () => {
    expect(plain(formatter('fr').number(1234.5))).toBe('1 234,5');
    expect(formatter('en-XA').number(1234.5)).toBe('1,234.5');
  });
});
