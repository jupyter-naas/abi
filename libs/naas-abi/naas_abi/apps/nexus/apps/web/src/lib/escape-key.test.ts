// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { escapeIsFree } from './escape-key';

function escapeFrom(target: EventTarget): KeyboardEvent {
  const event = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
  target.dispatchEvent(event);
  return event;
}

afterEach(() => {
  document.body.innerHTML = '';
});

describe('escapeIsFree', () => {
  it('is free on a plain Esc', () => {
    const event = new KeyboardEvent('keydown', { key: 'Escape' });
    expect(escapeIsFree(event)).toBe(true);
  });

  it('is not on another key, or an Esc something already handled', () => {
    expect(escapeIsFree(new KeyboardEvent('keydown', { key: 'Enter' }))).toBe(false);
    const handled = new KeyboardEvent('keydown', { key: 'Escape', cancelable: true });
    handled.preventDefault();
    expect(escapeIsFree(handled)).toBe(false);
  });

  it('is not while the caller types in a field', () => {
    for (const tag of ['input', 'textarea', 'select']) {
      const field = document.createElement(tag);
      document.body.append(field);
      let leaves: boolean | null = null;
      field.addEventListener('keydown', (event) => {
        leaves = escapeIsFree(event as KeyboardEvent);
      });
      escapeFrom(field);
      expect(leaves, tag).toBe(false);
    }
  });

  it('is not while a menu, listbox or popover is open', () => {
    for (const html of [
      '<div role="menu"></div>',
      '<div role="listbox"></div>',
      '<div data-radix-popper-content-wrapper></div>',
      '<div role="dialog" data-state="open"></div>',
    ]) {
      document.body.innerHTML = html;
      expect(escapeIsFree(new KeyboardEvent('keydown', { key: 'Escape' })), html).toBe(false);
    }
  });
});
