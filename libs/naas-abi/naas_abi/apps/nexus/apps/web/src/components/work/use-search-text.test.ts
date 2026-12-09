// @vitest-environment jsdom
import { act, createElement, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { mount, type Mounted } from '@/lib/testing/mount';
import { SEARCH_WRITE_DELAY_MS, useSearchText } from './use-search-text';

/** A navigation that gives the URL back this long after a write, as a slow router does. */
const NAVIGATION_MS = 500;

const router = { writes: [] as string[], setUrl: (_: string) => undefined as void };

function Page() {
  const [url, setUrl] = useState('');
  router.setUrl = setUrl;
  const [text, change] = useSearchText(url, (q) => {
    router.writes.push(q);
    setTimeout(() => setUrl(q), NAVIGATION_MS);
  });
  return createElement(
    'div',
    null,
    createElement('input', { 'data-testid': 'search', value: text, onChange: (event: { target: { value: string } }) => change(event.target.value) }),
    createElement('output', { 'data-testid': 'url' }, url),
  );
}

let mounted: Mounted | null = null;
const field = () => mounted!.host.querySelector('[data-testid="search"]') as HTMLInputElement;
const url = () => mounted!.host.querySelector('[data-testid="url"]')?.textContent;
const wait = (ms: number) => act(async () => void vi.advanceTimersByTime(ms));

/** Type `word` one letter at a time, `gap` ms apart. */
async function typeOut(word: string, gap: number, from = '') {
  for (let at = from.length + 1; at <= word.length; at++) {
    await mounted!.type(field(), word.slice(0, at));
    await wait(gap);
  }
}

beforeEach(async () => {
  vi.useFakeTimers();
  router.writes = [];
  mounted = await mount(Page, {});
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.useRealTimers();
});

describe('useSearchText', () => {
  it('keeps every letter when keys come before the URL changes', async () => {
    await typeOut('cookie', 50);
    expect(field().value).toBe('cookie');
    expect(router.writes).toEqual([]);
    await wait(SEARCH_WRITE_DELAY_MS);
    expect(router.writes).toEqual(['cookie']);
    await wait(NAVIGATION_MS);
    expect(url()).toBe('cookie');
    expect(field().value).toBe('cookie');
  });

  it('keeps the text typed after a write when that write comes back from the URL', async () => {
    await typeOut('coo', 100);
    await wait(SEARCH_WRITE_DELAY_MS);
    expect(router.writes).toEqual(['coo']);
    // The person types on; the URL gives back `coo` in the middle of it.
    await typeOut('cookie', 150, 'coo');
    expect(url()).toBe('coo');
    expect(field().value).toBe('cookie');
    await wait(SEARCH_WRITE_DELAY_MS + NAVIGATION_MS);
    expect(router.writes).toEqual(['coo', 'cookie']);
    expect(url()).toBe('cookie');
    expect(field().value).toBe('cookie');
  });

  it('takes a change of the URL from somewhere else, and drops the write that waits', async () => {
    await typeOut('cook', 50);
    await act(async () => router.setUrl('bug'));
    expect(field().value).toBe('bug');
    await wait(SEARCH_WRITE_DELAY_MS + NAVIGATION_MS);
    expect(router.writes).toEqual([]);
    expect(url()).toBe('bug');
  });

  it('writes a clear at once', async () => {
    await typeOut('cookie', 50);
    await wait(SEARCH_WRITE_DELAY_MS + NAVIGATION_MS);
    await mounted!.type(field(), '');
    expect(router.writes).toEqual(['cookie', '']);
    await wait(NAVIGATION_MS);
    expect(url()).toBe('');
    expect(field().value).toBe('');
  });

  it('writes nothing when the text is the URL again', async () => {
    await typeOut('ab', 50);
    await wait(SEARCH_WRITE_DELAY_MS + NAVIGATION_MS);
    await mounted!.type(field(), 'abc');
    await mounted!.type(field(), 'ab');
    await wait(SEARCH_WRITE_DELAY_MS);
    expect(router.writes).toEqual(['ab']);
  });
});
