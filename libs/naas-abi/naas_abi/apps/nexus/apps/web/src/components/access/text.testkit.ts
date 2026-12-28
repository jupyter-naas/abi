/** Tests of the Access models: a `Text` (a message of the catalog, or a string as written) in English. */
import type { Text } from '@/i18n/message';
import { testText } from '@/i18n/testing';

export const say = testText();

/** Suggestions with their badge and detail in English. */
export function shown<T extends { badge?: Text; detail?: Text }>(list: T[]): (T & { badge?: string; detail?: string })[] {
  return list.map((s) => ({
    ...s,
    ...(s.badge !== undefined ? { badge: say(s.badge) } : {}),
    ...(s.detail !== undefined ? { detail: say(s.detail) } : {}),
  }));
}
