import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { parse } from '@formatjs/icu-messageformat-parser';
import { compareMessages, tidyText } from './compare';
import cases from './compare-cases.json';
import { CATALOG_LANGUAGES, DEFAULT_LOCALE } from './config';
import { completeMessages, flattenMessages, type MessageTree } from './overlay';
import { translationGaps } from './translation-checks';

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

/**
 * The messages that do not keep the variables, forms or tags of the English. Where a language that
 * lags shows the English itself, that text has the plural forms of English, not of the language.
 */
function misfits(messages: ReadonlyMap<string, string>, code: string): string[] {
  return [...source].flatMap(([key, english]) => {
    const text = messages.get(key);
    return text === undefined ? [] : compareMessages(english, text, text === english ? DEFAULT_LOCALE : code).map((p) => `${key}: ${JSON.stringify(p)}`);
  });
}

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

  describe('fr', () => {
    const catalog = readCatalog('fr');
    const messages = flattenMessages(catalog);

    it('has exactly the keys of en.json', () => {
      const missing = [...source.keys()].filter((key) => !messages.has(key));
      const extra = [...messages.keys()].filter((key) => !source.has(key));
      expect({ missing, extra }).toEqual({ missing: [], extra: [] });
      expect(groups(catalog)).toEqual(groups(readCatalog(DEFAULT_LOCALE)));
    });

    it('keeps the variables, plural forms and tags of each English message, as valid ICU', () => {
      expect(misfits(messages, 'fr')).toEqual([]);
    });

    it('translates with typographic apostrophes (an ASCII one starts an ICU quote)', () => {
      const ascii = [...messages].filter(([, message]) => /[A-Za-zÀ-ÿ]'[A-Za-zÀ-ÿ]/.test(message)).map(([key]) => key);
      expect(ascii).toEqual([]);
    });
  });

  // Nothing here asks a pull request to touch these files: what they lack, or what no longer fits,
  // shows the English (README, "Languages that may lag").
  for (const { code } of CATALOG_LANGUAGES.filter((l) => l.code !== DEFAULT_LOCALE && l.code !== 'fr')) {
    it(`${code} may lag: what a page shows is whole, and fits every English message`, () => {
      const shown = flattenMessages(completeMessages(readCatalog(DEFAULT_LOCALE), readCatalog(code), code));
      expect([...shown.keys()]).toEqual([...source.keys()]);
      expect(misfits(shown, code)).toEqual([]);
    });

    // A document is opened from git alone: an old translation must not say otherwise.
    it(`${code} names no coding workspace on the page of a document, a workbook or a deck`, () => {
      const shown = flattenMessages(completeMessages(readCatalog(DEFAULT_LOCALE), readCatalog(code), code));
      expect([...shown].filter(([key, text]) => key.startsWith('documents.') && /coder/i.test(text))).toEqual([]);
    });

    // Read in the translation alone, so a change to the English never trips it.
    it(`${code} writes the plural forms and the isolates its language needs (translation-checks.ts)`, () => {
      const gaps = [...flattenMessages(readCatalog(code))].flatMap(([key, text]) => translationGaps(text, code).map((gap) => `${key}: ${gap}`));
      expect(gaps).toEqual([]);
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
