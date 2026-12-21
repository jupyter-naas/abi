'use client';

/** Small pieces shared by the key-value and cache views: key families, expiry, value lines. */
import { formatBytes, formatDuration } from '../data-model';
import type { ResourceEntry } from '../data-types';
import { useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/badge';
import { useText, type Text } from '@/i18n/message';
import { absoluteTime } from '../data-model';
import { dm } from '../data-text';
import { useNow, type Tone } from '../data-ui';

const PREFIX = /^([A-Za-z0-9_.-]{1,24})[:/]/;

/**
 * ``lock`` for ``lock:object:finance/graph.ttl``, ``signals`` for ``signals/github/last_ingest``;
 * ``null`` when the key has no family.
 */
export function keyPrefix(key: string): string | null {
  return PREFIX.exec(key)?.[1] ?? null;
}

export type KeyFamily = 'lock' | 'session' | 'job' | 'other';

export function keyFamily(key: string): KeyFamily | null {
  const prefix = keyPrefix(key)?.toLowerCase();
  if (!prefix) return null;
  if (/^(lock|locks|mutex|lease)$/.test(prefix)) return 'lock';
  if (/^(session|sessions|auth|token|tokens|otp|magic)$/.test(prefix)) return 'session';
  if (/^(job|jobs|queue|task|tasks|run|runs)$/.test(prefix)) return 'job';
  return 'other';
}

const FAMILY_TONES: Record<KeyFamily, Tone> = {
  lock: 'warning',
  session: 'info',
  job: 'primary',
  other: 'neutral',
};

export function PrefixBadge({ id }: { id: string }) {
  const t = useTranslations('settings.platform.system.data.services.keyvalue');
  const prefix = keyPrefix(id);
  const family = keyFamily(id);
  if (!prefix || !family) return null;
  return (
    <Badge variant={FAMILY_TONES[family]} mono title={t('family', { prefix })}>
      {prefix}
    </Badge>
  );
}

export interface TtlState {
  tone: Tone;
  label: Text;
  seconds: number | null;
}

/** How a key's expiry reads at ``now``: muted without one, amber in its last minute. */
export function ttlState(expiresAt: string | undefined, now: number): TtlState {
  const none = dm('services.keyvalue.noExpiry');
  if (!expiresAt) return { tone: 'neutral', label: none, seconds: null };
  const at = Date.parse(expiresAt);
  if (Number.isNaN(at)) return { tone: 'neutral', label: none, seconds: null };
  const seconds = Math.round((at - now) / 1000);
  if (seconds <= 0) return { tone: 'destructive', label: dm('services.keyvalue.expired'), seconds: 0 };
  return {
    tone: seconds < 60 ? 'warning' : 'info',
    label: dm('services.keyvalue.expiresIn', { duration: formatDuration(seconds) }),
    seconds,
  };
}

/** A live countdown: ticks every second in the last hour, every 30 s before. */
export function TtlBadge({ expiresAt }: { expiresAt?: string }) {
  const soon = expiresAt ? Date.parse(expiresAt) - Date.now() < 3_600_000 : false;
  const now = useNow(soon ? 1000 : 30_000);
  const text = useText();
  const state = ttlState(expiresAt, now);
  return (
    <span className="data-keyvalue-ttl" title={expiresAt ? absoluteTime(expiresAt) : undefined}>
      <Badge variant={state.tone}>{text(state.label)}</Badge>
    </span>
  );
}

const ENCODING_TONES: Record<string, Tone> = { json: 'info', text: 'neutral', binary: 'warning' };

export function EncodingBadge({ encoding }: { encoding?: string }) {
  const t = useTranslations('settings.platform.system.data.services.keyvalue');
  if (!encoding) return null;
  const known = Object.hasOwn(ENCODING_TONES, encoding);
  return (
    <Badge variant={known ? ENCODING_TONES[encoding] : 'neutral'}>
      {known ? t('encoding', { encoding }) : encoding}
    </Badge>
  );
}

/** The one-line value under a key: the server's snippet, or what kind of bytes it holds. */
export function ValueLine({ entry, opaque }: { entry: ResourceEntry; opaque?: Text }) {
  const text = useText();
  const summary = entry.attributes.summary;
  if (summary) return <span className="data-keyvalue-snippet">{summary}</span>;
  if (opaque) {
    return (
      <span className="data-keyvalue-opaque">
        {text(opaque)}
        {entry.size !== null ? ` · ${formatBytes(entry.size)}` : ''}
      </span>
    );
  }
  return null;
}
