/**
 * The times of a schedule, for a person: the words of a cron expression ("Every weekday at 07:00"),
 * and the form's five ways to give one (Day, Weekday, Week, Month, Cron). No React.
 *
 * The five fields are read as the work service reads them (`native_cron.py`), and what counts is what
 * they mean, not how they are written: `1-5`, `1,2,3,4,5` and `mon-fri` are one thing. In doubt the
 * expression shows as it is: wrong words are worse than none.
 */
import { msg, translate, type Message } from '@/i18n/message';

// -- what an expression means --------------------------------------------------------------

const MACROS: Record<string, string> = {
  '@hourly': '0 * * * *',
  '@daily': '0 0 * * *',
  '@weekly': '0 0 * * 0',
  '@monthly': '0 0 1 * *',
  '@yearly': '0 0 1 1 *',
  '@annually': '0 0 1 1 *',
};
const MONTH_NAMES = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
const DAY_NAMES = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'];

interface Field {
  low: number;
  high: number;
  names?: Record<string, number>;
}
const MINUTE: Field = { low: 0, high: 59 };
const HOUR: Field = { low: 0, high: 23 };
const DAY: Field = { low: 1, high: 31 };
const MONTH: Field = { low: 1, high: 12, names: Object.fromEntries(MONTH_NAMES.map((name, at) => [name, at + 1])) };
/** 0 and 7 are both Sunday. */
const WEEKDAY: Field = { low: 0, high: 7, names: Object.fromEntries(DAY_NAMES.map((name, at) => [name, at])) };

const DIGITS = /^[0-9]+$/;

function valueOf(text: string, field: Field): number | null {
  const named = field.names?.[text.toLowerCase()];
  if (named !== undefined) return named;
  if (!DIGITS.test(text)) return null;
  const value = Number(text);
  return value >= field.low && value <= field.high ? value : null;
}

/** The values of a field in order, each once; null for a text that is none. */
function valuesOf(text: string, field: Field): number[] | null {
  const found = new Set<number>();
  for (const part of text.split(',')) {
    const slash = part.indexOf('/');
    const span = slash < 0 ? part : part.slice(0, slash);
    const stepText = slash < 0 ? '1' : part.slice(slash + 1);
    const step = DIGITS.test(stepText) ? Number(stepText) : 0;
    if (step < 1) return null;
    let start: number | null;
    let end: number | null;
    if (span === '*') [start, end] = [field.low, field.high];
    else if (span.includes('-')) {
      const dash = span.indexOf('-');
      start = valueOf(span.slice(0, dash), field);
      end = valueOf(span.slice(dash + 1), field);
    } else {
      start = valueOf(span, field);
      end = slash < 0 ? start : field.high;
    }
    if (start === null || end === null || start > end) return null;
    for (let value = start; value <= end; value += step) found.add(value);
  }
  return [...found].sort((a, b) => a - b);
}

/** The days an expression is due on. */
type Days =
  | { on: 'all' }
  /** 0 is Sunday. */
  | { on: 'weekdays'; days: number[] }
  | { on: 'dates'; dates: number[] }
  /** Days of the month and days of the week together: `both` must hold, or one is enough. */
  | { on: 'mixed'; both: boolean; dates: number[]; days: number[] };

interface Meaning {
  minutes: number[];
  hours: number[];
  months: number[];
  days: Days;
}

/** With a star at the start of either day field both must hold; with none, one is enough. */
function daysOf(dayText: string, weekdayText: string, dates: number[], days: number[]): Days {
  const both = dayText.startsWith('*') || weekdayText.startsWith('*');
  const allDates = dates.length === 31;
  const allDays = days.length === 7;
  if (allDates && allDays) return { on: 'all' };
  if (!both) return allDates || allDays ? { on: 'all' } : { on: 'mixed', both, dates, days };
  if (allDates) return { on: 'weekdays', days };
  if (allDays) return { on: 'dates', dates };
  return { on: 'mixed', both, dates, days };
}

