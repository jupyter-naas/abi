import { describe, expect, it } from 'vitest';
import { createTranslator } from 'next-intl';
import { pseudoMessage, pseudoMessages } from './pseudo';

describe('the pseudo-language (D8)', () => {
  it('accents the words, brackets them and makes them about 40 % longer', () => {
    const out = pseudoMessage('Save changes');
    expect(out.startsWith('[Šáṽé çĥáñĝéš')).toBe(true);
    expect(out.endsWith(']')).toBe(true);
    expect(out.length).toBeGreaterThanOrEqual(Math.round('Save changes'.length * 1.3));
  });

  it('keeps variables, plurals and tags working', () => {
    const messages = pseudoMessages({
      a: { b: '{count, plural, one {# file} other {# files}} in <b>{folder}</b>' },
    });
    const t = createTranslator({ locale: 'en', messages });
    const text = t.markup('a.b', { count: 2, folder: 'Docs', b: (chunks) => `*${chunks}*` });
    expect(text).toContain('2 ƒíļéš');
    expect(text).toContain('*Docs*');
    expect(text.startsWith('[')).toBe(true);
  });
});
