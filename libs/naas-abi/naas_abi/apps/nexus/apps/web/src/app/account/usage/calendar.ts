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

export function calendarLayout(days: UsageDay[]) {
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
      const label = date.toLocaleDateString(undefined, { month: 'short', timeZone: 'UTC' });
      // The first month may occupy only a few days; keep the next month's label.
      if (previous && cell.column - previous.column < 3) months.pop();
      months.push({ column: cell.column, label });
    }
  }
  return { columns: cells[cells.length - 1].column + 1, cells, months };
}

export function dayTooltip(day: UsageDay): string {
  const date = dateOf(day.date).toLocaleDateString(undefined, {
    month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC',
  });
  return `${day.events.toLocaleString()} ${day.events === 1 ? 'event' : 'events'} on ${date}`;
}
