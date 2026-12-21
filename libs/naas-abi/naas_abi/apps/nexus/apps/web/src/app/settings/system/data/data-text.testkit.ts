import type { Text } from '@/i18n/message';
import { testTranslator } from '@/i18n/testing';

const t = testTranslator('en');

/** A `Text` (a message of the catalog, or a plain string) as the English page shows it. */
export function en(text: Text): string;
export function en(text: Text | null | undefined): string | null | undefined;
export function en(text: Text | null | undefined): string | null | undefined {
  if (text == null || typeof text === 'string') return text;
  return (t as unknown as (key: string, values?: unknown) => string)(text.key, text.values);
}
