import { describe, expect, it } from 'vitest';
import { activityLevel, calendarLayout, dayTooltip } from './calendar';

describe('account usage calendar', () => {
  it('puts Mondays at the top and Sundays at the bottom of each week', () => {
    const { columns, cells } = calendarLayout([
      { date: '2026-12-04', events: 0 },
      { date: '2026-12-05', events: 1 },
      { date: '2026-12-06', events: 12 },
      { date: '2026-12-07', events: 3 },
    ]);
    expect(columns).toBe(2);
    expect(cells.map(({ column, row }) => [column, row])).toEqual([[0, 4], [0, 5], [0, 6], [1, 0]]);
  });

  it('has a zero level and four positive levels', () => {
    expect([0, 1, 4, 8, 12].map((n) => activityLevel(n, 12))).toEqual([0, 1, 2, 3, 4]);
    expect(activityLevel(0, 0)).toBe(0);
    expect(dayTooltip({ date: '2026-12-03', events: 12 })).toContain('12 events');
  });
});
