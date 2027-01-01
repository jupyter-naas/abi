'use client';

/**
 * How long ago a task changed: "4 min", "3 hr", "2 days", then its date. Every one on the page reads
 * one clock that ticks each minute, so a board of 1,000 cards has one timer.
 */
import { useSyncExternalStore } from 'react';
import { useFormatter } from 'next-intl';
import { dateTime, parseDate, shortDate, type Formatter } from '@/i18n/format';

const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;

const readers = new Set<() => void>();
let timer: ReturnType<typeof setInterval> | null = null;

function subscribe(reader: () => void): () => void {
  readers.add(reader);
  timer ??= setInterval(() => readers.forEach((notify) => notify()), MINUTE);
  return () => {
    readers.delete(reader);
    if (readers.size === 0 && timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  };
}

const minuteNow = () => Math.floor(Date.now() / MINUTE);

/** The time between `value` and `now`, in its largest unit; a date after a week. */
export function sinceText(format: Formatter, value: string | null | undefined, now: number): string {
  const date = parseDate(value);
  if (!date) return '';
  const unit = (count: number, name: string) => format.number(count, { style: 'unit', unit: name, unitDisplay: 'short', maximumFractionDigits: 0 });
  // At least a minute: a change just made is not "0 min" old, and a clock behind the server's is not negative.
  const past = Math.max(MINUTE, now - date.getTime());
  if (past < 60 * MINUTE) return unit(Math.floor(past / MINUTE), 'minute');
  if (past < DAY) return unit(Math.floor(past / (60 * MINUTE)), 'hour');
  if (past < 7 * DAY) return unit(Math.floor(past / DAY), 'day');
  return shortDate(format, date);
}

/** The minute now, as a number that grows by one each minute: for other words that depend on the time. */
export function useMinute(): number {
  return useSyncExternalStore(subscribe, minuteNow, minuteNow);
}

export function Since({ at, className }: { at: string | null | undefined; className?: string }) {
  const format = useFormatter();
  const minute = useMinute();
  if (!at) return null;
  return (
    <time dateTime={at} title={dateTime(format, at)} className={className}>
      {sinceText(format, at, (minute + 1) * MINUTE)}
    </time>
  );
}