/** What the expression means; null for one that the service does not read. */
function meaningOf(cron: string): Meaning | null {
  const text = cron.trim();
  const fields = (text.startsWith('@') ? (MACROS[text.toLowerCase()] ?? '') : text).split(/\s+/);
  if (fields.length !== 5) return null;
  const minutes = valuesOf(fields[0], MINUTE);
  const hours = valuesOf(fields[1], HOUR);
  const dates = valuesOf(fields[2], DAY);
  const months = valuesOf(fields[3], MONTH);
  const weekdays = valuesOf(fields[4], WEEKDAY);
  if (!minutes || !hours || !dates || !months || !weekdays) return null;
  const days = [...new Set(weekdays.map((day) => day % 7))].sort((a, b) => a - b);
  return { minutes, hours, months, days: daysOf(fields[2], fields[4], dates, days) };
}

/** Whether the two expressions are due at the same times. */
export function sameTimes(a: string, b: string): boolean {
  if (a.trim() === b.trim()) return true;
  const one = meaningOf(a);
  const other = meaningOf(b);
  return one !== null && other !== null && JSON.stringify(one) === JSON.stringify(other);
}

// -- the form's choices -------------------------------------------------------------------

export const TIMES_CHOICES = ['day', 'weekday', 'week', 'month', 'cron'] as const;
export type TimesChoice = (typeof TIMES_CHOICES)[number];

/** The days of the week in the order that the form and the words give them: Monday first. */
export const WEEK_DAYS: readonly number[] = [1, 2, 3, 4, 5, 6, 0];
const WORKING_DAYS = [1, 2, 3, 4, 5];

/** What the form holds of the times, apart from the expression's text. */
export interface TimesForm {
  choice: TimesChoice;
  /** `HH:MM`; '' while the field is empty. */
  time: string;
  /** Week: the days chosen, 0 is Sunday. */
  days: readonly number[];
  /** Month: the day, as typed. */
  date: string;
}

