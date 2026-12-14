// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FEATURE_LIST_TTL_MS } from '@/lib/feature-list-cache';
import { fakeApi, freshFeatureCache, settle, signIn } from '@/lib/feature-list-cache.testkit';
import { prefetchVectorCollections, useVectorsStore, vectorsApiFor } from './vectors';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

const collection = (name: string, count = 1) => ({ name, dimension: 3, distance: 'cosine', count });
let collections: Record<string, ReturnType<typeof collection>[]>;
let api: { calls: string[] };
let clock: { advance: (ms: number) => void };

const lists = () => api.calls.filter((call) => call.startsWith('GET /api/vectors/?'));
const shown = () => useVectorsStore.getState().collections.map((c) => `${c.name}:${c.count}`);

beforeEach(() => {
  collections = { 'ws-1': [collection('people')], 'ws-2': [collection('tickets')] };
  api = fakeApi(({ method, path, url, body }) => {
    const ws = url.searchParams.get('workspace_id') ?? '';
    if (method === 'GET' && path === '/api/vectors/') return Response.json({ collections: collections[ws] ?? [] });
    if (path.endsWith('/search')) return Response.json({ hits: [] });
    if (method === 'POST' && path === '/api/vectors/') return Response.json(collection((body as { name: string }).name));
    if (method === 'PUT' || method === 'DELETE') return Response.json(collection('people'));
    return undefined;
  });
  clock = freshFeatureCache();
  useVectorsStore.setState({ collections: [], workspaceId: null, loading: false, loaded: false, error: null });
});

describe('the vector collections on the resource cache', () => {
  it('reads once for the page and the sidebar together, then serves a return from memory', async () => {
    const { fetchCollections } = useVectorsStore.getState();
    await Promise.all([fetchCollections('ws-1'), fetchCollections('ws-1')]);
    await fetchCollections('ws-2');
    const back = fetchCollections('ws-1');
    expect(useVectorsStore.getState()).toMatchObject({ workspaceId: 'ws-1', loading: false });
    expect(shown()).toEqual(['people:1']);
    await back;
    expect(lists()).toHaveLength(2);
  });

  it('never shows the collections of another workspace', async () => {
    await useVectorsStore.getState().fetchCollections('ws-1');
    const other = useVectorsStore.getState().fetchCollections('ws-2');
    expect(useVectorsStore.getState()).toMatchObject({ collections: [], loading: true });
    await other;
    expect(shown()).toEqual(['tickets:1']);
  });

  it('refreshes an old list in the background, the held one shown meanwhile', async () => {
    await useVectorsStore.getState().fetchCollections('ws-1');
    clock.advance(FEATURE_LIST_TTL_MS.vectors);
    collections['ws-1'] = [collection('people', 9)];
    const refresh = useVectorsStore.getState().fetchCollections('ws-1');
    expect(useVectorsStore.getState().loading).toBe(false);
    expect(shown()).toEqual(['people:1']);
    await refresh;
    expect(shown()).toEqual(['people:9']);
  });

  it('reads again after a create, a model change, deleted vectors and a drop, never after a search', async () => {
    const write = vectorsApiFor('ws-1');
    const { fetchCollections } = useVectorsStore.getState();
    await fetchCollections('ws-1');
    await write.search('people', { text: 'acme', k: 5 });
    await fetchCollections('ws-1');
    expect(lists()).toHaveLength(1);

    await write.create({ name: 'docs', embedding_model: 'demo' } as never);
    await fetchCollections('ws-1');
    await write.setModel('people', 'demo-2');
    await fetchCollections('ws-1');
    await write.deleteVectors('people', ['1']);
    await fetchCollections('ws-1');
    await write.drop('people');
    await fetchCollections('ws-1');
    expect(lists()).toHaveLength(5);
  });

  it('forgets everything on a session change', async () => {
    await useVectorsStore.getState().fetchCollections('ws-1');
    signIn('two');
    await settle();
    expect(useVectorsStore.getState()).toMatchObject({ collections: [], workspaceId: null });
    await useVectorsStore.getState().fetchCollections('ws-1');
    expect(lists()).toHaveLength(2);
  });

  it('is warmed by a rail prefetch', async () => {
    prefetchVectorCollections('ws-1');
    await settle();
    await useVectorsStore.getState().fetchCollections('ws-1');
    expect(lists()).toHaveLength(1);
  });
});
