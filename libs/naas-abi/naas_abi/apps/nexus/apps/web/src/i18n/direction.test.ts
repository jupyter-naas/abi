import { describe, expect, it } from 'vitest';
import languages from '../../../../languages.json';
import { PSEUDO_LOCALE, PSEUDO_RTL_LOCALE } from './config';
import { isRtlLocale, localeDirection } from './direction';

describe('the direction of a language (#2241, D1)', () => {
  it('reads Arabic, Hebrew, Persian and Urdu right to left, with or without a region', () => {
    for (const code of ['ar', 'ar-EG', 'he', 'iw', 'fa', 'fa-AF', 'ur', 'ps', 'ckb', 'yi']) {
      expect(localeDirection(code), code).toBe('rtl');
    }
  });

  it('reads every language Nexus has a catalog for left to right', () => {
    for (const { code } of languages) expect(localeDirection(code), code).toBe('ltr');
  });

  it('follows a script named in the code', () => {
    expect(localeDirection('az-Arab')).toBe('rtl');
    expect(localeDirection('pa-Arab-PK')).toBe('rtl');
    expect(localeDirection('ku-Latn')).toBe('ltr');
    expect(localeDirection('uz-arab')).toBe('rtl');
  });

  it('reads the mirrored pseudo-language right to left, the other one left to right', () => {
    expect(localeDirection(PSEUDO_RTL_LOCALE)).toBe('rtl');
    expect(localeDirection(PSEUDO_LOCALE)).toBe('ltr');
  });

  it('reads nothing, or an unknown code, left to right', () => {
    expect(localeDirection(null)).toBe('ltr');
    expect(localeDirection('')).toBe('ltr');
    expect(isRtlLocale('xx')).toBe(false);
    expect(isRtlLocale('ar')).toBe(true);
  });
});
