import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { parse } from '@formatjs/icu-messageformat-parser';
import { compareMessages, tidyText } from './compare';
import cases from './compare-cases.json';
import { CATALOG_LANGUAGES, DEFAULT_LOCALE } from './config';
import { flattenMessages, type MessageTree } from './overlay';

/**
 * The catalogs (D2): French has exactly the keys of `en.json`, the other languages no key it lacks
 * (one they miss shows the English, `completeMessages`), every message is valid ICU, and a
 * translation keeps its source's variables (with their types), plural and select options,
 * and tags. A message of the source names a place, so a missing or misspelled variable would show
 * raw (`{name}`) or throw in one language only.
 */

const MESSAGES_DIR = path.resolve(__dirname, '../../messages');

function readCatalog(code: string): MessageTree {
  return JSON.parse(fs.readFileSync(path.join(MESSAGES_DIR, `${code}.json`), 'utf8')) as MessageTree;
}

/** Every namespace and group, even empty: a language must hold the same shape. */
function groups(tree: MessageTree, prefix = ''): string[] {
  return Object.entries(tree).flatMap(([key, value]) =>
    typeof value === 'string' ? [] : [prefix ? `${prefix}.${key}` : key, ...groups(value, prefix ? `${prefix}.${key}` : key)],
  );
}

const source = flattenMessages(readCatalog(DEFAULT_LOCALE));

/** The languages every pull request keeps whole. */
const COMPLETE = ['en', 'fr'];

describe('message catalogs (#2138, D2)', () => {
  it('has one catalog per language, and a language per catalog', () => {
    const files = fs.readdirSync(MESSAGES_DIR).filter((f) => f.endsWith('.json')).map((f) => f.replace(/\.json$/, ''));
    expect(files.sort()).toEqual(CATALOG_LANGUAGES.map((l) => l.code).sort());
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

  for (const { code } of CATALOG_LANGUAGES.filter((l) => l.code !== DEFAULT_LOCALE)) {
    describe(code, () => {
      const catalog = readCatalog(code);
      const messages = flattenMessages(catalog);

      if (COMPLETE.includes(code)) {
        it('has exactly the keys of en.json', () => {
          const missing = [...source.keys()].filter((key) => !messages.has(key));
          const extra = [...messages.keys()].filter((key) => !source.has(key));
          expect({ missing, extra }).toEqual({ missing: [], extra: [] });
          expect(groups(catalog)).toEqual(groups(readCatalog(DEFAULT_LOCALE)));
        });
      } else {
        it('has no key en.json lacks', () => {
          const extra = [...messages.keys()].filter((key) => !source.has(key));
          expect(extra, 'Run `pnpm i18n:prune`').toEqual([]);
        });
      }

      it('keeps the variables, plural forms and tags of each English message, as valid ICU', () => {
        const problems: string[] = [];
        for (const [key, english] of source) {
          const translated = messages.get(key);
          if (translated === undefined) continue;
          problems.push(...compareMessages(english, translated, code).map((p) => `${key}: ${JSON.stringify(p)}`));
        }
        const hint = COMPLETE.includes(code) ? undefined : 'Translate it, or run `pnpm i18n:prune`: the English shows until then';
        expect(problems, hint).toEqual([]);
      });

      it('translates with typographic apostrophes (an ASCII one starts an ICU quote)', () => {
        const ascii = [...messages].filter(([, message]) => /[A-Za-zÀ-ÿ]'[A-Za-zÀ-ÿ]/.test(message)).map(([key]) => key);
        expect(ascii).toEqual([]);
      });
    });
  }
});

describe('compareMessages', () => {
  // The API runs the same cases (`apps/api/app/services/languages/icu_test.py`).
  for (const { why, source: english, translation, language, problems } of cases) {
    it(why, () => {
      const found = compareMessages(english, translation, language);
      expect(found.map((p) => (p.code === 'syntax' ? p.code : `${p.code}:${p.name}`)).sort()).toEqual([...problems].sort());
    });
  }
});

describe('tidyText', () => {
  it('writes the apostrophe of a keyboard so that ICU does not read a quote', () => {
    expect(tidyText(" l'agent d'{name} ", 'fr')).toBe('l’agent d’{name}');
    expect(tidyText("aujourd'<b>hui</b>", 'fr')).toBe('aujourd’<b>hui</b>');
    expect(compareMessages('Delete {name}', tidyText("Suppression d'{name}", 'fr'), 'fr')).toEqual([]);
  });

  it('leaves quotes that are meant, and English, as they are', () => {
    expect(tidyText("Lancez /'<slug>' ou ''{x}''", 'fr')).toBe("Lancez /'<slug>' ou ''{x}''");
    expect(tidyText("Don't", 'en')).toBe("Don't");
  });

  it('changes no text of the catalogs', () => {
    for (const { code } of CATALOG_LANGUAGES) {
      const changed = [...flattenMessages(readCatalog(code))].filter(([, text]) => tidyText(text, code) !== text.trim());
      expect(changed).toEqual([]);
    }
  });
});
