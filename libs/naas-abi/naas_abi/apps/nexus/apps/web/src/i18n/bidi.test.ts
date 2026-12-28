// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { inlineStep, isRtlElement, ltrText, startPanelDelta } from './bidi';

describe('right to left in code (#2241)', () => {
  afterEach(() => {
    document.documentElement.removeAttribute('dir');
    document.body.innerHTML = '';
  });

  it('isolates a string left to right', () => {
    expect(ltrText('13 / 16')).toBe('\u206613 / 16\u2069');
  });

  it('reads an element’s direction from its page, or its own dir', () => {
    document.body.innerHTML = '<div id="a"></div><div dir="ltr"><span id="b"></span></div>';
    expect(isRtlElement(document.getElementById('a'))).toBe(false);
    document.documentElement.setAttribute('dir', 'rtl');
    expect(isRtlElement(document.getElementById('a'))).toBe(true);
    expect(isRtlElement(document.getElementById('b'))).toBe(false);
    expect(isRtlElement(null)).toBe(false);
  });

  it('turns arrow keys and pointer moves right to left', () => {
    document.body.innerHTML = '<div id="a"></div>';
    const element = document.getElementById('a');
    expect(inlineStep('ArrowRight', element)).toBe(1);
    expect(startPanelDelta(12, element)).toBe(12);
    document.documentElement.setAttribute('dir', 'rtl');
    expect(inlineStep('ArrowRight', element)).toBe(-1);
    expect(inlineStep('ArrowLeft', element)).toBe(1);
    expect(inlineStep('Home', element)).toBe(null);
    expect(startPanelDelta(12, element)).toBe(-12);
  });
});
