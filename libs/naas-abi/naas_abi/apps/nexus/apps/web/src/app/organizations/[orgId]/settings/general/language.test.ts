import { describe, expect, it } from 'vitest';
import { languageChange, languageFrom } from './language';

describe('the organization’s default language (#2138)', () => {
  it('reads a language Nexus has, else none', () => {
    expect(languageFrom({ default_language: 'fr' })).toBe('fr');
    expect(languageFrom({ default_language: null })).toBe('');
    expect(languageFrom({ default_language: 'es' })).toBe('');
    expect(languageFrom(null)).toBe('');
  });

  it('sends it only when it changed, null to clear it', () => {
    expect(languageChange('', '')).toEqual({});
    expect(languageChange('', 'fr')).toEqual({ default_language: 'fr' });
    expect(languageChange('fr', '')).toEqual({ default_language: null });
  });
});
