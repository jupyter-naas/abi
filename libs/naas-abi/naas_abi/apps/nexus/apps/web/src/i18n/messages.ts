import type en from '../../messages/en.json';
import { PSEUDO_LOCALE, type RenderLocale } from './config';

/** The catalog's shape: `en.json`, the source. Every other language has exactly its keys. */
export type CatalogMessages = typeof en;

/** A top-level namespace of the catalog (`common`, `shell`, `account`…). */
export type Namespace = keyof CatalogMessages;

/**
 * The namespaces every page receives, from the root layout: the shared words, the design kit, and
 * the shell that frames every page but sign-in. A feature passes its own with `IntlScope`.
 */
export const ROOT_NAMESPACES = ['common', 'ui', 'shell'] as const satisfies readonly Namespace[];

/**
 * The catalog of a locale, on the server. The pseudo-language is made from `en.json` at load, in
 * development only (`next build` leaves the branch, and its module, out).
 */
/** The pseudo-language's catalog, made once from `en.json` (development: a module reload resets it). */
let pseudoCatalog: Promise<CatalogMessages> | null = null;

export async function loadMessages(locale: RenderLocale): Promise<CatalogMessages> {
  if (process.env.NODE_ENV === 'development' && locale === PSEUDO_LOCALE) {
    pseudoCatalog ??= Promise.all([import('./pseudo'), import('../../messages/en.json')]).then(
      ([{ pseudoMessages }, source]) => pseudoMessages(source.default) as CatalogMessages,
    );
    return pseudoCatalog;
  }
  const code = locale === PSEUDO_LOCALE ? 'en' : locale;
  return (await import(`../../messages/${code}.json`)).default as CatalogMessages;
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
