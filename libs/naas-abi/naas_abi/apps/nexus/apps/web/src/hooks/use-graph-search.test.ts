// @vitest-environment jsdom
/** The pickers' search reads the term index's endpoint (#1737), not the store's. */
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const calls = vi.hoisted(() => [] as string[]);

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'http://api.test' }));
vi.mock('@/stores/auth', () => ({
  hasSession: () => true,
  useAuthStore: (select: (state: unknown) => unknown) => select({ user: { id: 'u-1' } }),
  authFetch: async (url: string) => {
    calls.push(url);
    const hit = {
      uri: 'http://example.org/alice', label: 'Alice', kind: 'individual', class_uri: 'http://example.org/Person',
      class_label: 'Person', graph_uri: 'http://example.org/graph/sales', instance_count: 0,
    };
    return new Response(JSON.stringify({ query: 'ali', results: [hit], source: 'index' }), { status: 200 });
  },
}));

const { GRAPH_SEARCH_PATH, graphSearchQuery, useGraphSearch } = await import('./use-graph-search');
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
