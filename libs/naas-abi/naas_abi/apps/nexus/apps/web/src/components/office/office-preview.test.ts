import { describe, expect, it } from 'vitest';
import { countOfficeParts, officeOpenValue, parseOfficeOpen } from './office-preview';

describe('?open=', () => {
  it('reads an item, a template, or nothing', () => {
    expect(parseOfficeOpen('q3-review')).toEqual({ type: 'item', slug: 'q3-review' });
    expect(parseOfficeOpen('template:acme/house-v1')).toEqual({ type: 'template', id: 'acme/house-v1' });
    expect(parseOfficeOpen('template:')).toBeNull();
    expect(parseOfficeOpen('')).toBeNull();
    expect(parseOfficeOpen(null)).toBeNull();
  });

  it('writes back what it reads', () => {
    for (const value of ['q3-review', 'template:acme/house-v1']) {
      expect(officeOpenValue(parseOfficeOpen(value)!)).toBe(value);
    }
  });
});

describe('countOfficeParts', () => {
  it('counts the parts the kind can cut out of the HTML', () => {
    const html = '<section>1</section><section>2</section><section>3</section>';
    const prepare = (source: string, index: number) => source.split('<section>').slice(1)[index] ?? null;
    expect(countOfficeParts(html, prepare)).toBe(3);
    expect(countOfficeParts('', prepare)).toBe(0);
  });

  it('stops at a bound when the HTML never runs out', () => {
    expect(countOfficeParts('x', () => 'part')).toBe(200);
  });
});
