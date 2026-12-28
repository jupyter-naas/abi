import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { DEFAULT_LOCALE, CATALOG_LANGUAGES, isLanguageChoice, isLanguageCode, isLocale, LOCALES, PSEUDO_LOCALE } from './config';

describe('the languages Nexus speaks (#2138)', () => {
  it('lists each once, English then French first, by its code and its own name', () => {
    expect(LOCALES.slice(0, 2)).toEqual(['en', 'fr']);
    expect(DEFAULT_LOCALE).toBe('en');
    expect(new Set(LOCALES).size).toBe(LOCALES.length);
    expect(CATALOG_LANGUAGES.every((language) => language.name.trim().length > 0)).toBe(true);
  });

  it('reads the one file the API reads (languages.json), which names a catalog per language', () => {
    const file = path.resolve(__dirname, '../../../../languages.json');
    const entries: { code: string; name: string }[] = JSON.parse(fs.readFileSync(file, 'utf8'));
    expect(CATALOG_LANGUAGES).toEqual(entries);
    expect([...LOCALES]).toEqual(entries.map((entry) => entry.code));
    for (const code of LOCALES) {
      expect(fs.existsSync(path.resolve(__dirname, `../../messages/${code}.json`))).toBe(true);
    }
  });

  it('accepts the pseudo-language only where it is enabled (development)', () => {
    expect(isLocale('fr')).toBe(true);
    expect(isLocale('pl')).toBe(false);
    expect(isLocale(PSEUDO_LOCALE)).toBe(false);
    expect(isLanguageChoice(PSEUDO_LOCALE, true)).toBe(true);
    expect(isLanguageChoice(PSEUDO_LOCALE, false)).toBe(false);
  });

  it('tells a language code by its shape, as the API does: an administrator adds languages', () => {
    for (const code of ['en', 'it', 'pt-BR', 'zh-Hant', 'zh-Hant-TW', 'es-419']) expect(isLanguageCode(code)).toBe(true);
    for (const code of [null, '', 'FR', 'fr_FR', 'français', PSEUDO_LOCALE, 'fr\n']) expect(isLanguageCode(code)).toBe(false);
    expect(isLocale('it', ['en', 'it'])).toBe(true);
  });
});
