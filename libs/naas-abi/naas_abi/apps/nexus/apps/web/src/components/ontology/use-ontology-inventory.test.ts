// @vitest-environment jsdom
/**
 * The Ontology page during an outage (#2065): the list read nobody answers ends, after
 * READ_TIMEOUT_MS, in the page's error state; once the API is back, Try again shows the ontologies,
 * without a reload. Real authFetch, over a fetch that does not answer at first.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, createElement } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { READ_TIMEOUT_MS, useAuthStore } from '@/stores/auth';
import { useOntologyInventory } from './use-ontology-inventory';

/** What the page shows of the inventory, and its Try again. */
function Probe() {
  const { inventory, reload } = useOntologyInventory('ws-1', 0);
  if (!inventory || inventory.loading) return createElement('p', null, 'Loading ontologies…');
  if (inventory.error) {
    return createElement('div', { role: 'alert' }, inventory.error, createElement('button', { onClick: reload }, 'Try again'));
  }
  return createElement('p', null, `${inventory.files.length} ontologies`);
}

/** The API is down (nobody answers) until `back`. */
const API = { back: false };
const answer = () =>
  Response.json({ items: [{ path: 'people.ttl', name: 'People', module_name: 'acme' }] });

let mounted: Mounted | null = null;
beforeAll(async () => {
  await import('@/stores/network-activity');
});
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
  API.back = false;
  useAuthStore.setState({
    csrfToken: 'csrf-1',
    isAuthenticated: true,
    user: { id: '1', email: 'test@example.test', name: 'Test', createdAt: new Date() },
  });
  vi.stubGlobal('fetch', vi.fn((_input: string, init?: RequestInit) => {
    if (API.back) return Promise.resolve(answer());
    return new Promise<Response>((_resolve, reject) => {
      const abort = () => reject(init?.signal?.reason ?? new DOMException('Aborted', 'AbortError'));
      if (init?.signal?.aborted) abort();
      else init?.signal?.addEventListener('abort', abort);
    });
  }));
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('the Ontology list during an outage (#2065)', () => {
  it('ends in the error state after the bound, then Try again shows the ontologies once the API is back', async () => {
    mounted = await mount(Probe, {});
    await mounted.flush();
    expect(mounted.host.textContent).toBe('Loading ontologies…');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS);
    });
    await mounted.flush();
    expect(mounted.host.querySelector('[role="alert"]')?.textContent).toContain('Could not load the workspace ontologies.');

    API.back = true;
    await mounted.click(mounted.host.querySelector('button'));
    await mounted.flush();
    await mounted.flush();
    expect(mounted.host.textContent).toBe('1 ontologies');
  });
});
