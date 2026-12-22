/**
 * Organization Settings › General › Language, the pure part (#2138, #2186): the organization's
 * language, read from `GET /api/organizations/<id>` (`default_language`) and the PATCH body when it
 * changed. An organization always has one: English when the API holds none, and it cannot be cleared.
 */
import { DEFAULT_LOCALE, isLanguageCode } from '@/i18n/config';

export function languageFrom(data: { default_language?: unknown } | null | undefined): string {
  return isLanguageCode(data?.default_language) ? data.default_language : DEFAULT_LOCALE;
}

/** The PATCH body part: `{ default_language }` when it changed, else nothing. */
export function languageChange(initial: string, current: string): { default_language?: string } {
  return initial === current || !isLanguageCode(current) ? {} : { default_language: current };
}
