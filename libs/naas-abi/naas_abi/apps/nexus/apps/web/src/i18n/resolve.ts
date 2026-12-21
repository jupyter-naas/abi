import { DEFAULT_LOCALE, isLocale, isRenderLocale, LOCALES, PSEUDO_ENABLED, type Locale, type RenderLocale } from './config';

/** What the language of a page is decided from (D4). Any of them may be missing or invalid. */
export interface LocaleInputs {
  /** The person's choice: their account's, mirrored in the `nexus-language` cookie. */
  choice?: string | null;
  /** Inside a workspace, its organization's default (the `nexus-org-language` cookie of its path). */
  organization?: string | null;
  /** The platform's default: the configuration's `tenant.default_language` (`/api/tenant`). */
  platform?: string | null;
  /** The browser's `Accept-Language` header. */
  acceptLanguage?: string | null;
  /** Whether the pseudo-language may be chosen (development). */
  pseudoEnabled?: boolean;
}

/**
 * The language a page renders in (D4): the person's choice, else (inside a workspace) its
 * organization's default, else the platform's default, else the browser's language when Nexus has
 * it, else English. Pure: the server and the browser decide with it alike.
 */
export function resolveLocale({
  choice,
  organization,
  platform,
  acceptLanguage,
  pseudoEnabled = PSEUDO_ENABLED,
}: LocaleInputs): RenderLocale {
  if (isRenderLocale(choice, pseudoEnabled)) return choice;
  if (isLocale(organization)) return organization;
  if (isLocale(platform)) return platform;
  return negotiateLocale(acceptLanguage) ?? DEFAULT_LOCALE;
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
  if (isLocale(locale)) return locale;
  const language = locale.split('-')[0];
  return isLocale(language) ? language : DEFAULT_LOCALE;
}
