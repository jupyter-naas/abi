import { describe, expect, it } from 'vitest';
import { ACCENT_PRESET_COLORS, PRESET_COLORS } from '@/stores/workspace';
import {
  MIN_ACCENT_CONTRAST,
  accentProblem,
  contrastOnWhite,
  foregroundOn,
  readableAccent,
  readableAccentChoices,
} from './accent-contrast';

describe('accent contrast', () => {
  it('measures the WCAG contrast on white', () => {
    expect(contrastOnWhite('#000000')).toBeCloseTo(21);
    expect(contrastOnWhite('#fff')).toBeCloseTo(1);
    expect(contrastOnWhite('red')).toBeNull();
  });

  it('offers a darker accent of the same hue, the same one as the API', () => {
    // The API's suggestions (core/accent_contrast.py) for the same colors.
    expect(readableAccent('#FCE500')).toBe('#827600');
    expect(readableAccent('#73B3F2')).toBe('#1476D7');
    for (const color of ['#FCE500', '#73B3F2', '#22c55e', '#1FA574']) {
      expect(contrastOnWhite(readableAccent(color) as string)).toBeGreaterThanOrEqual(MIN_ACCENT_CONTRAST);
    }
  });

  it('keeps a readable accent and does not judge what is not a hex color', () => {
    expect(readableAccent('#0055AA')).toBe('#0055AA');
    expect(accentProblem('#0055AA')).toBeNull();
    expect(accentProblem('')).toBeNull();
    expect(accentProblem('red')).toBeNull();
  });

  it('writes in ink on a pale color, and in white on a dark one', () => {
    expect(foregroundOn('#4ADE80')).toBe('240 6% 10%');
    expect(foregroundOn('#0055AA')).toBe('0 0% 100%');
    expect(foregroundOn('not a color')).toBe('0 0% 100%');
  });

  it('names the ratio and the fix of a pale accent', () => {
    const problem = accentProblem('#FCE500');
    expect(problem?.ratio).toBeCloseTo(1.28, 2);
    expect(problem?.suggestion).toBe('#827600');
  });

  it('offers accent presets that all read on white, unlike the primary presets', () => {
    expect(readableAccentChoices(ACCENT_PRESET_COLORS)).toEqual(ACCENT_PRESET_COLORS);
    expect(readableAccentChoices(PRESET_COLORS)).toEqual([]);
  });
});
