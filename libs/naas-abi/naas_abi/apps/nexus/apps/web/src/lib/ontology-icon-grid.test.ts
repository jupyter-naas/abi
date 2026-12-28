// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import type { KeyboardEvent } from 'react';
import { moveInIconGrid } from './ontology-icon-library';

/** A grid of 20 buttons (8 a row), the third disabled, with the focus on `focused`. */
function grid(focused: number): HTMLElement {
  const element = document.createElement('div');
  for (let i = 0; i < 20; i++) {
    const button = document.createElement('button');
    button.dataset.index = String(i);
    if (i === 2) button.disabled = true;
    element.append(button);
  }
  document.body.append(element);
  element.querySelectorAll('button')[focused].focus();
  return element;
}

function press(element: HTMLElement, key: string): string | undefined {
  let prevented = false;
  moveInIconGrid({ key, currentTarget: element, preventDefault: () => { prevented = true; }, stopPropagation: () => {} } as unknown as KeyboardEvent<HTMLElement>);
  return prevented ? (document.activeElement as HTMLElement).dataset.index : undefined;
}

describe('moveInIconGrid (#2241)', () => {
  afterEach(() => {
    document.documentElement.removeAttribute('dir');
    document.body.innerHTML = '';
  });

  it('moves along a row, left to right, skipping disabled buttons', () => {
    expect(press(grid(0), 'ArrowRight')).toBe('1');
    expect(press(grid(1), 'ArrowRight')).toBe('3');
    expect(press(grid(3), 'ArrowLeft')).toBe('1');
  });

  it('turns the arrows right to left', () => {
    document.documentElement.setAttribute('dir', 'rtl');
    expect(press(grid(3), 'ArrowRight')).toBe('1');
    expect(press(grid(0), 'ArrowLeft')).toBe('1');
  });

  it('moves a row up and down, to the first and the last, within the grid', () => {
    expect(press(grid(0), 'ArrowDown')).toBe('9');
    expect(press(grid(9), 'ArrowUp')).toBe('0');
    expect(press(grid(5), 'Home')).toBe('0');
    expect(press(grid(5), 'End')).toBe('19');
    expect(press(grid(0), 'ArrowUp')).toBe('0');
    expect(press(grid(0), 'Enter')).toBeUndefined();
  });
});
