import type { Formatter } from '@/i18n/format';
import { msg, type Message } from '@/i18n/message';

export interface UsageDay {
  date: string;
  events: number;
}

const DAY_MS = 86400000;

const mondayRow = (date: Date) => (date.getUTCDay() + 6) % 7;

/** Date labels are already local calendar dates. UTC arithmetic keeps them as written. */
function dateOf(label: string): Date {
  return new Date(`${label}T00:00:00Z`);
}

export function activityLevel(events: number, maximum: number): number {
  return events > 0 && maximum > 0 ? Math.min(4, Math.ceil((events / maximum) * 4)) : 0;
}

/** The calendar's weeks and the month labels above them, written in the page's language. */
export function calendarLayout(days: UsageDay[], format: Formatter) {
  if (!days.length) return { columns: 0, cells: [], months: [] };
  const first = dateOf(days[0].date);
  const monday = first.getTime() - mondayRow(first) * DAY_MS;
  const cells = days.map((day) => {
    const date = dateOf(day.date);
    return {
      ...day,
      column: Math.floor((date.getTime() - monday) / (7 * DAY_MS)),
      row: mondayRow(date),
    };
  });
  const months: { column: number; label: string }[] = [];
  for (const cell of cells) {
    const date = dateOf(cell.date);
    if (date.getUTCDate() === 1 || cell === cells[0]) {
      const previous = months.at(-1);
      const label = format.dateTime(date, { month: 'short', timeZone: 'UTC' });
      // The first month may occupy only a few days; keep the next month's label.
      if (previous && cell.column - previous.column < 3) months.pop();
      months.push({ column: cell.column, label });
    }
  }
  return { columns: cells[cells.length - 1].column + 1, cells, months };
}

/** A day's tip, "12 events on December 3, 2026": its date as the language writes it. */
export function dayTooltip(day: UsageDay, format: Formatter): Message {
  const date = format.dateTime(dateOf(day.date), { month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
  return msg('account.usage.dayTooltip', { count: day.events, date });
}

/** The weekday labels of rows 0, 2, 4 and 6 (Mon, Wed, Fri, Sun), in the page's language. */
export function weekdayLabels(format: Formatter): [number, string][] {
  // 2024-01-01 was a Monday.
  return [0, 2, 4, 6].map((row) => [row, format.dateTime(new Date(Date.UTC(2024, 0, 1 + row)), { weekday: 'short', timeZone: 'UTC' })]);
}
