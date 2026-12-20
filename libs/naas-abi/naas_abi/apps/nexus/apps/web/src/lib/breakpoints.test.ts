import { describe, expect, it } from 'vitest';
import { BREAKPOINTS, MEDIA, mobileMediaQuery } from './breakpoints';

describe('breakpoints', () => {
  it('writes the media queries from the same numbers', () => {
    expect(BREAKPOINTS).toEqual({ tablet: 768, desktop: 1024, phoneLandscapeHeight: 500 });
    expect(MEDIA.phone).toBe('(max-width: 767px)');
    expect(MEDIA.tablet).toBe('(min-width: 768px) and (max-width: 1023px)');
    expect(MEDIA.desktop).toBe('(min-width: 1024px)');
  });

  it('holds the one phone query: narrow, or a touch screen held sideways', () => {
    expect(MEDIA.mobile).toBe('(max-width: 767px), (max-height: 500px) and (pointer: coarse)');
    expect(MEDIA.mobile).toBe(mobileMediaQuery());
    expect(mobileMediaQuery(1024)).toMatch(/^\(max-width: 1023px\), \(max-height: 500px\)/);
  });
});
