// @vitest-environment jsdom
import type { DragEvent } from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { dropsAfter } from './drop-after';

/** A drag over a header 100px wide, from x = 200 to 300. */
function dragOver(clientX: number): DragEvent<Element> {
  const header = document.createElement('div');
  document.body.append(header);
  header.getBoundingClientRect = () => ({ left: 200, right: 300, width: 100, top: 0, bottom: 20, height: 20, x: 200, y: 0, toJSON: () => ({}) });
  return { clientX, currentTarget: header } as unknown as DragEvent<Element>;
}

describe('dropsAfter (#2241)', () => {
  afterEach(() => {
    document.documentElement.removeAttribute('dir');
    document.body.innerHTML = '';
  });

  it('drops after past the middle toward the end of the line', () => {
    expect(dropsAfter(dragOver(280))).toBe(true);
    expect(dropsAfter(dragOver(220))).toBe(false);
    document.documentElement.setAttribute('dir', 'rtl');
    expect(dropsAfter(dragOver(220))).toBe(true);
    expect(dropsAfter(dragOver(280))).toBe(false);
  });
});
