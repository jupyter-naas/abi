import { describe, expect, it } from 'vitest';

import { hastText, isCompactCell } from './chat-table';

describe('isCompactCell', () => {
  it('keeps numbers, amounts and percentages on one line', () => {
    for (const cell of ['1,240,000 €', '+13.7 %', '−3.4 %', '2026-12-18', '1 410 000,00 € / 1 240 000,00 €']) {
      expect(isCompactCell(cell), cell).toBe(true);
    }
  });

  it('keeps short text on one line and lets prose wrap', () => {
    expect(isCompactCell('North America')).toBe(true);
    expect(isCompactCell('Change')).toBe(true);
    expect(isCompactCell('Two large contracts ended in September')).toBe(false);
  });
});

describe('hastText', () => {
  it('joins the text of nested nodes', () => {
    expect(
      hastText({
        type: 'element',
        children: [
          { type: 'text', value: '+13.7 ' },
          { type: 'element', children: [{ type: 'text', value: '%' }] },
        ],
      }),
    ).toBe('+13.7 %');
    expect(hastText(undefined)).toBe('');
  });
});
