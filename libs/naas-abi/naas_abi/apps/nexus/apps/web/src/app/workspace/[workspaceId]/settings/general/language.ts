/**
 * Workspace Settings › General › Language, the pure part (#2186): the workspace's own language
 * ('' is Not set: its organization's applies) and the PATCH body part when it changed.
 */
import { isLanguageCode } from '@/i18n/config';

/** The language as the store holds it, for the form ('' for Not set). */
export function languageOf(language: unknown): string {
  return isLanguageCode(language) ? language : '';
}

/** `{ language }` ('' clears it) when it changed, else nothing. */
export function languageChange(initial: string, current: string): { language?: string } {
  return initial === current || (current !== '' && !isLanguageCode(current)) ? {} : { language: current };
}
