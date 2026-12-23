/**
 * The direction a language reads in (#2241, D1): it comes from the page's language, never from a
 * setting. The server puts it on `<html dir>` with `<html lang>`, so the first paint is laid out in
 * it. One list for the catalogs' languages and for those an administrator adds (Hebrew, Persian,
 * Urdu…): a code written with a right-to-left script (`az-Arab`) reads right to left too. Pure, so the
 * server and the browser decide alike (`Intl.Locale#getTextInfo` is missing from some browsers).
 */

export type Direction = 'ltr' | 'rtl';

/** Languages written right to left by default (ISO 639 codes). */
const RTL_LANGUAGES = new Set([
  'ar', 'arc', 'azb', 'bal', 'ckb', 'dv', 'fa', 'glk', 'he', 'iw', 'khw', 'ks', 'lrc', 'mzn', 'nqo',
  'pnb', 'prs', 'ps', 'sd', 'skr', 'syr', 'ug', 'ur', 'yi',
]);

/** Scripts written right to left (ISO 15924), for a code that names its script. */
const RTL_SCRIPTS = new Set(['Adlm', 'Arab', 'Hebr', 'Mand', 'Nkoo', 'Rohg', 'Samr', 'Syrc', 'Thaa']);

/** The script a code names (`az-Arab` → `Arab`, `ku-Latn` → `Latn`), else null. */
function scriptOf(locale: string): string | null {
  const script = locale.split('-').find((part, index) => index > 0 && /^[A-Za-z]{4}$/.test(part));
  return script ? script[0].toUpperCase() + script.slice(1).toLowerCase() : null;
}

/** The direction of a language code (`ar` → `rtl`, `fr` → `ltr`, `ar-XB`, the mirrored pseudo-language, → `rtl`). */
export function localeDirection(locale: string | null | undefined): Direction {
  if (!locale) return 'ltr';
  const script = scriptOf(locale);
  if (script) return RTL_SCRIPTS.has(script) ? 'rtl' : 'ltr';
  return RTL_LANGUAGES.has(locale.split('-')[0].toLowerCase()) ? 'rtl' : 'ltr';
}

/** Whether a language reads right to left. */
export function isRtlLocale(locale: string | null | undefined): boolean {
  return localeDirection(locale) === 'rtl';
}
