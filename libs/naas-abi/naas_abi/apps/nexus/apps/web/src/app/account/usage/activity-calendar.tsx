import { activityLevel, calendarLayout, dayTooltip, type UsageDay } from './calendar';
import './usage.css';

const LEVELS = ['bg-muted', 'bg-primary/25', 'bg-primary/50', 'bg-primary/75', 'bg-primary'];

export function ActivityCalendar({ days }: { days: UsageDay[] }) {
  const { columns, cells, months } = calendarLayout(days);
  const maximum = Math.max(0, ...days.map((day) => day.events));
  return (
    <div className="usage-calendar-scroll" tabIndex={0} aria-label="Daily activity over the last year">
      <div className="usage-calendar-content">
        <div className="usage-calendar" style={{ gridTemplateColumns: `32px repeat(${columns}, 12px)` }}>
          {months.map(({ column, label }) => (
            <span className="usage-calendar-month" key={column} style={{ gridColumn: `${column + 2} / span 3`, gridRow: 1 }}>
              {label}
            </span>
          ))}
          {[[1, 'Mon'], [3, 'Wed'], [5, 'Fri']].map(([row, label]) => (
            <span className="usage-calendar-day" key={label} style={{ gridColumn: 1, gridRow: Number(row) + 2 }}>
              {label}
            </span>
          ))}
          {cells.map((day) => {
            const tooltip = dayTooltip(day);
            return (
              <span
                key={day.date}
                className={`usage-calendar-cell ${LEVELS[activityLevel(day.events, maximum)]}`}
                style={{ gridColumn: day.column + 2, gridRow: day.row + 2 }}
                role="img"
                aria-label={tooltip}
                title={tooltip}
              />
            );
          })}
        </div>
        <div className="usage-calendar-legend text-xs text-muted-foreground" aria-label="Activity intensity">
          Less
          {LEVELS.map((level) => <span key={level} className={`usage-calendar-cell ${level}`} aria-hidden />)}
          More
        </div>
      </div>
    </div>
  );
}
