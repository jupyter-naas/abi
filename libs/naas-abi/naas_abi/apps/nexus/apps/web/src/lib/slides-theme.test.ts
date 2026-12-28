import { describe, expect, it } from 'vitest';
import { accentsDraft, accentsPayload } from './slides-theme';

describe('slides theme accents', () => {
  it('edits six accents, blank for derived', () => {
    expect(accentsDraft(null)).toEqual(['', '', '', '', '', '']);
    expect(accentsDraft(['#171c8f', null])).toEqual(['#171c8f', '', '', '', '', '']);
  });

  it('stores null for derived, and no list when all are', () => {
    expect(accentsPayload(['', '#ff375f', '', '', '', ''])).toEqual([null, '#ff375f', null, null, null, null]);
    expect(accentsPayload(['', ' ', '', '', '', ''])).toBeNull();
  });
});
