/** The texts of a session's usage: the context's token counts, the time and the cost. */
import { formatter } from '@/i18n/format';

/** 1200 → "1.2k", 3000000 → "3M". */
export function compactCount(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1).replace(/\.0$/, '')}k`;
  return String(n);
}

/**
 * The cost as money ("$0.0123"). The currency comes from the agent: a code that is not an
 * ISO 4217 code ("credits") gives the amount and the code as they are ("0.5 credits").
 */
export function formatCost(amount: number, currency: string | null | undefined): string {
  const code = currency?.trim() || 'USD';
  // The formatter reports a code it does not know and gives the bare number: ask first.
  if (/^[A-Za-z]{3}$/.test(code)) {
    return formatter().number(amount, { style: 'currency', currency: code, maximumFractionDigits: 4 });
  }
  return `${formatter().number(amount, { maximumFractionDigits: 4 })} ${code}`;
}

/** A time at work: "40 sec", "20 min", "1.5 hr". */
export function workedText(ms: number): string {
  const unit = (value: number, name: string, digits = 0) =>
    formatter().number(value, { style: 'unit', unit: name, unitDisplay: 'short', maximumFractionDigits: digits });
  if (ms < 60_000) return unit(Math.max(1, Math.round(ms / 1000)), 'second');
  if (ms < 3_600_000) return unit(Math.round(ms / 60_000), 'minute');
  return unit(ms / 3_600_000, 'hour', 1);
}

/** The cost in a line with other facts, to the cent: "$0.84"; below one cent, as `formatCost`. */
export function shortCost(amount: number, currency: string | null | undefined): string {
  return formatCost(amount >= 0.01 ? Math.round(amount * 100) / 100 : amount, currency);
}
