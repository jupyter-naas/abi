// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, createElement } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { foldItems, ToolbarItems, type ToolbarItem } from './toolbar';

describe('foldItems', () => {
  it('folds nothing when the row fits', () => {
    expect(foldItems([100, 100], [true, true], 210, 10, 32)).toEqual([false, false]);
  });

  it('folds from the last foldable item until the rest and the ⋯ fit', () => {
    // 3 × 100 + 2 gaps = 320 > 250. With the ⋯: fold the last (100 + 10), 252 > 250, then the second.
    expect(foldItems([100, 100, 100], [true, true, true], 250, 10, 32)).toEqual([false, true, true]);
    expect(foldItems([100, 100, 100], [true, true, true], 260, 10, 32)).toEqual([false, false, true]);
  });

  it('never folds an item without a menu row (the primary action)', () => {
    expect(foldItems([100, 100, 100], [true, true, false], 150, 10, 32)).toEqual([true, true, false]);
    expect(foldItems([100], [false], 50, 10, 32)).toEqual([false]);
  });
});

let mounted: Mounted | null = null;

beforeEach(() => {
  // jsdom lays nothing out: an element's width is its `data-w`, the row's room its `data-room`.
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    const width = Number(this.querySelector('[data-w]')?.getAttribute('data-w') ?? 0);
    return { width } as DOMRect;
  });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(function (this: HTMLElement) {
    return Number(this.closest('[data-room]')?.getAttribute('data-room') ?? 0);
  });
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

const ITEMS: ToolbarItem[] = [
  { id: 'refresh', node: createElement('button', { 'data-w': 80 }, 'Refresh'), menu: [{ id: 'refresh', label: 'Refresh' }] },
  { id: 'export', node: createElement('button', { 'data-w': 80 }, 'Export'), menu: [{ id: 'export', label: 'Export' }] },
  { id: 'new', node: createElement('button', { 'data-w': 120 }, 'New') },
];

function Row({ room, collapseOnPhone }: { room: number; collapseOnPhone?: boolean }) {
  return createElement('div', { 'data-room': room }, createElement(ToolbarItems, { items: ITEMS, collapseOnPhone, testId: 'row' }));
}

const shown = () =>
  [...document.querySelectorAll<HTMLElement>('[data-toolbar-item]')]
    .filter((element) => element.dataset.folded === undefined)
    .map((element) => element.dataset.toolbarItem);

async function openMore() {
  await act(async () => {
    document
      .querySelector('[data-testid="row-more"]')
      ?.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, cancelable: true, button: 0 }));
  });
}

describe('ToolbarItems', () => {
  it('shows every item, and no ⋯, when the row has room', async () => {
    mounted = await mount(Row, { room: 1000 });
    expect(shown()).toEqual(['refresh', 'export', 'new']);
    expect(document.querySelector('[data-testid="row-more"]')).toBeNull();
  });

  it('folds what does not fit into the ⋯ menu, keeping the primary action', async () => {
    // No CSS in jsdom, so no gap: 80 + 80 + 120 = 280 > 250; Export folds (80 + 120 + ⋯ 32 = 232).
    mounted = await mount(Row, { room: 250 });
    expect(shown()).toEqual(['refresh', 'new']);
    // The menu's rows are read in the next test.
    expect(document.querySelector('[data-testid="row-more"]')).not.toBeNull();
  });

  it('folds every foldable item on a phone, by CSS: the ⋯ shows only there', async () => {
    mounted = await mount(Row, { room: 1000, collapseOnPhone: true });
    expect(shown()).toEqual(['refresh', 'export', 'new']);
    const item = (id: string) => document.querySelector(`[data-toolbar-item="${id}"]`)?.className.split(' ') ?? [];
    expect(item('refresh')).toContain('phone:hidden');
    expect(item('new')).not.toContain('phone:hidden');
    const more = document.querySelector('[data-toolbar-more]')?.className.split(' ') ?? [];
    expect(more).toEqual(expect.arrayContaining(['hidden', 'phone:flex']));
    await openMore();
    expect(document.querySelector('[data-testid="row-more-dropdown"]')?.textContent).toBe('RefreshExport');
  });
});
