import { describe, expect, it } from 'vitest';

import { isUrlText, urlBreakSegments } from './url-wrap';

describe('urlBreakSegments', () => {
  it('breaks after separators, never inside a word', () => {
    expect(
      urlBreakSegments('https://example.com/reports/2026/q4/revenue-by-region.csv?x=1&y=2'),
    ).toEqual([
      'https://',
      'example.',
      'com/',
      'reports/',
      '2026/',
      'q4/',
      'revenue-',
      'by-',
      'region.',
      'csv?',
      'x=',
      '1&',
      'y=',
      '2',
    ]);
  });

  it('keeps the URL whole when joined back', () => {
    const url = 'https://a.example.org//double//slash#frag_ment';
    expect(urlBreakSegments(url).join('')).toBe(url);
  });

  it('leaves a word without separators in one piece', () => {
    expect(urlBreakSegments('example')).toEqual(['example']);
  });
});

describe('isUrlText', () => {
  it('is true only for a link text that is itself a URL', () => {
    expect(isUrlText('https://example.com/a')).toBe(true);
    expect(isUrlText('example.com')).toBe(false);
    expect(isUrlText('see https://example.com')).toBe(false);
    expect(isUrlText(['https://example.com'])).toBe(false);
  });
});
