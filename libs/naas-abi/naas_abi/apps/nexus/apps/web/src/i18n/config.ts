/**
 * The languages Nexus speaks (#2138). Adding one: its catalog `messages/<code>.json` and one line
 * here (and the code in the API's `SUPPORTED_LANGUAGES`, which validates what an account saves;
 * `config.test.ts` checks both lists agree). Nothing else reads a list of languages.
 *
 * `name` is the language's own name (an endonym): it reads the same whatever the interface's
 * language, so it is not in the catalog.
 */
export const LANGUAGES = [
  { code: 'en', name: 'English' },
  { code: 'fr', name: 'Français' },
] as const;

export type Locale = (typeof LANGUAGES)[number]['code'];

export const LOCALES: readonly Locale[] = LANGUAGES.map((language) => language.code);

/** The source language: its catalog is the reference, and the last fallback. */
export const DEFAULT_LOCALE: Locale = 'en';

/**
 * The pseudo-language (development only, D8): English, accented, about 40 % longer and in brackets,
 * generated from `en.json` at load. Never offered in production. A valid BCP 47 tag (the pseudo-locale
 * Android uses), so dates and numbers format as in English.
 */
export const PSEUDO_LOCALE = 'en-XA';

/** Whether the pseudo-language may be used: `next dev`, never a production build. */
export const PSEUDO_ENABLED = process.env.NODE_ENV === 'development';

/** A locale the server may render: a language of the list, or the pseudo-language in development. */
export type RenderLocale = Locale | typeof PSEUDO_LOCALE;

/** The person's choice, mirrored from their account so the server renders the first paint in it. */
export const LANGUAGE_COOKIE = 'nexus-language';

/**
 * The organization's default language, inside a workspace (D4). Set by the workspace shell on the
 * workspace's own path (`/workspace/<id>`), so the browser sends it only there.
 */
export const ORG_LANGUAGE_COOKIE = 'nexus-org-language';

/** A year: the choice lasts until the person changes it (their account keeps it too). */
export const LANGUAGE_COOKIE_MAX_AGE = 60 * 60 * 24 * 365;

export function isLocale(value: unknown): value is Locale {
  return typeof value === 'string' && (LOCALES as readonly string[]).includes(value);
}

/** A locale the server may render now (the pseudo-language only in development). */
export function isRenderLocale(value: unknown, pseudoEnabled: boolean = PSEUDO_ENABLED): value is RenderLocale {
  return isLocale(value) || (pseudoEnabled && value === PSEUDO_LOCALE);
}
