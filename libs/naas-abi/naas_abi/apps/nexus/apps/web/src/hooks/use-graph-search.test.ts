// @vitest-environment jsdom
/** The pickers' search reads the term index's endpoint (#1737), not the store's. */
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { KnowledgeGraphTarget } from '@/lib/graph-explorer';

const calls = vi.hoisted(() => [] as string[]);

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'http://api.test' }));
vi.mock('@/stores/auth', () => ({
  hasSession: () => true,
  useAuthStore: Object.assign((select: (state: unknown) => unknown) => select({ user: { id: 'u-1' } }), {
    getState: () => ({ user: { id: 'u-1' } }),
    subscribe: () => () => undefined,
  }),
  authFetch: async (url: string, init?: RequestInit) => {
    calls.push(url);
    if (url.includes('/explorer/instances')) {
      const { offset } = JSON.parse(String(init?.body)) as { offset: number };
      const item = { uri: `http://example.org/i${offset}`, label: `Instance ${offset}`, class_uri: '', class_label: '', graph_uri: 'g1' };
      return new Response(JSON.stringify({ items: [item], has_more: offset === 0 }), { status: 200 });
    }
    const hit = {
      uri: 'http://example.org/alice', label: 'Alice', kind: 'individual', class_uri: 'http://example.org/Person',
      class_label: 'Person', graph_uri: 'http://example.org/graph/sales', instance_count: 0,
    };
    return new Response(JSON.stringify({ query: 'ali', results: [hit], source: 'index' }), { status: 200 });
  },
}));

const { GRAPH_SEARCH_PATH, graphSearchQuery, useGraphSearch, useIndividualsListing } = await import('./use-graph-search');
const { searchEntities } = await import('@/lib/graph-query/client');

let mounted: Mounted | null = null;
beforeEach(() => {
  calls.length = 0;
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.useRealTimers();
});

function Probe({ query }: { query: string }) {
  const hits = useGraphSearch('ws-1', ['http://example.org/graph/sales'], [], query);
  return createElement('ul', null, hits.results.map((hit) => createElement('li', { key: hit.uri }, hit.label)));
}

describe('graph search', () => {
  it('asks the term index, scoped to the workspace, graphs and classes', () => {
    expect(GRAPH_SEARCH_PATH).toBe('/api/graph/terms/search');
    const query = new URLSearchParams(graphSearchQuery('ws-1', ['g1', 'g2'], ['c1'], '  alice '));
    expect(query.get('workspace_id')).toBe('ws-1');
    expect(query.get('q')).toBe('alice');
    expect(query.getAll('graph_uri')).toEqual(['g1', 'g2']);
    expect(query.getAll('class_uri')).toEqual(['c1']);
    expect(query.get('limit')).toBe('30');
  });

  it('the sidebar picker loads its hits from the term index endpoint', async () => {
    vi.useFakeTimers();
    mounted = await mount(Probe, { query: 'ali' });
    await vi.advanceTimersByTimeAsync(300);
    vi.useRealTimers();
    await mounted.flush();
    expect(calls).toHaveLength(1);
    expect(calls[0].startsWith('http://api.test/api/graph/terms/search?')).toBe(true);
    expect(mounted.host.textContent).toBe('Alice');
  });

  it('the Explore search bar reads the term index endpoint too', async () => {
    const found = await searchEntities({ workspaceId: 'ws-1', query: 'ali', graphUris: ['g1'], limit: 20 });
    expect(calls[0].startsWith('/api/graph/terms/search?')).toBe(true);
    expect(found.results.map((hit) => hit.label)).toEqual(['Alice']);
  });
});

function Listing({ target, classes = [] }: { target: KnowledgeGraphTarget; classes?: string[] }) {
  const listing = useIndividualsListing(target, ['g1'], classes, true);
  return createElement('div', null, listing.items.map((item) => item.label).join(', '), listing.more ? createElement('button', { onClick: listing.loadMore }) : null);
}

describe('the A-Z listing', () => {
  it("reads an organization's instances through its own routes, a page at a time, and again on Refresh", async () => {
    mounted = await mount(Listing, { target: { scope: 'organization', orgId: 'org-1' } });
    await mounted.flush();
    expect(calls).toEqual(['http://api.test/api/graph/organizations/org-1/explorer/instances']);
    await mounted.click(mounted.host.querySelector('button'));
    await mounted.flush();
    expect(mounted.host.textContent).toBe('Instance 0, Instance 50');
    window.dispatchEvent(new Event('graph-cache-refresh'));
    await mounted.flush();
    await mounted.flush();
    expect(calls).toHaveLength(3);
    expect(mounted.host.textContent).toBe('Instance 0');
  });

  it('starts again from the first page when the pages before were forgotten by a save', async () => {
    mounted = await mount(Listing, { target: { scope: 'organization', orgId: 'org-2' } });
    await mounted.flush();
    window.dispatchEvent(new Event('graph-cache-revalidate'));
    await mounted.flush();
    expect(mounted.host.textContent).toBe('Instance 0');
    await mounted.click(mounted.host.querySelector('button'));
    await mounted.flush();
    await mounted.flush();
    expect(mounted.host.textContent).toBe('Instance 0');
    // A graph made or deleted reads the one on screen again.
    const before = calls.length;
    window.dispatchEvent(new Event('graph-list-update'));
    await mounted.flush();
    await mounted.flush();
    expect(calls).toHaveLength(before + 1);
  });

  it("a workspace's come from the term index, those of a class from the store", async () => {
    mounted = await mount(Listing, { target: { scope: 'workspace', workspaceId: 'ws-1' } });
    await mounted.flush();
    expect(calls[0]).toContain('/api/graph/terms/search?');
    await mounted.unmount();
    mounted = await mount(Listing, { target: { scope: 'workspace', workspaceId: 'ws-1' }, classes: ['c1'] });
    await mounted.flush();
    expect(calls[1]).toBe('http://api.test/api/graph/explorer/instances');
  });
});
