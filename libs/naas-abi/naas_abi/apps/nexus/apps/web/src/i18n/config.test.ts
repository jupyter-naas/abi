import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { DEFAULT_LOCALE, isLocale, isRenderLocale, LANGUAGES, LOCALES, PSEUDO_LOCALE } from './config';

describe('the languages Nexus speaks (#2138)', () => {
  it('lists each once, English first, by its code and its own name', () => {
    expect(LOCALES).toEqual(['en', 'fr']);
    expect(DEFAULT_LOCALE).toBe('en');
    expect(new Set(LOCALES).size).toBe(LOCALES.length);
    expect(LANGUAGES.every((language) => language.name.trim().length > 0)).toBe(true);
  });

  it('reads the one file the API reads (languages.json), which names a catalog per language', () => {
    const file = path.resolve(__dirname, '../../../../languages.json');
    const entries: { code: string; name: string }[] = JSON.parse(fs.readFileSync(file, 'utf8'));
    expect(LANGUAGES).toEqual(entries);
    expect([...LOCALES]).toEqual(entries.map((entry) => entry.code));
    for (const code of LOCALES) {
      expect(fs.existsSync(path.resolve(__dirname, `../../messages/${code}.json`))).toBe(true);
    }
  });

  it('accepts the pseudo-language only where it is enabled (development)', () => {
    expect(isLocale('fr')).toBe(true);
    expect(isLocale('es')).toBe(false);
    expect(isLocale(PSEUDO_LOCALE)).toBe(false);
    expect(isRenderLocale(PSEUDO_LOCALE, true)).toBe(true);
    expect(isRenderLocale(PSEUDO_LOCALE, false)).toBe(false);
  });
});
