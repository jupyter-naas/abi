// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Result } from '../data/data-api';
import { mount, type Mounted } from '../system-render';
import type { TracesApi } from './traces-api';
import { summary } from './traces-fixtures';
import { TracesPage, tracesModeQuery } from './traces-page';

let search = '';
const replace = vi.fn();
const push = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace, push }),
  usePathname: () => '/settings/system/traces',
  useSearchParams: () => new URLSearchParams(search),
}));

// Live streams from the API: a stand-in that opens one call's trace.
vi.mock('../system-traffic', () => ({
  SystemTraffic: ({ onOpenTrace }: { onOpenTrace: (traceId: string) => void }) =>
    createElement('button', { type: 'button', 'data-live': '', onClick: () => onOpenTrace('abc') }, 'Open a live call'),
}));

const ok = <T,>(data: T): Promise<Result<T>> => Promise.resolve({ ok: true, data });

function fakeApi(): TracesApi {
  return {
    services: vi.fn(() => ok({ services: ['document'], ui_url: null })),
    operations: vi.fn(() => ok({ operations: [] })),
    search: vi.fn(() => ok({ traces: [summary()] })),
    trace: vi.fn(() => Promise.resolve({ ok: false as const, status: 404, reason: 'not found' })),
  };
}

let mounted: Mounted | null = null;
beforeEach(() => {
  search = '';
  replace.mockClear();
  push.mockClear();
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

const tab = (label: string) =>
  [...document.querySelectorAll('[role="tab"]')].find((t) => t.textContent?.trim() === label) as HTMLButtonElement;

describe('Traces page', () => {
  it('opens on Search, under a header with the page title', async () => {
    const api = fakeApi();
    mounted = await mount(TracesPage, { api });

    expect(document.querySelector('h2')?.textContent).toBe('Traces');
    expect([...document.querySelectorAll('[role="tab"]')].map((t) => t.textContent?.trim())).toEqual(['Search', 'Live']);
    expect(tab('Search').getAttribute('aria-selected')).toBe('true');
    expect(document.querySelector('[data-traces-mode]')?.getAttribute('data-traces-mode')).toBe('search');
    expect(api.search).toHaveBeenCalled();
    expect(document.querySelector('[data-live]')).toBeNull();
  });

  it('opens Live from ?view=live, without searching', async () => {
    search = 'view=live';
    const api = fakeApi();
    mounted = await mount(TracesPage, { api });

    expect(tab('Live').getAttribute('aria-selected')).toBe('true');
    expect(document.querySelector('[data-live]')).not.toBeNull();
    expect(api.search).not.toHaveBeenCalled();
  });

  it('puts the mode in the URL: Live drops the open trace, Search drops ?view', async () => {
    search = 'service=ops&trace=t1&span=s1';
    mounted = await mount(TracesPage, { api: fakeApi() });
    await mounted.click(tab('Live'));
    expect(replace).toHaveBeenLastCalledWith('/settings/system/traces?service=ops&view=live', { scroll: false });

    await mounted.unmount();
    replace.mockClear();
    search = 'view=live';
    mounted = await mount(TracesPage, { api: fakeApi() });
    await mounted.click(tab('Search'));
    expect(replace).toHaveBeenLastCalledWith('/settings/system/traces', { scroll: false });
  });

  it("opens a live call's trace in Search", async () => {
    search = 'view=live';
    mounted = await mount(TracesPage, { api: fakeApi() });
    await mounted.click(document.querySelector('[data-live]'));

    expect(push).toHaveBeenCalledWith('/settings/system/traces?trace=abc');
  });
});

describe('tracesModeQuery', () => {
  it('sets or clears ?view and keeps the rest', () => {
    const q = (query: string, mode: 'search' | 'live') => tracesModeQuery(new URLSearchParams(query), mode);
    expect(q('', 'live')).toBe('view=live');
    expect(q('view=live&service=a', 'search')).toBe('service=a');
    expect(q('trace=t&span=s&lookback=24h', 'live')).toBe('lookback=24h&view=live');
    expect(q('', 'search')).toBe('');
  });
});
