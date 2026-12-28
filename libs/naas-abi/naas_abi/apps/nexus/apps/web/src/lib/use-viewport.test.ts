// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { act, createElement } from 'react';
import { renderToString } from 'react-dom/server';
import { mount, type Mounted } from '@/lib/testing/mount';
import { MEDIA } from './breakpoints';
import { readViewport, useViewport, type Viewport } from './use-viewport';

/** A fake screen: which media queries match, and their listeners. */
let width = 1440;
let touch = false;
const listeners = new Set<() => void>();

function matches(query: string): boolean {
  switch (query) {
    case MEDIA.phone:
      return width < 768;
    case MEDIA.tablet:
      return width >= 768 && width < 1024;
    case MEDIA.mobile:
      return width < 768 || (touch && width === 844);
    case MEDIA.coarse:
      return touch;
    case MEDIA.landscape:
      return width > 844;
    default:
      return false;
  }
}

async function resize(next: number, coarse = touch) {
  width = next;
  touch = coarse;
  await act(async () => listeners.forEach((listener) => listener()));
}

let seen: Viewport[] = [];
function Probe() {
  seen.push(useViewport());
  return null;
}

let mounted: Mounted | null = null;

beforeEach(() => {
  width = 1440;
  touch = false;
  seen = [];
  window.matchMedia = ((query: string) => ({
    get matches() {
      return matches(query);
    },
    media: query,
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  })) as unknown as typeof window.matchMedia;
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  listeners.clear();
});

describe('useViewport', () => {
  it('reads a phone, a tablet and a desktop, with touch and orientation', async () => {
    width = 390;
    touch = true;
    mounted = await mount(Probe, {});
    expect(seen.at(-1)).toEqual({ size: 'phone', mobile: true, coarse: true, landscape: false });

    // A phone held sideways: tablet-wide, but the mobile shell's.
    await resize(844);
    expect(seen.at(-1)).toEqual({ size: 'tablet', mobile: true, coarse: true, landscape: false });

    await resize(1024, true);
    expect(seen.at(-1)).toEqual({ size: 'desktop', mobile: false, coarse: true, landscape: true });

    await resize(1440, false);
    expect(seen.at(-1)).toEqual({ size: 'desktop', mobile: false, coarse: false, landscape: true });
  });

  it('renders again only when the viewport class changes', async () => {
    width = 1200;
    mounted = await mount(Probe, {});
    const renders = seen.length;
    await resize(1300);
    expect(seen.length).toBe(renders);
    await resize(700);
    expect(seen.length).toBe(renders + 1);
  });

  it('stops listening once unmounted', async () => {
    mounted = await mount(Probe, {});
    expect(listeners.size).toBeGreaterThan(0);
    await mounted.unmount();
    mounted = null;
    expect(listeners.size).toBe(0);
  });

  it('renders the desktop on the server', () => {
    renderToString(createElement(Probe));
    expect(seen.at(-1)).toEqual({ size: 'desktop', mobile: false, coarse: false, landscape: true });
  });

  it('reads the viewport now, without a render (a first load still renders the desktop)', () => {
    width = 900;
    expect(readViewport()).toEqual({ size: 'tablet', mobile: false, coarse: false, landscape: true });
    touch = true;
    width = 844;
    expect(readViewport()).toMatchObject({ size: 'tablet', mobile: true });
  });
});
