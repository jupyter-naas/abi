// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { act } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { isMobileViewport, useIsMobile } from './use-is-mobile';

type Screen = { width: number; height: number; coarse: boolean };

let screen: Screen;
const listeners = new Set<() => void>();

/** Enough of CSS media queries for ours: `,` alternatives of `and`-joined features. */
function evaluate(query: string): boolean {
  return query.split(',').some((alternative) =>
    alternative.split(' and ').every((part) => {
      const [, feature, value] = part.trim().match(/^\(([\w-]+):\s*([\w]+)\)$/) ?? [];
      if (feature === 'max-width') return screen.width <= parseInt(value, 10);
      if (feature === 'max-height') return screen.height <= parseInt(value, 10);
      if (feature === 'pointer') return (value === 'coarse') === screen.coarse;
      throw new Error(`unexpected media feature in ${query}`);
    }),
  );
}

function resize(next: Screen) {
  screen = next;
  for (const listener of listeners) listener();
}

const PHONE = { width: 390, height: 844, coarse: true };
const PHONE_LANDSCAPE = { width: 844, height: 390, coarse: true };
const TABLET = { width: 768, height: 1024, coarse: true };
const DESKTOP = { width: 1440, height: 900, coarse: false };
const SHORT_DESKTOP_WINDOW = { width: 1200, height: 480, coarse: false };

beforeEach(() => {
  screen = DESKTOP;
  window.matchMedia = ((query: string) => ({
    get matches() {
      return evaluate(query);
    },
    media: query,
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  })) as unknown as typeof window.matchMedia;
});

let mounted: Mounted | null = null;
const renders: boolean[] = [];

function Probe() {
  renders.push(useIsMobile());
  return null;
}

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  renders.length = 0;
  listeners.clear();
});

describe('the mobile viewport', () => {
  it.each([
    ['a phone', PHONE, true],
    ['a phone in landscape', PHONE_LANDSCAPE, true],
    ['a tablet', TABLET, false],
    ['a desktop', DESKTOP, false],
    ['a short desktop window (no touch)', SHORT_DESKTOP_WINDOW, false],
  ])('is mobile on %s: %s', (_, size, expected) => {
    screen = size;
    expect(isMobileViewport()).toBe(expected);
  });
});

describe('useIsMobile', () => {
  it('answers true in its first render on a phone: no desktop frame first', async () => {
    screen = PHONE;
    mounted = await mount(Probe, {});
    expect(renders[0]).toBe(true);
  });

  it('follows the viewport when it changes (rotation, resize)', async () => {
    screen = DESKTOP;
    mounted = await mount(Probe, {});
    expect(renders.at(-1)).toBe(false);
    await act(async () => resize(PHONE_LANDSCAPE));
    expect(renders.at(-1)).toBe(true);
    await act(async () => resize(TABLET));
    expect(renders.at(-1)).toBe(false);
  });

  it('stops listening once unmounted', async () => {
    mounted = await mount(Probe, {});
    expect(listeners.size).toBeGreaterThan(0);
    await mounted.unmount();
    mounted = null;
    expect(listeners.size).toBe(0);
  });

  it('is the desktop when matchMedia is missing', async () => {
    // @ts-expect-error jsdom starts without matchMedia
    delete window.matchMedia;
    mounted = await mount(Probe, {});
    expect(renders[0]).toBe(false);
    expect(isMobileViewport()).toBe(false);
  });
});
