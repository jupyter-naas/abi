import { describe, expect, it } from 'vitest';
import { LRI, PDI } from './bidi';
import { translationGaps } from './translation-checks';

const SIX = 'zero {# ملف} one {ملف واحد} two {ملفان} few {# ملفات} many {# ملفًا} other {# ملف}';

describe('translationGaps (#2250)', () => {
  it('asks an Arabic plural for its six forms, and keeps =N options as they are', () => {
    expect(translationGaps(`{count, plural, ${SIX}}`, 'ar')).toEqual([]);
    expect(translationGaps(`{count, plural, =0 {لا ملفات} ${SIX}}`, 'ar')).toEqual([]);
    expect(translationGaps('{count, plural, one {ملف واحد} other {# ملف}}', 'ar')).toEqual([
      'plural count lacks zero, two, few, many',
    ]);
  });

  it('finds a plural inside a select or a tag', () => {
    const text = '{kind, select, a {<b>{n, plural, one {x} other {y}}</b>} other {z}}';
    expect(translationGaps(text, 'ar')).toEqual(['plural n lacks zero, two, few, many']);
  });

  it('leaves the plurals of the other languages to compare.ts', () => {
    expect(translationGaps('{count, plural, one {# fichier} other {# fichiers}}', 'fr')).toEqual([]);
  });

  it('asks a range or a ratio in a right-to-left text to be isolated left to right', () => {
    expect(translationGaps('{start}–{end} من {total}', 'ar')).toEqual([
      '{start}–{end} is not isolated left to right (U+2066 … U+2069)',
    ]);
    expect(translationGaps(`${LRI}{start}–{end}${PDI} من {total}`, 'ar')).toEqual([]);
    expect(translationGaps(`(${LRI}{index}/{count}${PDI})`, 'ar')).toEqual([]);
    expect(translationGaps('{used} / {max}', 'ar')).toHaveLength(1);
    expect(translationGaps(`${LRI}{a}${PDI} / {b}`, 'ar')).toHaveLength(1);
    expect(translationGaps('معتدل (10-18)', 'ar')).toHaveLength(1);
    expect(translationGaps(`معتدل (${LRI}10-18${PDI}) بترميز ISO-8859-15`, 'ar')).toEqual([]);
  });

  it('leaves the ranges of a left-to-right language as they are', () => {
    expect(translationGaps('Lignes {start}–{end} sur {total}', 'fr')).toEqual([]);
  });
});
