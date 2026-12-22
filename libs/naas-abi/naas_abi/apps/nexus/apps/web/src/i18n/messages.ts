import type en from '../../messages/en.json';
import { DEFAULT_LOCALE, PSEUDO_LOCALE, type RenderLocale } from './config';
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

async function readCatalog(code: string): Promise<CatalogMessages> {
  return (await import(`../../messages/${code}.json`)).default as CatalogMessages;
}

/**
 * A language's catalog: its file (the English texts, edits included, for a language an
 * administrator added), then the texts edited in Platform settings › Language over it (#2193).
 * Rejects when those cannot be read.
 */
async function editedCatalog(code: string, languages: readonly PlatformLanguage[]): Promise<CatalogMessages> {
  const find = (wanted: string) => languages.find((language) => language.code === wanted);
  const language = find(code);
  const base = language?.added ? await editedCatalog(DEFAULT_LOCALE, languages) : await readCatalog(code);
  if (!language?.revision) return base;

  // An added language stands on the English texts: their revision is one of its own too.
  const key = [code, language.revision, language.added && find(DEFAULT_LOCALE)?.revision].filter(Boolean).join('@');
  let catalog = merged.get(key);
  if (!catalog) {
    catalog = merge(base, code, language.revision);
    merged.set(key, catalog);
    // Not read: the next page asks again.
    catalog.catch(() => merged.delete(key));
    for (const old of merged.keys()) {
      if (merged.size <= MERGED_MAX) break;
      merged.delete(old);
    }
  }
  return catalog;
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
    return readCatalog(languages.some((language) => language.code === code && language.added) ? DEFAULT_LOCALE : code);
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
