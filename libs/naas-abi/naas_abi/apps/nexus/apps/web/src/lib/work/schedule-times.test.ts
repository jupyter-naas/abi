// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { registerTestCatalog } from '@/i18n/testing';
import { cronOfForm, sameTimes, timesFormOf, timesWords, zoneWords, type TimesForm } from './schedule-times';

registerTestCatalog();

describe('the words of an expression', () => {
  it.each([
    ['0 7 * * *', 'Every day at 07:00', 'day'],
    ['0 7 * * 1-5', 'Every weekday at 07:00', 'weekday'],
    ['0 6 * * 1', 'Every Monday at 06:00', 'week'],
    ['0 6 * * 1,4', 'Every Monday and Thursday at 06:00', 'week'],
    ['0 6 1 * *', 'Day 1 of each month at 06:00', 'month'],
    ['0 9,17 * * *', 'Every day at 09:00 and 17:00', 'cron'],
    ['30 6,9,12,18 * * *', 'Every day at 06:30, 09:30, 12:30 and 18:30', 'cron'],
    ['0 9-18 * * *', 'Every hour, 09:00 to 18:00', 'cron'],
    ['0 9-18 * * 1-5', 'Every hour on weekdays, 09:00 to 18:00', 'cron'],
    ['0 9-18 * * 6,0', 'Every hour on Saturday and Sunday, 09:00 to 18:00', 'cron'],
    ['0 * * * *', 'Every hour', 'cron'],
    ['15 * * * *', 'Every hour, at minute 15', 'cron'],
    ['*/15 * * * *', 'Every 15 minutes', 'cron'],
    ['@hourly', 'Every hour', 'cron'],
    ['@daily', 'Every day at 00:00', 'day'],
    ['@weekly', 'Every Sunday at 00:00', 'week'],
    ['@monthly', 'Day 1 of each month at 00:00', 'month'],
  ])('%s is "%s"', (cron, words, choice) => {
    expect(timesWords(cron)).toBe(words);
    expect(timesFormOf(cron).choice).toBe(choice);
  });

  it.each([
    ['00 07 * * mon-fri', 'Every weekday at 07:00'],
    [' 0  7 * * 1,2,3,4,5 ', 'Every weekday at 07:00'],
    ['0 7 * * MON-Fri', 'Every weekday at 07:00'],
    ['0 6 * * 7', 'Every Sunday at 06:00'],
    ['0 6 * * 0,7', 'Every Sunday at 06:00'],
    ['0 6 * * 5-7', 'Every Friday, Saturday and Sunday at 06:00'],
    ['0 6 * * sun,wed', 'Every Wednesday and Sunday at 06:00'],
    ['0 7 * * 0-6', 'Every day at 07:00'],
    ['0 7 * jan-dec *', 'Every day at 07:00'],
    ['0,15,30,45 * * * *', 'Every 15 minutes'],
    ['0/30 * * * *', 'Every 30 minutes'],
    ['* * * * *', 'Every minute'],
    ['0 9,10,11 * * *', 'Every hour, 09:00 to 11:00'],
    // Neither day field starts with a star, so one of them is enough, and each day is one of 1-31.
    ['0 7 1-31 * 1', 'Every day at 07:00'],
  ])('reads what %s means, not how it is written', (cron, words) => {
    expect(timesWords(cron)).toBe(words);
  });

  it.each([
    // The day of the month or the day of the week: one is enough, and no sentence says it short.
    '0 0 1 * 1',
    '0 0 */2 * 1',
    '*/7 * * * *',
    '0 0 1 jan *',
    '@yearly',
    '@annually',
    '0 0 1,15 * *',
    '0 7 * 6-8 *',
    '0 6,8,10,12,14 * * *',
    '0 9,17 * * 1-5',
    '5,10 7 * * *',
    '*/15 9-18 * * *',
    '0 * * * 1-5',
    // Texts that the service refuses.
    '@reboot',
    '',
    '0 7 * *',
    '0 7 * * * *',
    '0 24 * * *',
    '0 7 * * fri-mon',
    '0 7 * * 8',
    '0 7,, * * *',
    '*/0 * * * *',
    '0 7 * * monday',
    '٠ 7 * * *',
  ])('leaves %j as it is', (cron) => {
    expect(timesWords(cron)).toBeNull();
    expect(timesFormOf(cron).choice).toBe('cron');
  });

  it('says the zone by its city, or as it is', () => {
    expect(zoneWords('Europe/Paris')).toBe('Paris time');
    expect(zoneWords('America/Argentina/Buenos_Aires')).toBe('Buenos Aires time');
    expect(zoneWords('UTC')).toBe('UTC');
    expect(zoneWords('Etc/GMT+1')).toBe('Etc/GMT+1');
  });
});

describe('the form', () => {
  const form: TimesForm = { choice: 'day', time: '07:05', days: [4, 1, 0], date: '31' };

  it('writes the expression of each choice, and nothing while a part is missing', () => {
    expect(cronOfForm(form)).toBe('5 7 * * *');
    expect(cronOfForm({ ...form, choice: 'weekday' })).toBe('5 7 * * 1-5');
    expect(cronOfForm({ ...form, choice: 'week' })).toBe('5 7 * * 0,1,4');
    expect(cronOfForm({ ...form, choice: 'month' })).toBe('5 7 31 * *');
    expect(cronOfForm({ ...form, time: '' })).toBe('');
    expect(cronOfForm({ ...form, choice: 'week', days: [] })).toBe('');
    for (const date of ['', '0', '32', '1.5', 'x']) expect(cronOfForm({ ...form, choice: 'month', date })).toBe('');
  });

  it('reads back what it writes', () => {
    for (const choice of ['day', 'weekday', 'week', 'month'] as const) {
      const cron = cronOfForm({ ...form, choice });
      expect(timesFormOf(cron)).toMatchObject({ choice, time: '07:05' });
      expect(cronOfForm(timesFormOf(cron))).toBe(cron);
    }
  });

  it('keeps the parts that an expression does not say', () => {
    expect(timesFormOf('0 6 * * *', form)).toEqual({ ...form, choice: 'day', time: '06:00' });
    expect(timesFormOf('0 9-18 * * *', form)).toEqual({ ...form, choice: 'cron' });
  });

  it('compares what two expressions mean', () => {
    expect(sameTimes('00 07 * * mon-fri', '0 7 * * 1-5')).toBe(true);
    expect(sameTimes('@daily', '0 0 * * *')).toBe(true);
    expect(sameTimes('0 0 1 * 1', '0 0 1 * 1')).toBe(true);
    expect(sameTimes('0 0 1 * 1', '0 0 1 * *')).toBe(false);
    expect(sameTimes('0 7 * * *', '0 7 * * 1-5')).toBe(false);
    expect(sameTimes('nonsense', 'other')).toBe(false);
  });
});
