import { describe, expect, it } from 'vitest';
import { languageChange, languageFrom } from './language';

describe('the organization’s language (#2186)', () => {
  it('reads a language Nexus has, else English: an organization always has one', () => {
    expect(languageFrom({ default_language: 'fr' })).toBe('fr');
    expect(languageFrom({ default_language: 'en' })).toBe('en');
    expect(languageFrom({ default_language: null })).toBe('en');
    expect(languageFrom({ default_language: 'spanish' })).toBe('en');
    expect(languageFrom(null)).toBe('en');
  });

  it('sends it only when it changed, and never empty', () => {
    expect(languageChange('en', 'en')).toEqual({});
    expect(languageChange('en', 'fr')).toEqual({ default_language: 'fr' });
    expect(languageChange('fr', 'en')).toEqual({ default_language: 'en' });
    expect(languageChange('fr', '')).toEqual({});
  });
});
