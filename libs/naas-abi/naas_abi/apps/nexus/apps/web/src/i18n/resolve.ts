import { DEFAULT_LOCALE, isLocale, isRenderLocale, LOCALES, PSEUDO_ENABLED, PSEUDO_LOCALE, type Locale, type RenderLocale } from './config';

/** What the language of a page is decided from (D4, as changed by #2186). Any of them may be missing or invalid. */
export interface LocaleInputs {
  /** The person's choice: their account's, mirrored in the `nexus-language` cookie. Null: Not set. */
  person?: string | null;
  /**
   * The language the page's workspace gives: its own, else its organization's (the API settles
   * which, `GET /api/workspaces/<id>/language`). Null: no workspace, or none known.
   */
  workspace?: string | null;
  /** The page's organization's language (its settings pages, its sign-in page, a workspace's fallback). */
  organization?: string | null;
  /**
   * The sign-in page: nobody is identified yet, so neither the person's choice nor a workspace
   * applies. It follows its organization when the address names one (`/org/<slug>/auth/login`),
   * else the browser (`/auth/login`).
   */
  isAnonymousSignIn?: boolean;
  /** The browser's `Accept-Language` header: used by the sign-in page without an organization only. */
  acceptLanguage?: string | null;
  /** Whether the pseudo-language may be chosen (development). */
  pseudoEnabled?: boolean;
}

/**
 * The language a page renders in (D4, #2186): the person's choice, else the workspace's, else the
 * organization's, else English. There is no platform default and no browser language, with one
 * exception: the sign-in page without an organization follows the browser (else English). Pure: the
 * server and the tests decide with it alike.
 */
export function resolveLocale({
  person,
  workspace,
  organization,
  isAnonymousSignIn = false,
  acceptLanguage,
  pseudoEnabled = PSEUDO_ENABLED,
}: LocaleInputs): RenderLocale {
  // The pseudo-language is a development tool: it holds everywhere, the sign-in page included.
  if (pseudoEnabled && person === PSEUDO_LOCALE) return PSEUDO_LOCALE;
  if (isAnonymousSignIn) {
    if (isLocale(organization)) return organization;
    return negotiateLocale(acceptLanguage) ?? DEFAULT_LOCALE;
  }
  if (isRenderLocale(person, pseudoEnabled)) return person;
  if (isLocale(workspace)) return workspace;
  if (isLocale(organization)) return organization;
  return DEFAULT_LOCALE;
}

/**
 * The first language of an `Accept-Language` header that Nexus has, by the header's weights:
 * `fr-CA,fr;q=0.9,en;q=0.8` → `fr`. A region falls back to its language. Null when none is had.
 */
export function negotiateLocale(header: string | null | undefined): Locale | null {
  if (!header) return null;
  const ranked = header
    .split(',')
    .map((part, index) => {
      const [tag, ...params] = part.trim().split(';');
      const q = params.map((p) => p.trim()).find((p) => p.startsWith('q='));
      const weight = q ? Number(q.slice(2)) : 1;
      return { tag: tag.trim().toLowerCase(), weight: Number.isFinite(weight) ? weight : 0, index };
    })
    .filter((entry) => entry.tag && entry.tag !== '*' && entry.weight > 0)
    .sort((a, b) => b.weight - a.weight || a.index - b.index);
  for (const { tag } of ranked) {
    const exact = LOCALES.find((locale) => locale.toLowerCase() === tag);
    if (exact) return exact;
    const language = tag.split('-')[0];
    const base = LOCALES.find((locale) => locale.toLowerCase() === language);
    if (base) return base;
  }
  return null;
}

/** The language a locale formats like: the pseudo-language formats as English. */
export function baseLocale(locale: string): Locale {
  const language = locale.split('-')[0];
  if (isLocale(locale)) return locale;
  return isLocale(language) ? language : DEFAULT_LOCALE;
}
