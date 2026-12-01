// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { act, createElement } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { Popover } from './primitives';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;

/** A popover in a scrolling strip, like the view tabs' "+" (#1661). */
function render(portal: boolean) {
  act(() => {
    root.render(
      createElement(
        'div',
        { className: 'strip', style: { overflowX: 'auto' } },
        createElement(
          Popover,
          {
            portal,
            trigger: ({ toggle }: { toggle: () => void }) =>
              createElement('button', { className: 'trigger', onClick: toggle }, '+'),
          },
          createElement('p', { className: 'panel' }, 'New view'),
        ),
      ),
    );
  });
  act(() => (host.querySelector('.trigger') as HTMLButtonElement).click());
}

beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  document.body.innerHTML = '';
});

describe('Popover', () => {
  it('renders under its trigger by default', () => {
    render(false);
    expect(host.querySelector('.strip .panel')).not.toBeNull();
  });

  it('with portal, renders over the page, out of the scrolling strip, fixed', () => {
    render(true);
    const panel = document.body.querySelector('.panel') as HTMLElement;
    expect(panel).not.toBeNull();
    expect(host.querySelector('.strip .panel')).toBeNull();
    expect((panel.parentElement as HTMLElement).style.position).toBe('fixed');
    expect((panel.parentElement as HTMLElement).style.visibility).not.toBe('hidden');
  });

  it('with portal, stays open on a click inside the panel and closes outside', () => {
    render(true);
    const panel = document.body.querySelector('.panel') as HTMLElement;
    act(() => panel.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })));
    expect(document.body.querySelector('.panel')).not.toBeNull();
    act(() => document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })));
    expect(document.body.querySelector('.panel')).toBeNull();
  });
});
