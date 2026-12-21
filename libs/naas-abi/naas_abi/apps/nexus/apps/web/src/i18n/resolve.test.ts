import { describe, expect, it } from 'vitest';
import { baseLocale, negotiateLocale, resolveLocale } from './resolve';

describe('resolveLocale (D4)', () => {
  const none = { pseudoEnabled: false };

  it('takes the person’s choice first, mirrored in a cookie', () => {
    expect(resolveLocale({ ...none, choice: 'fr', organization: 'en', platform: 'en', acceptLanguage: 'en' })).toBe('fr');
  });

  it('else, inside a workspace, its organization’s default', () => {
    expect(resolveLocale({ ...none, organization: 'fr', platform: 'en', acceptLanguage: 'en' })).toBe('fr');
  });

  it('else the platform’s default', () => {
    expect(resolveLocale({ ...none, platform: 'fr', acceptLanguage: 'en-US' })).toBe('fr');
  });

  it('else the browser’s language when Nexus has it', () => {
    expect(resolveLocale({ ...none, acceptLanguage: 'fr-CA,fr;q=0.9,en;q=0.8' })).toBe('fr');
    expect(resolveLocale({ ...none, acceptLanguage: 'de-DE,de;q=0.9,fr;q=0.5' })).toBe('fr');
  });

  it('else English', () => {
    expect(resolveLocale({ ...none })).toBe('en');
    expect(resolveLocale({ ...none, acceptLanguage: 'de,es;q=0.8' })).toBe('en');
  });

  it('skips a value Nexus does not have, at every step', () => {
    expect(resolveLocale({ ...none, choice: 'es', organization: 'de', platform: 'xx', acceptLanguage: 'fr' })).toBe('fr');
    expect(resolveLocale({ ...none, choice: '', organization: null, platform: undefined })).toBe('en');
  });

  it('takes the pseudo-language as a choice only in development', () => {
    expect(resolveLocale({ choice: 'en-XA', pseudoEnabled: true })).toBe('en-XA');
    expect(resolveLocale({ choice: 'en-XA', pseudoEnabled: false, acceptLanguage: 'fr' })).toBe('fr');
  });
});

describe('negotiateLocale', () => {
  it('follows the weights, then the order', () => {
    expect(negotiateLocale('en;q=0.5,fr;q=0.9')).toBe('fr');
    expect(negotiateLocale('fr,en')).toBe('fr');
    expect(negotiateLocale('EN-gb')).toBe('en');
  });

  it('ignores the wildcard, zero weights and nonsense', () => {
    expect(negotiateLocale('*')).toBeNull();
    expect(negotiateLocale('fr;q=0,de')).toBeNull();
    expect(negotiateLocale('')).toBeNull();
    expect(negotiateLocale(null)).toBeNull();
  });
});

describe('baseLocale', () => {
  it('formats the pseudo-language as English', () => {
    expect(baseLocale('en-XA')).toBe('en');
    expect(baseLocale('fr')).toBe('fr');
    expect(baseLocale('zz')).toBe('en');
  });
});
