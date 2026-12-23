import type en from '../../messages/en.json';
import { DEFAULT_LOCALE, isLocale, PSEUDO_LOCALE, type RenderLocale } from './config';
import { type MessageTree, overlayTexts } from './overlay';
import { editedTexts, type PlatformLanguage } from './platform-languages';

/** The catalog's shape: `en.json`, the source. Every other language has exactly its keys. */
export type CatalogMessages = typeof en;

/** A top-level namespace of the catalog (`common`, `shell`, `account`…). */
export type Namespace = keyof CatalogMessages;

/**
 * The namespaces every page receives, from the root layout: the shared words, the design kit, and
 * the shell that frames every page but sign-in. A feature passes its own with `IntlScope`.
 */
export const ROOT_NAMESPACES = ['common', 'ui', 'shell'] as const satisfies readonly Namespace[];

/** The pseudo-language's catalog, made once from `en.json` (development: a module reload resets it). */
let pseudoCatalog: Promise<CatalogMessages> | null = null;

/**
 * The catalogs with their edited texts, by language and revision. Two revisions of a language may
 * be asked for at once (one browser just saved, the others hold the list of a minute ago): the
 * last few are kept, so neither is merged at every page.
 */
const merged = new Map<string, Promise<CatalogMessages>>();
const MERGED_MAX = 12;

/** For tests: forget the merged catalogs. */
export function resetMergedCatalogs(): void {
  merged.clear();
}

/** A language's file; the English one for a language without (an administrator added it). */
async function readCatalog(code: string): Promise<CatalogMessages> {
  const file = isLocale(code) ? code : DEFAULT_LOCALE;
  return (await import(`../../messages/${file}.json`)).default as CatalogMessages;
}

/**
 * A language's catalog: its file (the English texts, edits included, for a language without one),
 * then the texts edited in Platform settings › Language over it (#2193). Rejects when those cannot
 * be read.
 */
async function editedCatalog(code: string, languages: readonly PlatformLanguage[]): Promise<CatalogMessages> {
  const revisionOf = (wanted: string) => languages.find((language) => language.code === wanted)?.revision;
  const base = isLocale(code) ? await readCatalog(code) : await editedCatalog(DEFAULT_LOCALE, languages);
  const revision = revisionOf(code);
  if (!revision) return base;

  // A language without a file stands on the English texts: their revision is one of its own too.
  const key = [code, revision, !isLocale(code) && revisionOf(DEFAULT_LOCALE)].filter(Boolean).join('@');
  const catalog = merged.get(key) ?? merge(base, code, revision);
  // The last one used goes last, and the first one goes when there are too many.
  merged.delete(key);
  merged.set(key, catalog);
  if (merged.size > MERGED_MAX) merged.delete(merged.keys().next().value as string);
  try {
    return await catalog;
  } catch (error) {
    // Not read: the next page asks again.
    merged.delete(key);
    throw error;
  }
}

async function merge(base: CatalogMessages, code: string, revision: string): Promise<CatalogMessages> {
  const [texts, english] = await Promise.all([editedTexts(code, revision), readCatalog(DEFAULT_LOCALE)]);
  if (!texts) throw new Error(code);
  return overlayTexts(base as MessageTree, english as MessageTree, texts, code) as CatalogMessages;
}

/**
 * The catalog a page renders with, on the server. When the edited texts cannot be read the page
 * shows the file's, never an error. The pseudo-language is made from `en.json` at load, in
 * development only (`next build` leaves the branch, and its module, out).
 */
export async function loadMessages(
  locale: RenderLocale,
  languages: readonly PlatformLanguage[],
): Promise<CatalogMessages> {
  if (process.env.NODE_ENV === 'development' && locale === PSEUDO_LOCALE) {
    pseudoCatalog ??= Promise.all([import('./pseudo'), import('../../messages/en.json')]).then(
      ([{ pseudoMessages }, source]) => pseudoMessages(source.default) as CatalogMessages,
    );
    return pseudoCatalog;
  }
  const code = locale === PSEUDO_LOCALE ? DEFAULT_LOCALE : locale;
  try {
    return await editedCatalog(code, languages);
  } catch {
    return readCatalog(code);
  }
}

/** Only the namespaces given: what a provider sends to the browser. */
export function pickMessages<N extends Namespace>(
  messages: CatalogMessages,
  namespaces: readonly N[],
): Pick<CatalogMessages, N> {
  const picked = {} as Pick<CatalogMessages, N>;
  for (const namespace of namespaces) {
    if (namespace in messages) picked[namespace] = messages[namespace];
  }
  return picked;
}
