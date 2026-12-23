import type en from '../../messages/en.json';
import { DEFAULT_LOCALE, isLocale, isPseudoLocale, PSEUDO_LOCALE, type PseudoLocale, type RenderLocale } from './config';
import { completeMessages, type MessageTree, overlayTexts } from './overlay';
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

/** The pseudo-languages' catalogs, made once from `en.json` (development: a module reload resets them). */
const pseudoCatalogs = new Map<PseudoLocale, Promise<CatalogMessages>>();

/**
 * The catalogs with their edited texts, by language and revision. Two revisions of a language may
 * be asked for at once (one browser just saved, the others hold the list of a minute ago): the
 * last few are kept, so neither is merged at every page.
 */
const merged = new Map<string, Promise<CatalogMessages>>();
const MERGED_MAX = 24;

/** For tests: forget the merged catalogs. */
export function resetMergedCatalogs(): void {
  merged.clear();
}

async function readCatalog(code: string): Promise<CatalogMessages> {
  return (await import(`../../messages/${code}.json`)).default as CatalogMessages;
}

/**
 * A language's catalog, three layers: the English texts, edits included; its own file, if it has
 * one, over them (it may lag behind the English, `completeMessages`); then the texts edited in
 * Platform settings › Language (#2193). Rejects when the edited texts cannot be read.
 */
async function editedCatalog(code: string, languages: readonly PlatformLanguage[]): Promise<CatalogMessages> {
  const revisionOf = (wanted: string) => languages.find((language) => language.code === wanted)?.revision ?? '';
  const isEnglish = code === DEFAULT_LOCALE;
  const english = isEnglish ? await readCatalog(code) : await editedCatalog(DEFAULT_LOCALE, languages);
  const hasFile = !isEnglish && isLocale(code);
  const revision = revisionOf(code);
  if (!revision && !hasFile) return english;

  // Every language stands on the English texts: their revision is one of its own too.
  const key = [code, revision, isEnglish ? '' : revisionOf(DEFAULT_LOCALE)].join('@');
  const catalog = merged.get(key) ?? merge(english, code, hasFile, revision);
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

async function merge(
  english: CatalogMessages,
  code: string,
  hasFile: boolean,
  revision: string,
): Promise<CatalogMessages> {
  const [texts, file] = await Promise.all([
    revision ? editedTexts(code, revision) : {},
    hasFile ? readCatalog(code) : null,
  ]);
  if (!texts) throw new Error(code);
  const base = file ? completeMessages(english as MessageTree, file as MessageTree, code) : (english as MessageTree);
  const source = (await readCatalog(DEFAULT_LOCALE)) as MessageTree;
  return overlayTexts(base, source, texts, code) as CatalogMessages;
}

/**
 * The catalog a page renders with, on the server. When the edited texts cannot be read the page
 * shows the files', never an error. The pseudo-languages are made from `en.json` at load, in
 * development only (`next build` leaves the branch, and its module, out).
 */
export async function loadMessages(
  locale: RenderLocale,
  languages: readonly PlatformLanguage[],
): Promise<CatalogMessages> {
  if (process.env.NODE_ENV === 'development' && isPseudoLocale(locale)) {
    let catalog = pseudoCatalogs.get(locale);
    if (!catalog) {
      catalog = Promise.all([import('./pseudo'), import('../../messages/en.json')]).then(
        ([{ pseudoMessages, mirroredMessages }, source]) =>
          (locale === PSEUDO_LOCALE ? pseudoMessages : mirroredMessages)(source.default) as CatalogMessages,
      );
      pseudoCatalogs.set(locale, catalog);
    }
    return catalog;
  }
  const code = isPseudoLocale(locale) ? DEFAULT_LOCALE : locale;
  try {
    return await editedCatalog(code, languages);
  } catch {
    return editedCatalog(code, []);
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
