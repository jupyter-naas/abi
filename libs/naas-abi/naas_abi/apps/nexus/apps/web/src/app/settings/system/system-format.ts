/**
 * Number, size and time formatting for the System app, in the page's language. A figure whose unit is
 * always Latin ("ms", "KiB") is isolated left to right, or a right-to-left page reads "ms 12" (#2241, D3).
 */
import { formatter, type Formatter } from '@/i18n/format';
import { ltrText } from '@/i18n/bidi';
import { msg, type Message, type Text } from '@/i18n/message';

const BYTE_UNITS = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];

export function formatBytes(bytes: number, format: Formatter = formatter()): string {
  let value = Math.max(0, bytes);
  let unit = 0;
  while (value >= 1024 && unit < BYTE_UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return ltrText(`${format.number(value, { maximumFractionDigits: unit === 0 ? 0 : 1 })} ${BYTE_UNITS[unit]}`);
}

/** "999", "12.3K", "2.5M" ("12,3 k" in French). */
export function formatCount(count: number, format: Formatter = formatter()): string {
  if (count < 10_000) return format.number(count);
  return format.number(count, { notation: 'compact', maximumFractionDigits: 1 });
}

export function formatMs(ms: number, format: Formatter = formatter()): string {
  if (!ms) return '–';
  if (ms >= 1000) return ltrText(`${format.number(ms / 1000, { maximumFractionDigits: 1 })} s`);
  return ltrText(`${format.number(ms, { maximumFractionDigits: 2 })} ms`);
}

/** ``expiresAt`` and ``now`` in seconds since the epoch: "in 2m 10s", "expired". */
export function formatExpiry(expiresAt: number, now: number = Date.now() / 1000): Message {
  const left = Math.round(expiresAt - now);
  if (left <= 0) return msg('settings.platform.system.format.expired');
  const minutes = Math.floor(left / 60);
  const seconds = left % 60;
  return minutes
    ? msg('settings.platform.system.format.expiresInMinutes', { minutes, seconds })
    : msg('settings.platform.system.format.expiresInSeconds', { seconds });
}

const SOURCE_LABELS: Record<string, Message> = {
  engine: msg('settings.platform.system.sources.engine'),
  nats: msg('settings.platform.system.sources.nats'),
  discovery: msg('settings.platform.system.sources.discovery'),
  nats_monitor: msg('settings.platform.system.sources.nats_monitor'),
};

/** A source's name; one the web app does not know is shown by its API name. */
export function sourceLabel(source: string): Text {
  return SOURCE_LABELS[source] ?? source;
}

/** "in / out", "13 / 16": a pair that keeps its order in every language (#2241, D3). */
export const formatPair = (a: string | number, b: string | number): string => ltrText(`${a} / ${b}`);
