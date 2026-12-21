import { describe, expect, it } from 'vitest';
import { createFormatter } from 'next-intl';
import type { Formatter } from '@/i18n/format';
import { testTranslator } from '@/i18n/testing';
import { activityLevel, calendarLayout, dayTooltip, weekdayLabels } from './calendar';

const en = createFormatter({ locale: 'en', timeZone: 'UTC' }) as Formatter;
const fr = createFormatter({ locale: 'fr', timeZone: 'UTC' }) as Formatter;

describe('account usage calendar', () => {
  it('puts Mondays at the top and Sundays at the bottom of each week', () => {
    const { columns, cells } = calendarLayout([
      { date: '2026-12-04', events: 0 },
      { date: '2026-12-05', events: 1 },
      { date: '2026-12-06', events: 12 },
      { date: '2026-12-07', events: 3 },
    ], en);
    expect(columns).toBe(2);
    expect(cells.map(({ column, row }) => [column, row])).toEqual([[0, 4], [0, 5], [0, 6], [1, 0]]);
  });

  it('has a zero level and four positive levels', () => {
    expect([0, 1, 4, 8, 12].map((n) => activityLevel(n, 12))).toEqual([0, 1, 2, 3, 4]);
    expect(activityLevel(0, 0)).toBe(0);
    const tip = dayTooltip({ date: '2026-12-03', events: 12 }, en);
    expect(testTranslator('en')(tip.key as never, tip.values as never)).toBe('12 events on December 3, 2026');
    const fr1 = dayTooltip({ date: '2026-12-03', events: 1 }, fr);
    expect(testTranslator('fr')(fr1.key as never, fr1.values as never)).toBe('1 événement le 3 décembre 2026');
  });

  it('names the weekdays and months in the page’s language', () => {
    expect(weekdayLabels(en).map(([, label]) => label)).toEqual(['Mon', 'Wed', 'Fri', 'Sun']);
    expect(calendarLayout([{ date: '2026-12-01', events: 0 }], fr).months[0].label).toBe('déc.');
  });
});
