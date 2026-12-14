import { createElement } from 'react';
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { Progress, progressPercent } from './progress';

describe('progressPercent', () => {
  it('is the share of the work done, kept between 0 and 100', () => {
    expect(progressPercent(25, 100)).toBe(25);
    expect(progressPercent(150, 100)).toBe(100);
    expect(progressPercent(-1, 100)).toBe(0);
    expect(progressPercent(0, 0)).toBe(0);
    expect(progressPercent(3, 0)).toBe(100);
  });

  it('is unknown without both figures', () => {
    expect(progressPercent(undefined, 100)).toBeUndefined();
    expect(progressPercent(3, undefined)).toBeUndefined();
    expect(progressPercent(Number.NaN, 100)).toBeUndefined();
  });
});

describe('Progress', () => {
  it('says how far along it is', () => {
    const html = renderToString(createElement(Progress, { value: 1, max: 4, label: 'Preparing' }));
    expect(html).toContain('role="progressbar"');
    expect(html).toContain('aria-valuenow="25"');
    expect(html).toContain('width:25%');
    expect(html).toContain('data-state="determinate"');
  });

  it('shows work going on when nothing is known yet', () => {
    const html = renderToString(createElement(Progress, { label: 'Preparing' }));
    expect(html).toContain('data-state="indeterminate"');
    expect(html).not.toContain('aria-valuenow');
  });
});
