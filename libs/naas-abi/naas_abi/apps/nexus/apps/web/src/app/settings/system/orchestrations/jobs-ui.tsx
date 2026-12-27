'use client';

/** Building blocks of the Jobs tab: status, recent-runs strip, triggers, countdowns. */
import { Clock, Hand, Radio, type LucideIcon } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { absoluteTime, formatDuration } from '../data/data-model';
import { Hint, StatusPill, useNow } from '../data/data-ui';
import { formatMs, isActive, runDuration, statusLabel, statusTone, triggerLabel, useRunStatusText } from './jobs-model';
import type { RunSummary } from './jobs-types';
import { useTimeZone } from './time-zone';

export function RunStatus({ status }: { status: string }) {
  const label = useRunStatusText();
  return <StatusPill tone={statusTone(status)} label={label(status)} pulse={isActive(status)} />;
}

const TRIGGER_ICONS: Record<string, LucideIcon> = { schedule: Clock, manual: Hand, event: Radio };

export function TriggerTag({ kind }: { kind: string }) {
  const Icon = TRIGGER_ICONS[kind] ?? Clock;
  const text = useText();
  return (
    <span className="jobs-trigger-tag">
      <Icon size={12} aria-hidden="true" />
      {text(triggerLabel(kind))}
    </span>
  );
}

/** "in 4 min 12 s", "due now", or a date for far ticks; re-renders every second. */
export function Countdown({ iso }: { iso: string | null }) {
  const t = useTranslations('settings.platform.system.orchestrations');
  const tz = useTimeZone();
  const now = useNow(1000);
  if (!iso) return <span className="data-muted">—</span>;
  const seconds = Math.round((Date.parse(iso) - now) / 1000);
  if (Number.isNaN(seconds)) return <span className="data-muted">—</span>;
  const text =
    seconds <= 0
      ? t('dueNow')
      : seconds < 3600
        ? t('inMinutesSeconds', { minutes: Math.floor(seconds / 60), seconds: String(seconds % 60).padStart(2, '0') })
        : t('inDuration', { duration: formatDuration(seconds) });
  return (
    <time className={seconds <= 60 ? 'jobs-countdown jobs-countdown-soon' : 'jobs-countdown'} dateTime={iso} title={absoluteTime(iso, tz)}>
      {text}
    </time>
  );
}

export function RunDuration({ run }: { run: RunSummary }) {
  const now = useNow(isActive(run.status) ? 1000 : 60_000);
  const value = runDuration(run, now);
  return <span className="data-num">{formatMs(value)}</span>;
}

/** The last runs as squares, oldest left; each opens its run. */
export function RunStrip({
  runs,
  slots = 20,
  onOpen,
}: {
  runs: RunSummary[];
  slots?: number;
  onOpen?: (run: RunSummary) => void;
}) {
  const t = useTranslations('settings.platform.system.orchestrations');
  const text = useText();
  const tz = useTimeZone();
  const shown = runs.slice(0, slots).reverse();
  const empty = Math.max(0, slots - shown.length);
  return (
    <span className="jobs-strip" aria-label={t('lastRuns', { count: shown.length })}>
      {Array.from({ length: empty }, (_, i) => (
        <span key={`empty-${i}`} className="jobs-strip-cell jobs-strip-empty" aria-hidden="true" />
      ))}
      {shown.map((run) => (
        <Hint
          key={run.key}
          label={`${text(statusLabel(run.status))} · ${absoluteTime(run.started_at ?? run.fired_at, tz)} · ${formatMs(runDuration(run))}`}
        >
          <button
            type="button"
            className={`jobs-strip-cell jobs-strip-${run.status.toLowerCase()}`}
            aria-label={t('runLabel', { status: text(statusLabel(run.status)), id: run.run_id })}
            onClick={(event) => {
              event.stopPropagation();
              onOpen?.(run);
            }}
          />
        </Hint>
      ))}
    </span>
  );
}