const clock = (hour: number, minute: number) => `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
const sameList = (a: readonly number[], b: readonly number[]) => a.length === b.length && a.every((value, at) => value === b[at]);

/** The choice whose times `cron` is; `cron` when it is no other's. What it does not say keeps the value of `kept`. */
export function timesFormOf(cron: string, kept: TimesForm = { choice: 'cron', time: '09:00', days: [1], date: '1' }): TimesForm {
  const meaning = meaningOf(cron);
  if (!meaning || meaning.months.length !== 12 || meaning.minutes.length !== 1 || meaning.hours.length !== 1) {
    return { ...kept, choice: 'cron' };
  }
  const { days } = meaning;
  const time = clock(meaning.hours[0], meaning.minutes[0]);
  if (days.on === 'all') return { ...kept, choice: 'day', time };
  if (days.on === 'weekdays') {
    return sameList(days.days, WORKING_DAYS) ? { ...kept, choice: 'weekday', time } : { ...kept, choice: 'week', time, days: days.days };
  }
  if (days.on === 'dates' && days.dates.length === 1) return { ...kept, choice: 'month', time, date: String(days.dates[0]) };
  return { ...kept, choice: 'cron' };
}

/** The day of the month that the form holds, or null for a text that is none. */
export function dateOf(form: Pick<TimesForm, 'date'>): number | null {
  const text = form.date.trim();
  const date = DIGITS.test(text) ? Number(text) : 0;
  return date >= 1 && date <= 31 ? date : null;
}

/** The expression of a choice (not of `cron`: its text is the person's); '' while a part of it is missing. */
export function cronOfForm(form: TimesForm): string {
  const [, hour, minute] = /^([0-9]{2}):([0-9]{2})/.exec(form.time) ?? [];
  if (!hour) return '';
  const at = `${Number(minute)} ${Number(hour)}`;
  switch (form.choice) {
    case 'day':
      return `${at} * * *`;
    case 'weekday':
      return `${at} * * 1-5`;
    case 'week':
      return form.days.length > 0 ? `${at} * * ${[...form.days].sort((a, b) => a - b).join(',')}` : '';
    case 'month': {
      const date = dateOf(form);
      return date === null ? '' : `${at} ${date} * *`;
    }
    case 'cron':
      return '';
  }
}

// -- the words --------------------------------------------------------------------------

const DAY_LABELS: readonly Message[] = [
  msg('work.schedules.times.days.sunday'),
  msg('work.schedules.times.days.monday'),
  msg('work.schedules.times.days.tuesday'),
  msg('work.schedules.times.days.wednesday'),
  msg('work.schedules.times.days.thursday'),
  msg('work.schedules.times.days.friday'),
  msg('work.schedules.times.days.saturday'),
];
const SHORT_DAY_LABELS: readonly Message[] = [
  msg('work.schedules.times.short.sunday'),
  msg('work.schedules.times.short.monday'),
  msg('work.schedules.times.short.tuesday'),
  msg('work.schedules.times.short.wednesday'),
  msg('work.schedules.times.short.thursday'),
  msg('work.schedules.times.short.friday'),
  msg('work.schedules.times.short.saturday'),
];

/** A day of the week, 0 is Sunday: "Monday". */
export const dayName = (day: number): string => translate(DAY_LABELS[day]);
/** "Mon". */
export const shortDayName = (day: number): string => translate(SHORT_DAY_LABELS[day]);

/** "a, b and c", in the catalog's words: a language that is late shows one whole English sentence. */
function listOf(items: readonly string[]): string {
  const head = items.slice(0, -1).reduce((text, item) => (text ? translate(msg('work.schedules.times.comma', { first: text, next: item })) : item), '');
  const last = items[items.length - 1];
  return head ? translate(msg('work.schedules.times.and', { first: head, last })) : last;
}

const dayList = (days: readonly number[]) => listOf(WEEK_DAYS.filter((day) => days.includes(day)).map(dayName));

/** More times a day than this read better as the expression. */
const MAX_TIMES = 4;
/** From this many hours in a row, "every hour, from, to" and not a list. */
const MIN_HOURS_IN_A_ROW = 3;

/** The expression in words ("Every Monday at 06:00"); null for one that shows as it is. */
export function timesWords(cron: string): string | null {
  const meaning = meaningOf(cron);
  if (!meaning || meaning.months.length !== 12) return null;
  const { minutes, hours, days } = meaning;
  if (days.on === 'mixed') return null;
  if (minutes.length > 1) {
    const every = 60 / minutes.length;
    const even = Number.isInteger(every) && minutes.every((minute, at) => minute === at * every);
    return even && hours.length === 24 && days.on === 'all' ? translate(msg('work.schedules.times.minutes', { count: every })) : null;
  }
  const [minute] = minutes;
  if (hours.length === 24) {
    if (days.on !== 'all') return null;
    return translate(minute === 0 ? msg('work.schedules.times.hourly') : msg('work.schedules.times.hourlyAt', { minute: String(minute) }));
  }
  const times = listOf(hours.map((hour) => clock(hour, minute)));
  if (days.on === 'dates') {
    if (days.dates.length !== 1 || hours.length !== 1) return null;
    return translate(msg('work.schedules.times.monthly', { day: String(days.dates[0]), time: times }));
  }
  const weekday = days.on === 'weekdays' && sameList(days.days, WORKING_DAYS);
  if (hours.length === 1) {
    if (days.on === 'all') return translate(msg('work.schedules.times.daily', { time: times }));
    if (weekday) return translate(msg('work.schedules.times.weekdays', { time: times }));
    return translate(msg('work.schedules.times.weekly', { days: dayList(days.days), time: times }));
  }
  const inARow = hours[hours.length - 1] - hours[0] === hours.length - 1;
  if (inARow && hours.length >= MIN_HOURS_IN_A_ROW) {
    const range = { from: clock(hours[0], minute), to: clock(hours[hours.length - 1], minute) };
    if (days.on === 'all') return translate(msg('work.schedules.times.hours', range));
    if (weekday) return translate(msg('work.schedules.times.hoursWeekdays', range));
    return translate(msg('work.schedules.times.hoursOn', { ...range, days: dayList(days.days) }));
  }
  return days.on === 'all' && hours.length <= MAX_TIMES ? translate(msg('work.schedules.times.daily', { time: times })) : null;
}

/** The zone as people say it: "Paris time" of `Europe/Paris`; one that names no city (`UTC`, `Etc/GMT+1`) stays. */
export function zoneWords(timezone: string): string {
  const city = timezone.startsWith('Etc/') ? '' : timezone.slice(timezone.lastIndexOf('/') + 1).replaceAll('_', ' ');
  return timezone.includes('/') && city ? translate(msg('work.schedules.times.zone', { city })) : timezone;
}
