import languages from '../../../../languages.json';

export interface Language {
  code: string;
  /** Its own name (an endonym): the same whatever the interface's language, so not in the catalog. */
  name: string;
}

/**
 * The languages that have a catalog (#2138). An administrator may add others (Platform settings ›
 * Language, #2193): the server reads the whole list with `platform-languages.ts`, a component with
 * `useLanguages` (`languages.tsx`). One list, `languages.json` at the root of the Nexus app, read
 * by this file and by the API (`apps/api/app/core/languages.py`, which validates what an account
 * saves). Adding one: its catalog `messages/<code>.json` and one line in that file.
 */
export const CATALOG_LANGUAGES: readonly Language[] = languages;

/** A language code: a catalog's, or one an administrator added. */
export type Locale = string;

/** The codes that have a catalog. */
export const LOCALES: readonly Locale[] = CATALOG_LANGUAGES.map((language) => language.code);

/** The source language: its catalog is the reference, and the last fallback. */
export const DEFAULT_LOCALE: Locale = 'en';

/**
 * The pseudo-language (development only, D8): English, accented, about 40 % longer and in brackets,
 * generated from `en.json` at load. Never offered in production. A valid BCP 47 tag (the pseudo-locale
 * Android uses), so dates and numbers format as in English.
 */
export const PSEUDO_LOCALE = 'en-XA';

/**
 * The mirrored pseudo-language (development only, #2242): the English texts, written right to left,
 * on a page laid out right to left, so every page can be checked mirrored before a right-to-left
 * language is written. The tag Android uses; it formats dates and numbers as Arabic does.
 */
export const PSEUDO_RTL_LOCALE = 'ar-XB';

/** The two pseudo-languages. */
export const PSEUDO_LOCALES = [PSEUDO_LOCALE, PSEUDO_RTL_LOCALE] as const;
export type PseudoLocale = (typeof PSEUDO_LOCALES)[number];

/** Whether the pseudo-languages may be used: `next dev`, never a production build. */
export const PSEUDO_ENABLED = process.env.NODE_ENV === 'development';

/** A locale the server may render: a language of the list, or a pseudo-language in development. */
export type RenderLocale = Locale | PseudoLocale;

/** Whether a value is one of the pseudo-languages. */
export function isPseudoLocale(value: unknown): value is PseudoLocale {
  return (PSEUDO_LOCALES as readonly unknown[]).includes(value);
}

/** The person's choice, mirrored from their account so the server renders the first paint in it. */
export const LANGUAGE_COOKIE = 'nexus-language';

/**
 * When this browser last saved a workspace's or an organization's language: a timestamp, kept two
 * minutes (`LANGUAGE_SAVED_MAX_AGE`). The web server asks the API for their language through a
 * cache (a minute); it puts this stamp in the request, so the page a save reloads is not served
 * from before the save (`scope-language.ts`). The person's own language is a cookie, never cached.
 */
export const LANGUAGE_SAVED_COOKIE = 'nexus-language-saved';

/** The workspace the person opened last (the middleware keeps it): outside a workspace, its language. */
export const LAST_WORKSPACE_COOKIE = 'nexus-last-workspace';

/** The request header the middleware puts the page's path in, for the request's language. */
export const PATHNAME_HEADER = 'x-nexus-pathname';

/** Two minutes: two revalidate windows of the server's cache (`scope-language.ts`), then the stamp is gone. */
export const LANGUAGE_SAVED_MAX_AGE = 120;

/** A year: the choice lasts until the person changes it (their account keeps it too). */
export const LANGUAGE_COOKIE_MAX_AGE = 60 * 60 * 24 * 365;

/** Whether a value is one of the languages given (the catalogs' by default). */
export function isLocale(value: unknown, locales: readonly Locale[] = LOCALES): value is Locale {
  return typeof value === 'string' && locales.includes(value);
}

/**
 * Whether a value is written as a language code (`de`, `pt-BR`, `zh-Hant`), the pseudo-languages
 * apart: the API's rule (`core/languages.py`). For the browser's code, which passes on what the API
 * validated; the server alone decides what a page renders in (`resolve.ts`, with the list).
 */
export function isLanguageCode(value: unknown): value is Locale {
  return (
    typeof value === 'string' &&
    !isPseudoLocale(value) &&
    /^[a-z]{2,3}(-[A-Z][a-z]{3})?(-([A-Z]{2}|\d{3}))?$/.test(value)
  );
}

/** A person's choice the browser may keep: a language, or a pseudo-language in development. */
export function isLanguageChoice(value: unknown, pseudoEnabled: boolean = PSEUDO_ENABLED): value is RenderLocale {
  return isLanguageCode(value) || (pseudoEnabled && isPseudoLocale(value));
}
