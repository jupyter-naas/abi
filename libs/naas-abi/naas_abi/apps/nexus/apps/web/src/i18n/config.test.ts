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

  it('agrees with the API, which validates what an account and an organization save', () => {
    const python = fs.readFileSync(
      path.resolve(__dirname, '../../../api/app/core/languages.py'),
      'utf8',
    );
    const declared = /SUPPORTED_LANGUAGES[^=]*=\s*\(([^)]*)\)/.exec(python)?.[1] ?? '';
    expect([...declared.matchAll(/"([^"]+)"/g)].map((m) => m[1])).toEqual([...LOCALES]);
  });

  it('accepts the pseudo-language only where it is enabled (development)', () => {
    expect(isLocale('fr')).toBe(true);
    expect(isLocale('es')).toBe(false);
    expect(isLocale(PSEUDO_LOCALE)).toBe(false);
    expect(isRenderLocale(PSEUDO_LOCALE, true)).toBe(true);
    expect(isRenderLocale(PSEUDO_LOCALE, false)).toBe(false);
  });
});
