/**
 * Organization Settings › General › Language, the pure part (#2138, D4): the organization's
 * default language for the people of its workspaces who chose none, read from
 * `GET /api/organizations/<id>` (`default_language`) and the PATCH body when it changed.
 * '' is no default: the platform's applies.
 */
import { isLocale } from '@/i18n/config';

export function languageFrom(data: { default_language?: unknown } | null | undefined): string {
  return isLocale(data?.default_language) ? data.default_language : '';
}

/** The PATCH body part: `{ default_language }` (null clears it) when it changed, else nothing. */
export function languageChange(initial: string, current: string): { default_language?: string | null } {
  return initial === current ? {} : { default_language: current || null };
}
