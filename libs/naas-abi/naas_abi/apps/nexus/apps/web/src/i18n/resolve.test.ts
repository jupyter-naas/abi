import { describe, expect, it } from 'vitest';
import { baseLocale, negotiateLocale, resolveLocale } from './resolve';

describe('resolveLocale (D4, #2186)', () => {
  const none = { pseudoEnabled: false };

  it('takes the person’s choice first, over the workspace and the organization', () => {
    expect(resolveLocale({ ...none, person: 'fr', workspace: 'en', organization: 'en' })).toBe('fr');
    expect(resolveLocale({ ...none, person: 'en', workspace: 'fr', organization: 'fr' })).toBe('en');
  });

  it('a person who chose none (Not set) gets the workspace’s language', () => {
    expect(resolveLocale({ ...none, person: null, workspace: 'fr', organization: 'en' })).toBe('fr');
    expect(resolveLocale({ ...none, workspace: 'en', organization: 'fr' })).toBe('en');
  });

  it('a workspace that sets none leaves the organization’s', () => {
    expect(resolveLocale({ ...none, person: null, workspace: null, organization: 'fr' })).toBe('fr');
    expect(resolveLocale({ ...none, organization: 'en' })).toBe('en');
  });

  it('else English: no platform default, and the browser’s language does not count', () => {
    expect(resolveLocale({ ...none })).toBe('en');
    expect(resolveLocale({ ...none, acceptLanguage: 'fr-CA,fr;q=0.9' })).toBe('en');
    expect(resolveLocale({ ...none, workspace: null, organization: null, acceptLanguage: 'fr' })).toBe('en');
  });

  it('skips a value Nexus does not have, at every step', () => {
    expect(resolveLocale({ ...none, person: 'es', workspace: 'de', organization: 'fr' })).toBe('fr');
    expect(resolveLocale({ ...none, person: '', workspace: 'xx', organization: 'yy' })).toBe('en');
  });

  describe('the sign-in page', () => {
    const signIn = { ...none, isAnonymousSignIn: true };

    it('without an organization (/auth/login) follows the browser, else English', () => {
      expect(resolveLocale({ ...signIn, acceptLanguage: 'fr-CA,fr;q=0.9,en;q=0.8' })).toBe('fr');
      expect(resolveLocale({ ...signIn, acceptLanguage: 'de-DE,de;q=0.9,fr;q=0.5' })).toBe('fr');
      expect(resolveLocale({ ...signIn, acceptLanguage: 'de,es;q=0.8' })).toBe('en');
      expect(resolveLocale({ ...signIn })).toBe('en');
    });

    it('with an organization (/org/<slug>/auth/login) follows that organization, not the browser', () => {
      expect(resolveLocale({ ...signIn, organization: 'fr', acceptLanguage: 'en' })).toBe('fr');
      expect(resolveLocale({ ...signIn, organization: 'en', acceptLanguage: 'fr' })).toBe('en');
    });

    it('nobody is identified: a person’s choice or a workspace does not apply', () => {
      expect(resolveLocale({ ...signIn, person: 'fr', workspace: 'fr', acceptLanguage: 'en' })).toBe('en');
      expect(resolveLocale({ ...signIn, person: 'en', organization: 'fr' })).toBe('fr');
    });
  });

  it('takes the pseudo-language as a choice only in development, everywhere', () => {
    expect(resolveLocale({ person: 'en-XA', workspace: 'fr', pseudoEnabled: true })).toBe('en-XA');
    expect(resolveLocale({ person: 'en-XA', isAnonymousSignIn: true, acceptLanguage: 'fr', pseudoEnabled: true })).toBe('en-XA');
    expect(resolveLocale({ person: 'en-XA', workspace: 'fr', pseudoEnabled: false })).toBe('fr');
  });
});

describe('a language an administrator added (#2193)', () => {
  const locales = ['en', 'fr', 'de', 'pt-BR'];

  it('counts at every level, once Nexus has it', () => {
    expect(resolveLocale({ person: 'de', workspace: 'fr', locales })).toBe('de');
    expect(resolveLocale({ workspace: 'de', locales })).toBe('de');
    expect(resolveLocale({ organization: 'pt-BR', locales })).toBe('pt-BR');
    expect(resolveLocale({ person: 'de', workspace: 'fr' })).toBe('fr');
  });

  it('is one the sign-in page may follow the browser to', () => {
    expect(resolveLocale({ isAnonymousSignIn: true, acceptLanguage: 'de-AT,fr;q=0.5', locales })).toBe('de');
    expect(resolveLocale({ isAnonymousSignIn: true, acceptLanguage: 'de-AT,fr;q=0.5' })).toBe('fr');
    expect(resolveLocale({ isAnonymousSignIn: true, organization: 'de', locales })).toBe('de');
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
    // A language an administrator added formats as itself.
    expect(baseLocale('de')).toBe('de');
  });
});
