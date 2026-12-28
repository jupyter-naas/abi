// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { compactCount, formatCost } from './usage-format';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

describe('compactCount', () => {
  it('makes large counts short', () => {
    expect(compactCount(950)).toBe('950');
    expect(compactCount(1200)).toBe('1.2k');
    expect(compactCount(200_000)).toBe('200k');
    expect(compactCount(3_000_000)).toBe('3M');
  });
});

describe('formatCost', () => {
  it('formats an ISO 4217 currency as money', () => {
    expect(formatCost(0.0123, 'USD')).toBe('$0.0123');
    expect(formatCost(2, 'EUR')).toBe('€2.00');
  });

  it('uses USD when the agent gives no currency', () => {
    expect(formatCost(1, '')).toBe('$1.00');
    expect(formatCost(1, null)).toBe('$1.00');
  });

  it('does not throw for a code that is not a currency: the amount and the code as they are', () => {
    expect(() => new Intl.NumberFormat('en-US', { style: 'currency', currency: 'credits' })).toThrow(RangeError);
    expect(formatCost(0.5, 'credits')).toBe('0.5 credits');
    expect(formatCost(12345.678912, 'tokens$')).toBe('12,345.6789 tokens$');
  });
});
