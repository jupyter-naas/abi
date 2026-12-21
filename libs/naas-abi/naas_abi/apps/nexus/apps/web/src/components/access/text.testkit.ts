/** Tests of the Access models: a `Text` (a message of the catalog, or a string as written) in English. */
import type { Text } from '@/i18n/message';
import { testTranslator } from '@/i18n/testing';

const en = testTranslator('en');

export function say(text: Text): string;
export function say(text: Text | null): string | null;
export function say(text: Text | null | undefined): string | null | undefined;
export function say(text: Text | null | undefined): string | null | undefined {
  if (text == null || typeof text === 'string') return text;
  return en(text.key as never, text.values as never);
}

/** Suggestions with their badge and detail in English. */
export function shown<T extends { badge?: Text; detail?: Text }>(list: T[]): (T & { badge?: string; detail?: string })[] {
  return list.map((s) => ({
    ...s,
    ...(s.badge !== undefined ? { badge: say(s.badge) } : {}),
    ...(s.detail !== undefined ? { detail: say(s.detail) } : {}),
  }));
}
