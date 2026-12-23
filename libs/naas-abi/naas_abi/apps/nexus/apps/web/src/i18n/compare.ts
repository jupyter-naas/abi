import { parse, TYPE, type MessageFormatElement } from '@formatjs/icu-messageformat-parser';

/**
 * What a translation must keep of its English message (D2): its variables with their types, its
 * tags, and the options of its selects and plurals. A lost or misspelled variable would show raw
 * (`{name}`) or throw in one language only. The catalog parity test, the Language page of Platform
 * settings and the overlay (`overlay.ts`) read it here; the API applies the same rules to what it
 * saves (`apps/api/app/services/languages/icu.py`), and both run the cases of `compare-cases.json`.
 */
export type MessageProblem =
  | { code: 'syntax' }
  | {
      code: 'variable-missing' | 'variable-extra' | 'variable-type' | 'tag-missing' | 'tag-extra' | 'options';
      /** The variable or the tag. */
      name: string;
      /** The type or the forms the English has, for `variable-type` and `options`. */
      expected?: string[];
    };

interface Signature {
  /** Each variable, with its type (`argument`, `number`, `plural`…). */
  variables: Map<string, Set<string>>;
  tags: Set<string>;
  /** The options of each select and plural, by `<type>:<variable>`. */
  options: Map<string, Set<string>>;
}

function add(map: Map<string, Set<string>>, name: string, value: string): void {
  map.set(name, (map.get(name) ?? new Set()).add(value));
}

function read(elements: MessageFormatElement[], out: Signature): Signature {
  for (const el of elements) {
    switch (el.type) {
      case TYPE.argument:
      case TYPE.number:
      case TYPE.date:
      case TYPE.time:
        add(out.variables, el.value, TYPE[el.type]);
        break;
      case TYPE.tag:
        out.tags.add(el.value);
        read(el.children, out);
        break;
      case TYPE.select:
      case TYPE.plural:
        add(out.variables, el.value, TYPE[el.type]);
        for (const [option, { value }] of Object.entries(el.options)) {
          add(out.options, `${TYPE[el.type]}:${el.value}`, option);
          read(value, out);
        }
        break;
      default:
        break;
    }
  }
  return out;
}

/** Throws when the text is not valid ICU. */
function signature(text: string): Signature {
  return read(parse(text, { ignoreTag: false }), {
    variables: new Map(),
    tags: new Set(),
    options: new Map(),
  });
}

const forms = new Map<string, Set<string>>();

/** The plural forms a language has: French `one`, `many` and `other`, Japanese `other` alone. */
export function pluralForms(locale: string): Set<string> {
  let found = forms.get(locale);
  if (!found) forms.set(locale, (found = new Set(new Intl.PluralRules(locale).resolvedOptions().pluralCategories)));
  return found;
}

const same = (a: Set<string>, b: Set<string>) => a.size === b.size && [...a].every((value) => b.has(value));

function changed(kind: 'variable' | 'tag', before: Iterable<string>, after: Iterable<string>): MessageProblem[] {
  const [was, is] = [new Set(before), new Set(after)];
  return [
    ...[...was].filter((name) => !is.has(name)).map((name) => ({ code: `${kind}-missing` as const, name })),
    ...[...is].filter((name) => !was.has(name)).map((name) => ({ code: `${kind}-extra` as const, name })),
  ];
}

/** What a text in `locale` does not keep of its English message; empty when it fits. */
export function compareMessages(source: string, translation: string, locale: string): MessageProblem[] {
  // Most texts are words alone: nothing to keep, nothing to parse.
  if (!/[{<]/.test(source) && !/[{<]/.test(translation)) return [];
  const before = signature(source);
  let after: Signature;
  try {
    after = signature(translation);
  } catch {
    return [{ code: 'syntax' }];
  }
  const problems = changed('variable', before.variables.keys(), after.variables.keys());
  for (const [name, types] of before.variables) {
    const now = after.variables.get(name);
    if (now && !same(types, now)) problems.push({ code: 'variable-type', name, expected: [...types] });
  }
  problems.push(...changed('tag', before.tags, after.tags));
  // A variable that is lost, added or of another type is named above, once.
  for (const [key, want] of before.options) {
    const got = after.options.get(key);
    if (!got) continue;
    const name = key.slice(key.indexOf(':') + 1);
    // A select keeps its options; a language has its own plural forms (French adds `many`,
    // Japanese has no `one`).
    const has = (form: string) => form.startsWith('=') || pluralForms(locale).has(form);
    const plural = key.startsWith(TYPE[TYPE.plural]);
    const expected = plural ? [...want].filter(has) : [...want];
    const fits = plural
      ? expected.every((form) => form === 'many' || got.has(form)) && [...got].every(has)
      : same(want, got);
    if (!fits) problems.push({ code: 'options', name, expected });
  }
  return problems;
}

/**
 * A text as it is checked and saved. The apostrophe of a keyboard, right after a letter, becomes
 * the typographic one: before a `{` or a `<` ICU would read it as a quote (`d'{name}` shows
 * `d{name}`), and the translations are written with it elsewhere too. English keeps its own.
 */
export function tidyText(text: string, locale: string): string {
  return text.trim().replace(locale === 'en' ? /(\p{L})'(?=[{<])/gu : /(\p{L})'(?=[\p{L}{<])/gu, '$1’');
}
