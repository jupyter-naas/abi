import { describe, expect, it } from 'vitest';
import { BREAKPOINTS, MEDIA } from './breakpoints';

describe('breakpoints', () => {
  it('writes the media queries from the same numbers', () => {
    expect(BREAKPOINTS).toEqual({ tablet: 768, desktop: 1024 });
    expect(MEDIA.phone).toBe('(max-width: 767px)');
    expect(MEDIA.tablet).toBe('(min-width: 768px) and (max-width: 1023px)');
    expect(MEDIA.desktop).toBe('(min-width: 1024px)');
  });
});
