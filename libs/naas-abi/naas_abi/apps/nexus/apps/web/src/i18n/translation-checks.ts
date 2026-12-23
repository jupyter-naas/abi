import { parse, TYPE, type MessageFormatElement } from '@formatjs/icu-messageformat-parser';
import { localeDirection } from './direction.ts';

/**
 * What a translation pass checks beyond its English message (`compare.ts`), read in the
 * translation alone, so that a pull request that changes the English never trips it: in Arabic, each
 * plural writes the six forms of the language (zero, one, two, few, many, other; the others keep the
 * forms of their English, which `compare.ts` checks), and, in a
 * right-to-left language, a range or a ratio between two values (`{start}–{end}`, `{page} / {count}`)
 * sits inside a left-to-right isolate (U+2066 … U+2069), so that it reads `13 / 16`, not `16 / 13`
 * (epic #2241, README "Right to left"). `pnpm i18n:apply` refuses a text that misses one, and
 * `catalog.test.ts` keeps the catalogs to it.
 */

const LRI = '\u2066';
const PDI = '\u2069';

/** Two values joined by a dash or a slash (`{a}–{b}`, `{a} / {b}`), an isolate mark between them included. */
const PAIR = /\{[^{}]+\}[\u2066\u2069]?\s?[–/]\s?[\u2066\u2069]?\{[^{}]+\}/g;

/** The plural forms, in CLDR's order. */
const FORMS = ['zero', 'one', 'two', 'few', 'many', 'other'];

/** The languages whose every plural writes all the forms the language has (#2250). */
const EVERY_FORM = new Set(['ar']);

/** Each cardinal plural of a message, with the forms it writes. */
function plurals(elements: MessageFormatElement[], out: { name: string; options: string[] }[] = []) {
  for (const el of elements) {
    if (el.type === TYPE.tag) plurals(el.children, out);
    else if (el.type === TYPE.select || el.type === TYPE.plural) {
      if (el.type === TYPE.plural && el.pluralType !== 'ordinal') out.push({ name: el.value, options: Object.keys(el.options) });
      for (const { value } of Object.values(el.options)) plurals(value, out);
    }
  }
  return out;
}

/** Whether the character at `index` sits inside a left-to-right isolate. */
function isolated(text: string, index: number): boolean {
  let depth = 0;
  for (const char of text.slice(0, index)) {
    if (char === LRI) depth += 1;
    else if (char === PDI) depth = Math.max(0, depth - 1);
  }
  return depth > 0;
}

/** What a text in `locale` misses of the rules above; empty when it has them, or is not valid ICU. */
export function translationGaps(text: string, locale: string): string[] {
  const gaps: string[] = [];
  if (EVERY_FORM.has(locale) && text.includes('{')) {
    const has = new Set<string>(new Intl.PluralRules(locale).resolvedOptions().pluralCategories);
    const forms = FORMS.filter((form) => has.has(form));
    let elements: MessageFormatElement[];
    try {
      elements = parse(text, { ignoreTag: false });
    } catch {
      return [];
    }
    for (const { name, options } of plurals(elements)) {
      const missing = forms.filter((form) => !options.includes(form));
      if (missing.length > 0) gaps.push(`plural ${name} lacks ${missing.join(', ')}`);
    }
  }
  if (localeDirection(locale) === 'rtl') {
    for (const match of text.matchAll(PAIR)) {
      const whole = !match[0].includes(LRI) && !match[0].includes(PDI);
      if (!whole || !isolated(text, match.index)) gaps.push(`${match[0]} is not isolated left to right (U+2066 … U+2069)`);
    }
  }
  return gaps;
}
