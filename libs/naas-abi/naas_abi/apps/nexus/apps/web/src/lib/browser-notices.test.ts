import { describe, expect, it } from 'vitest';

import { isBenignBrowserNotice } from './browser-notices';

describe('isBenignBrowserNotice', () => {
  it('lets through the ResizeObserver loop notices browsers report as errors', () => {
    expect(isBenignBrowserNotice('ResizeObserver loop completed with undelivered notifications.')).toBe(true);
    expect(isBenignBrowserNotice('ResizeObserver loop limit exceeded')).toBe(true);
  });

  it('keeps every other error', () => {
    expect(isBenignBrowserNotice('TypeError: x is undefined')).toBe(false);
    expect(isBenignBrowserNotice('')).toBe(false);
    expect(isBenignBrowserNotice(undefined)).toBe(false);
  });
});
