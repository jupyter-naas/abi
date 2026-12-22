import { describe, expect, it } from 'vitest';
import { languageChange, languageOf } from './language';

describe('the workspace’s language (#2186)', () => {
  it('reads a language Nexus has, else Not set', () => {
    expect(languageOf('fr')).toBe('fr');
    expect(languageOf('en')).toBe('en');
    expect(languageOf(undefined)).toBe('');
    expect(languageOf(null)).toBe('');
    expect(languageOf('spanish')).toBe('');
  });

  it('sends it only when it changed, an empty string for Not set', () => {
    expect(languageChange('', '')).toEqual({});
    expect(languageChange('fr', 'fr')).toEqual({});
    expect(languageChange('', 'fr')).toEqual({ language: 'fr' });
    expect(languageChange('fr', 'en')).toEqual({ language: 'en' });
    expect(languageChange('fr', '')).toEqual({ language: '' });
    expect(languageChange('', 'spanish')).toEqual({});
  });
});
