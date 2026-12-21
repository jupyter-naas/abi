import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { parse, TYPE, type MessageFormatElement } from '@formatjs/icu-messageformat-parser';
import { LANGUAGES, DEFAULT_LOCALE } from './config';

/**
 * The catalogs (D2): every language has exactly the keys of `en.json`, every message is valid ICU,
 * and a translation keeps its source's variables (with their types), plural and select options,
 * and tags. A message of the source names a place, so a missing or misspelled variable would show
 * raw (`{name}`) or throw in one language only.
 */

const MESSAGES_DIR = path.resolve(__dirname, '../../messages');

type Tree = { [key: string]: string | Tree };

function readCatalog(code: string): Tree {
  return JSON.parse(fs.readFileSync(path.join(MESSAGES_DIR, `${code}.json`), 'utf8')) as Tree;
}

/** Every message of a catalog, by its dotted key. */
function flatten(tree: Tree, prefix = ''): Map<string, string> {
  const out = new Map<string, string>();
  for (const [key, value] of Object.entries(tree)) {
    const full = prefix ? `${prefix}.${key}` : key;
    if (typeof value === 'string') out.set(full, value);
    else for (const [k, v] of flatten(value, full)) out.set(k, v);
  }
  return out;
}

/** Every namespace and group, even empty: a language must hold the same shape. */
function groups(tree: Tree, prefix = ''): string[] {
  return Object.entries(tree).flatMap(([key, value]) =>
    typeof value === 'string' ? [] : [prefix ? `${prefix}.${key}` : key, ...groups(value, prefix ? `${prefix}.${key}` : key)],
  );
}

/**
 * What a translation must keep of its source: each variable with its type, each tag, and the
 * options of each select (exact) and plural (`other`, the `=n` ones, and the categories the
 * language has).
 */
function signature(elements: MessageFormatElement[], out = new Map<string, Set<string>>()) {
  const note = (key: string, value: string) => out.set(key, (out.get(key) ?? new Set()).add(value));
  for (const el of elements) {
    switch (el.type) {
      case TYPE.argument:
      case TYPE.number:
      case TYPE.date:
      case TYPE.time:
        note(`var:${el.value}`, TYPE[el.type]);
        break;
      case TYPE.tag:
        note(`tag:${el.value}`, 'tag');
        signature(el.children, out);
        break;
      case TYPE.select:
      case TYPE.plural:
        note(`var:${el.value}`, TYPE[el.type]);
        for (const [option, { value }] of Object.entries(el.options)) {
          note(`${TYPE[el.type]}:${el.value}`, option);
          signature(value, out);
        }
        break;
      default:
        break;
    }
  }
  return out;
}

function pluralCategories(locale: string): Set<string> {
  return new Set(new Intl.PluralRules(locale).resolvedOptions().pluralCategories);
}

/** The differences between a source message and its translation, if any. */
function compareMessages(source: string, translation: string, locale: string): string[] {
  const a = signature(parse(source, { ignoreTag: false }));
  const b = signature(parse(translation, { ignoreTag: false }));
  const problems: string[] = [];
  const categories = pluralCategories(locale);
  for (const key of new Set([...a.keys(), ...b.keys()])) {
    const want = a.get(key) ?? new Set<string>();
    const got = b.get(key) ?? new Set<string>();
    if (key.startsWith('plural:')) {
      // A language has its own plural forms: French adds `many`, English has no `few`.
      const required = [...want].filter((o) => o === 'other' || o.startsWith('=') || categories.has(o));
      const allowed = (o: string) => o === 'other' || o.startsWith('=') || categories.has(o);
      const missing = required.filter((o) => !got.has(o) && o !== 'many');
      const extra = [...got].filter((o) => !allowed(o));
      if (missing.length || extra.length) problems.push(`${key}: options ${[...got].join(', ')}, expected ${required.join(', ')}`);
      continue;
    }
    const same = want.size === got.size && [...want].every((v) => got.has(v));
    if (!same) problems.push(`${key}: ${[...want].join(', ') || 'absent'} in English, ${[...got].join(', ') || 'absent'} here`);
  }
  return problems;
}

const source = flatten(readCatalog(DEFAULT_LOCALE));

describe('message catalogs (#2138, D2)', () => {
  it('has one catalog per language, and a language per catalog', () => {
    const files = fs.readdirSync(MESSAGES_DIR).filter((f) => f.endsWith('.json')).map((f) => f.replace(/\.json$/, ''));
    expect(files.sort()).toEqual(LANGUAGES.map((l) => l.code).sort());
  });

  it('writes every English message as valid ICU', () => {
    const invalid: string[] = [];
    for (const [key, message] of source) {
      try {
        parse(message, { ignoreTag: false });
      } catch (error) {
        invalid.push(`${key}: ${(error as Error).message}`);
      }
    }
    expect(invalid).toEqual([]);
  });

  for (const { code } of LANGUAGES.filter((l) => l.code !== DEFAULT_LOCALE)) {
    describe(code, () => {
      const catalog = readCatalog(code);
      const messages = flatten(catalog);

      it('has exactly the keys of en.json', () => {
        const missing = [...source.keys()].filter((key) => !messages.has(key));
        const extra = [...messages.keys()].filter((key) => !source.has(key));
        expect({ missing, extra }).toEqual({ missing: [], extra: [] });
        expect(groups(catalog)).toEqual(groups(readCatalog(DEFAULT_LOCALE)));
      });

      it('keeps the variables, plural forms and tags of each English message, as valid ICU', () => {
        const problems: string[] = [];
        for (const [key, english] of source) {
          const translated = messages.get(key);
          if (translated === undefined) continue;
          try {
            problems.push(...compareMessages(english, translated, code).map((p) => `${key}: ${p}`));
          } catch (error) {
            problems.push(`${key}: ${(error as Error).message}`);
          }
        }
        expect(problems).toEqual([]);
      });

      it('translates with typographic apostrophes (an ASCII one starts an ICU quote)', () => {
        const ascii = [...messages].filter(([, message]) => /[A-Za-zÀ-ÿ]'[A-Za-zÀ-ÿ]/.test(message)).map(([key]) => key);
        expect(ascii).toEqual([]);
      });
    });
  }
});

describe('compareMessages', () => {
  it('accepts a translation that keeps the structure, with its own plural forms', () => {
    expect(compareMessages('{count, plural, one {# file} other {# files}}', '{count, plural, one {# fichier} many {# fichiers} other {# fichiers}}', 'fr')).toEqual([]);
    expect(compareMessages('Hello <b>{name}</b>', 'Bonjour <b>{name}</b>', 'fr')).toEqual([]);
  });

  it('names a lost variable, a renamed tag, a changed type or a missing option', () => {
    expect(compareMessages('Hello {name}', 'Bonjour', 'fr')).toHaveLength(1);
    expect(compareMessages('<b>{name}</b>', '<strong>{name}</strong>', 'fr')).toHaveLength(2);
    expect(compareMessages('{n, number}', '{n}', 'fr')).toHaveLength(1);
    expect(compareMessages('{n, plural, =0 {none} other {#}}', '{n, plural, other {#}}', 'fr')).toHaveLength(1);
    expect(compareMessages('{kind, select, a {A} other {B}}', '{kind, select, b {A} other {B}}', 'fr')).toHaveLength(1);
  });
});
