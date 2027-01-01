'use client';

/**
 * When a schedule runs: five choices (Day, Weekday, Week, Month, Cron), the time and the days of the
 * one chosen, and the time zone; then the next three runs in one line, read from the service
 * (`GET .../schedules/preview`) at once after a choice, and `PREVIEW_DELAY_MS` after the last key in a
 * text field, on the project that the form names. A 422 shows on its field; a 403 shows no run (a
 * person may hold a role on one project only), and the form still works.
 *
 * The expression is the truth (`draft.cron`). A choice writes it; one that means the same as the
 * stored expression keeps the stored text, so the form never changes a text that nobody edited.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import type { WorkspaceWork } from '@/components/work/workspace-work';
import { isWorkError } from '@/lib/work/api';
import {
  TIMES_CHOICES,
  WEEK_DAYS,
  cronOfForm,
  dateOf,
  dayName,
  sameTimes,
  shortDayName,
  timesFormOf,
  type TimesChoice,
  type TimesForm,
} from '@/lib/work/schedule-times';
import { PREVIEW_COUNT, PREVIEW_DELAY_MS, draftFieldOf, dueWords, type DraftField, type ScheduleDraft } from '@/lib/work/schedules';

export type Preview =
  | { state: 'idle' }
  | { state: 'reading' }
  | { state: 'shown'; due: string[] }
  | { state: 'refused'; field: DraftField | null; text: string }
  | { state: 'hidden' };

/** The next due times of the draft's times. `delay` is read when they change. */
export function usePreview(shared: WorkspaceWork, draft: ScheduleDraft, delay: { current: number }): Preview {
  const [preview, setPreview] = useState<Preview>({ state: 'idle' });
  const cron = draft.cron.trim();
  const timezone = draft.timezone.trim();
  const projectId = draft.projectId;
  const { api, workspaceId } = shared;
  useEffect(() => {
    if (!cron || !timezone) {
      setPreview({ state: 'idle' });
      return;
    }
    const controller = new AbortController();
    setPreview((current) => (current.state === 'shown' ? current : { state: 'reading' }));
    const timer = setTimeout(() => {
      api.previewSchedule(workspaceId, { cron, timezone, count: PREVIEW_COUNT, projectId }, controller.signal).then(
        (found) => {
          if (!controller.signal.aborted) setPreview({ state: 'shown', due: found.due });
        },
        (error: unknown) => {
          if (controller.signal.aborted) return;
          if (isWorkError(error, 'invalid')) {
            setPreview({ state: 'refused', field: draftFieldOf(error.field), text: error.message });
          } else setPreview({ state: 'hidden' });
        },
      );
    }, delay.current);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [api, workspaceId, cron, timezone, projectId, delay]);
  return preview;
}

/**
 * The choice, its parts and the expression that they write. `stored` is the expression of the
 * schedule in the form, if it exists; `onCron` takes the new one.
 */
export function useTimesForm(cron: string, stored: string | null, onCron: (cron: string) => void) {
  const [form, setForm] = useState<TimesForm>(() => timesFormOf(cron));
  /** An expression that no choice can write, kept while the person only looks at a choice. */
  const left = useRef<{ text: string; cron: string } | null>(null);
  const written = (next: TimesForm): string => {
    const text = cronOfForm(next);
    return text && stored !== null && sameTimes(text, stored) ? stored : text;
  };
  const write = (next: TimesForm): string => {
    setForm(next);
    const text = written(next);
    onCron(text);
    return text;
  };
  return {
    form,
    /** A part of the choice: its time, its days, its day of the month. */
    edit: (part: Partial<Omit<TimesForm, 'choice'>>) => void write({ ...form, ...part }),
    choose: (choice: TimesChoice) => {
      if (choice === form.choice) return;
      if (choice === 'cron') {
        setForm({ ...form, choice });
        if (left.current && left.current.cron === cron) onCron(left.current.text);
        return;
      }
      const read = timesFormOf(cron, form);
      const text = write({ ...read, choice });
      if (form.choice === 'cron') left.current = read.choice === 'cron' ? { text: cron, cron: text } : null;
    },
    /** The expression changed under the form (a schedule read again). */
    follow: (text: string) => setForm((current) => timesFormOf(text, current)),
  };
}

/** The zones this browser knows, for the zone field's suggestions. */
function knownZones(): string[] {
  try {
    const intl = Intl as unknown as { supportedValuesOf?: (key: string) => string[] };
    return intl.supportedValuesOf?.('timeZone') ?? [];
  } catch {
    return [];
  }
}

export interface TimesFieldIds {
  cron: string;
  timezone: string;
  time: string;
  days: string;
  date: string;
  zones: string;
}

export function TimesFields({
  ids,
  times,
  draft,
  preview,
  errorOf,
  onCronText,
  onTimezone,
}: {
  ids: TimesFieldIds;
  times: ReturnType<typeof useTimesForm>;
  draft: ScheduleDraft;
  preview: Preview;
  errorOf: (field: DraftField) => string | null;
  onCronText: (cron: string) => void;
  onTimezone: (timezone: string) => void;
}) {
  const t = useTranslations('work.schedules.form');
  const zones = useMemo(knownZones, []);
  const { form } = times;
  const cronError = errorOf('cron');
  // What the service says of the times goes to the time, unless the choice's own part is missing.
  const noDays = form.choice === 'week' && form.days.length === 0;
  const noDate = form.choice === 'month' && dateOf(form) === null;
  const timeError = noDays || noDate ? null : cronError;
  const date = dateOf(form);
  const choiceLabel: Record<TimesChoice, string> = {
    day: t('choices.day'),
    weekday: t('choices.weekday'),
    week: t('choices.week'),
    month: t('choices.month'),
    cron: t('choices.cron'),
  };
  return (
    <fieldset className="work-schedule-fieldset">
      <legend className="work-schedule-label">{t('times')}</legend>
      <div className="work-schedule-choices" data-testid="work-schedule-choices">
        {TIMES_CHOICES.map((choice) => (
          <button
            key={choice}
            type="button"
            aria-pressed={form.choice === choice}
            onClick={() => times.choose(choice)}
            data-testid={`work-schedule-choice-${choice}`}
          >
            {choiceLabel[choice]}
          </button>
        ))}
      </div>
      {form.choice === 'week' && (
        <div role="group" aria-labelledby={ids.days}>
          <span id={ids.days} className="work-schedule-label">
            {t('days')}
          </span>
          <div className="work-schedule-choices work-schedule-days" data-testid="work-schedule-days">
            {WEEK_DAYS.map((day) => {
              const on = form.days.includes(day);
              return (
                <button
                  key={day}
                  type="button"
                  aria-pressed={on}
                  aria-label={dayName(day)}
                  onClick={() => times.edit({ days: on ? form.days.filter((d) => d !== day) : [...form.days, day] })}
                  data-testid={`work-schedule-day-${day}`}
                >
                  {shortDayName(day)}
                </button>
              );
            })}
          </div>
          {noDays && cronError && (
            <p role="alert" className="mt-1.5 text-xs text-destructive">
              {cronError}
            </p>
          )}
        </div>
      )}
      <div className="work-schedule-pair">
        {form.choice === 'cron' ? (
          <Field label={t('cron')} htmlFor={ids.cron} error={cronError} className="work-schedule-whole" hint={t('cronHint')}>
            <Input
              id={ids.cron}
              dir="ltr"
              value={draft.cron}
              onChange={(event) => onCronText(event.target.value)}
              aria-invalid={cronError ? true : undefined}
              spellCheck={false}
              className="font-mono"
              data-testid="work-schedule-cron"
            />
          </Field>
        ) : (
          <>
            {form.choice === 'month' && (
              <Field
                label={t('date')}
                htmlFor={ids.date}
                error={noDate ? cronError : null}
                hint={date !== null && date > 28 ? t('shortMonth') : undefined}
                className="work-schedule-whole"
              >
                <Input
                  id={ids.date}
                  type="number"
                  inputMode="numeric"
                  min={1}
                  max={31}
                  value={form.date}
                  onChange={(event) => times.edit({ date: event.target.value })}
                  aria-invalid={noDate && cronError ? true : undefined}
                  className="w-24"
                  data-testid="work-schedule-date"
                />
              </Field>
            )}
            <Field label={t('at')} htmlFor={ids.time} error={timeError}>
              <Input
                id={ids.time}
                type="time"
                required
                value={form.time}
                onChange={(event) => times.edit({ time: event.target.value })}
                aria-invalid={timeError ? true : undefined}
                data-testid="work-schedule-time"
              />
            </Field>
          </>
        )}
        <Field
          label={t('timezone')}
          htmlFor={ids.timezone}
          error={errorOf('timezone')}
          className={form.choice === 'cron' ? 'work-schedule-whole' : undefined}
        >
          <Input
            id={ids.timezone}
            dir="ltr"
            value={draft.timezone}
            list={zones.length > 0 ? ids.zones : undefined}
            onChange={(event) => onTimezone(event.target.value)}
            aria-invalid={errorOf('timezone') ? true : undefined}
            spellCheck={false}
            data-testid="work-schedule-timezone"
          />
          {zones.length > 0 && (
            <datalist id={ids.zones}>
              {zones.map((zone) => (
                <option key={zone} value={zone} />
              ))}
            </datalist>
          )}
        </Field>
      </div>
      <NextRuns preview={preview} timezone={draft.timezone.trim()} />
    </fieldset>
  );
}

/** One line, always there: nothing under it moves while the runs are read. */
function NextRuns({ preview, timezone }: { preview: Preview; timezone: string }) {
  const t = useTranslations('work.schedules.form');
  const shown = preview.state === 'reading' || preview.state === 'shown';
  return (
    <p className="work-schedule-next" aria-live="polite">
      {shown && (
        <span data-testid="work-schedule-preview">
          {preview.state === 'reading'
            ? t('reading')
            : preview.due.length === 0
              ? t('never')
              : t('nextRuns', { runs: preview.due.map((due) => dueWords(due, timezone)).join(' · ') })}
        </span>
      )}
    </p>
  );
}
