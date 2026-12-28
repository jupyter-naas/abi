import type { AnnouncementContent } from '@/lib/announcements';

/** What the dialog holds: the dates as their fields write them, in the browser's time zone. */
export type AnnouncementForm = Omit<AnnouncementContent, 'starts_at' | 'ends_at'> & { starts: string; ends: string };

const two = (value: number) => String(value).padStart(2, '0');

/** A moment as a `datetime-local` field writes it, in the browser's time zone; '' for none. */
export function toField(moment: string | Date | null): string {
  if (!moment) return '';
  const at = new Date(moment);
  if (Number.isNaN(at.getTime())) return '';
  return `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}T${two(at.getHours())}:${two(at.getMinutes())}`;
}

/** The moment a `datetime-local` field holds, with its zone; null when it is empty or half typed. */
export function fromField(value: string): string | null {
  const at = value ? new Date(value) : null;
  return at && !Number.isNaN(at.getTime()) ? at.toISOString() : null;
}

/** A new announcement ends in a week unless its author says otherwise. */
export function defaultEnd(now: Date = new Date()): string {
  const end = new Date(now);
  end.setDate(end.getDate() + 7);
  end.setMinutes(0, 0, 0);
  return toField(end);
}

export type DateProblem = 'endBeforeStart' | 'endPast';

/** What is wrong with the dates of a complete form, if anything. `publishing`: a past end would show nothing. */
export function dateProblem(form: AnnouncementForm, publishing: boolean, now: number = Date.now()): DateProblem | null {
  const ends = Date.parse(form.ends);
  if (ends <= Date.parse(form.starts)) return 'endBeforeStart';
  return publishing && ends <= now ? 'endPast' : null;
}
