// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { sanitizeViews } from '@/components/database-view/use-database-views';
import { VectorsApiError, createPlatformVectorsApi, createWorkspaceVectorsApi, type VectorsApi } from './vectors-api';
import { COLLECTION_VIEWS, collectionGroups, collectionRecords, workspacePlacement } from './collections-database';
import { VectorsDashboard, type VectorsDashboardProps } from './vectors-dashboard';
import { NewCollectionDialog } from './new-collection-dialog';
import {
  createErrorField,
  documentFields,
  fieldCount,
  filterCollections,
  newCollectionProblems,
  parseVector,
  placementLabel,
  platformPlacementLabel,
  searchQuery,
  type SearchDraft,
} from './vectors-model';
import type { VectorCollection } from './vectors-types';

const collection = (name: string, extra: Partial<VectorCollection> = {}): VectorCollection => ({
  name,
  dimension: 384,
  distance: 'cosine',
  vectors: 0,
  workspace_id: null,
  ...extra,
});

const COLLECTIONS = [
  collection('chat_c1', { vectors: 120, workspace_id: 'ws-1' }),
  collection('docs', { vectors: 9, dimension: 1536, distance: 'dot' }),
  collection('notes', { vectors: 1500, workspace_id: 'ws-1' }),
];

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

describe('the workspace vectors API', () => {
  it('names the workspace on every call, and pages with the cursor', async () => {
    const fetcher = vi.fn(async (_url: string, _init?: RequestInit) => json({ collections: COLLECTIONS, total: 3 }));
    const api = createWorkspaceVectorsApi('ws 1', fetcher);
    expect(api.scope).toBe('workspace');
    expect(await api.list()).toHaveLength(3);
    expect(fetcher.mock.calls[0][0]).toBe('/api/vectors/?workspace_id=ws+1');

    fetcher.mockResolvedValueOnce(json({ vectors: [], next_cursor: null, limit: 50 }));
    await api.vectors('notes', { limit: 50, cursor: 'abc' });
    expect(fetcher.mock.calls[1][0]).toBe('/api/vectors/notes/vectors?workspace_id=ws+1&limit=50&cursor=abc');
  });

  it('sends one search field and k, a create body, and the ids to delete', async () => {
    const fetcher = vi.fn(async (_url: string, _init?: RequestInit) => json({ mode: 'id', hits: [] }));
    const api = createWorkspaceVectorsApi('ws-1', fetcher);
    await api.search('notes', { mode: 'id', id: 'v1', k: 5 });
    expect(fetcher.mock.calls[0][0]).toBe('/api/vectors/notes/search?workspace_id=ws-1');
    expect(fetcher.mock.calls[0][1]).toMatchObject({ method: 'POST', body: JSON.stringify({ id: 'v1', k: 5 }) });

    fetcher.mockResolvedValueOnce(json(collection('fresh'), 201));
    await api.create({ name: 'fresh', dimension: 3, distance: 'dot' });
    expect(fetcher.mock.calls[1][1]).toMatchObject({ method: 'POST', body: JSON.stringify({ name: 'fresh', dimension: 3, distance: 'dot' }) });

    fetcher.mockResolvedValueOnce(json(collection('notes')));
    await api.deleteVectors('notes', ['a', 'b']);
    expect(fetcher.mock.calls[2][0]).toBe('/api/vectors/notes/vectors?workspace_id=ws-1');
    expect(fetcher.mock.calls[2][1]).toMatchObject({ method: 'DELETE', body: JSON.stringify({ ids: ['a', 'b'] }) });
  });

  it('turns a refusal into an error with its reason and status', async () => {
    const fetcher = vi.fn(async () => json({ detail: 'This collection is not offered in this workspace' }, 403));
    await expect(createWorkspaceVectorsApi('ws-1', fetcher).describe('docs')).rejects.toMatchObject({
      message: 'This collection is not offered in this workspace',
      status: 403,
    });
  });
});

describe('the platform vectors API', () => {
  it('calls the platform admin\'s routes, naming no workspace', async () => {
    const fetcher = vi.fn(async (_url: string, _init?: RequestInit) => json({ collections: COLLECTIONS, total: 3 }));
    const api = createPlatformVectorsApi(fetcher);
    expect(api.scope).toBe('platform');
    expect(await api.list()).toHaveLength(3);

    fetcher.mockResolvedValueOnce(json(collection('notes', { text_search: true })));
    await api.describe('notes');
    fetcher.mockResolvedValueOnce(json({ vectors: [], next_cursor: null, limit: 50 }));
    await api.vectors('notes', { limit: 50, cursor: 'abc', includeVectors: true });
    for (const query of [
      { mode: 'vector' as const, vector: [1, 0], k: 3 },
      { mode: 'id' as const, id: 'v1', k: 3 },
      { mode: 'text' as const, text: 'hello', k: 3 },
    ]) {
      fetcher.mockResolvedValueOnce(json({ mode: query.mode, hits: [] }));
      await api.search('notes', query);
    }
    fetcher.mockResolvedValueOnce(json(collection('fresh'), 201));
    await api.create({ name: 'fresh', dimension: 3, distance: 'dot' });
    fetcher.mockResolvedValueOnce(json(collection('notes')));
    await api.deleteVectors('notes', ['a']);
    fetcher.mockResolvedValueOnce(new Response(null, { status: 204 }));
    await api.drop('my notes');

    const calls = fetcher.mock.calls.map(([url, init]) => [init?.method ?? 'GET', url]);
    expect(calls).toEqual([
      ['GET', '/api/vectors/admin/collections'],
      ['GET', '/api/vectors/admin/collections/notes'],
      ['GET', '/api/vectors/admin/collections/notes/vectors?limit=50&cursor=abc&include_vectors=true'],
      ['POST', '/api/vectors/admin/collections/notes/search'],
      ['POST', '/api/vectors/admin/collections/notes/search'],
      ['POST', '/api/vectors/admin/collections/notes/search'],
      ['POST', '/api/vectors/admin/collections'],
      ['DELETE', '/api/vectors/admin/collections/notes/vectors'],
      ['DELETE', '/api/vectors/admin/collections/my%20notes'],
    ]);
    expect(calls.every(([, url]) => !url.includes('workspace_id'))).toBe(true);
    expect(fetcher.mock.calls.slice(3, 6).map(([, init]) => init?.body)).toEqual([
      JSON.stringify({ vector: [1, 0], k: 3 }),
      JSON.stringify({ id: 'v1', k: 3 }),
      JSON.stringify({ text: 'hello', k: 3 }),
    ]);
    expect(fetcher.mock.calls[6][1]?.body).toBe(JSON.stringify({ name: 'fresh', dimension: 3, distance: 'dot' }));
  });

  it('turns a refusal into an error with its reason and status', async () => {
    const fetcher = vi.fn(async () => json({ detail: 'Platform admin role required' }, 403));
    await expect(createPlatformVectorsApi(fetcher).list()).rejects.toMatchObject({
      message: 'Platform admin role required',
      status: 403,
    });
  });
});

describe('the vectors model', () => {
  it('says where a collection is placed, as the workspace sees it', () => {
    expect(placementLabel(collection('a', { workspace_id: 'ws-1' }), 'ws-1')).toBe('This workspace');
    expect(placementLabel(collection('a'), 'ws-1')).toBe('Platform');
    expect(placementLabel(collection('a', { workspace_id: 'ws-2' }), null)).toBe('Workspace ws-2');
  });

  it('names the workspace a collection is placed in, as Platform Settings says it', () => {
    expect(platformPlacementLabel(collection('a', { workspace_id: 'ws-1', workspace_name: 'Acme' }))).toBe('Acme');
    expect(platformPlacementLabel(collection('a', { workspace_id: 'ws-2', workspace_name: null }))).toBe('Workspace ws-2');
    expect(platformPlacementLabel(collection('a', { workspace_id: 'ws-2', workspace_name: '  ' }))).toBe('Workspace ws-2');
    expect(platformPlacementLabel(collection('a'))).toBe('Platform');
  });

  it('unions the payload and metadata keys of the vectors', () => {
    const fields = documentFields([
      { payload: { title: 'a', page: 1 }, metadata: { embedding_model: 'm' } },
      { payload: null, metadata: { source: 'x', embedding_model: 'm' } },
      { payload: { title: 'b', source: 'y' }, metadata: {} },
    ]);
    expect(fields).toEqual({ payload: ['page', 'source', 'title'], metadata: ['embedding_model', 'source'] });
    expect(fieldCount(fields)).toBe(4);
  });

  it('searches collections by name or distance', () => {
    expect(filterCollections(COLLECTIONS, 'dot').map((c) => c.name)).toEqual(['docs']);
    expect(filterCollections(COLLECTIONS, '').length).toBe(3);
  });

  it('checks a pasted vector against the collection\'s dimension', () => {
    expect(parseVector('[1, 2, 3]', 3)).toEqual({ vector: [1, 2, 3] });
    expect(parseVector('[1, 2]', 3)).toEqual({ error: 'The vector has 2 numbers; this collection takes 3.' });
    expect(parseVector('nope', null)).toMatchObject({ error: expect.stringContaining('Not JSON') });
    expect(parseVector('["a"]', null)).toMatchObject({ error: expect.stringContaining('numbers') });
  });

  it('builds the query of each mode, and refuses a text without a model', () => {
    const draft = (patch: Partial<SearchDraft>): SearchDraft => ({ mode: 'vector', vector: '', id: '', text: '', k: '10', ...patch });
    const options = { dimension: 2, textSearch: false };
    expect(searchQuery(draft({ vector: '[0.5, 1]' }), options)).toEqual({ query: { mode: 'vector', vector: [0.5, 1], k: 10 } });
    expect(searchQuery(draft({ mode: 'id', id: ' v7 ', k: '3' }), options)).toEqual({ query: { mode: 'id', id: 'v7', k: 3 } });
    expect(searchQuery(draft({ mode: 'text', text: 'hello' }), options)).toMatchObject({ error: expect.stringContaining('no embedding model') });
    expect(searchQuery(draft({ mode: 'text', text: 'hello' }), { ...options, textSearch: true })).toEqual({
      query: { mode: 'text', text: 'hello', k: 10 },
    });
    expect(searchQuery(draft({ mode: 'id', id: 'v', k: '101' }), options)).toMatchObject({ error: expect.stringContaining('Top k') });
  });

  it('checks a new collection by field, and puts the API\'s refusals under theirs', () => {
    expect(newCollectionProblems({ name: '', dimension: '' })).toEqual({
      name: 'Give the collection a name.',
      dimension: 'Give the dimension of its vectors.',
    });
    expect(newCollectionProblems({ name: '-bad', dimension: '0' })).toMatchObject({ name: expect.any(String), dimension: expect.any(String) });
    expect(newCollectionProblems({ name: 'notes', dimension: '384' }, ['notes']).name).toBe('A collection named notes already exists.');
    expect(newCollectionProblems({ name: 'acme.v2~demo', dimension: '1536' })).toEqual({});
    expect(createErrorField(409, 'taken')).toBe('name');
    expect(createErrorField(400, 'Invalid collection name')).toBe('name');
    expect(createErrorField(503, 'No vector store')).toBeNull();
  });
});

const view = (patch: Partial<ReturnType<typeof COLLECTION_VIEWS.createView>> = {}) => ({
  id: 'v',
  ...COLLECTION_VIEWS.createView('table', 'Table'),
  ...patch,
});

describe('the collections database', () => {
  const records = collectionRecords(COLLECTIONS, workspacePlacement('ws-1'));
  const names = (patch: Parameters<typeof view>[0] = {}, search = '') =>
    collectionGroups(records, view(patch), search).flatMap((g) => g.records.map((r) => r.name));

  it('reads a record per collection, with its placement', () => {
    expect(records.map((r) => [r.name, r.placement])).toEqual([
      ['chat_c1', 'This workspace'],
      ['docs', 'Platform'],
      ['notes', 'This workspace'],
    ]);
  });

  it('offers Gallery, Table and List, and has no Updated property', () => {
    expect(COLLECTION_VIEWS.defaultViews().map((v) => v.type)).toEqual(['gallery', 'table', 'list']);
    expect(COLLECTION_VIEWS.propertyKeys).toEqual(['name', 'placement', 'distance', 'dimension', 'vectors']);
  });

  it('sorts vectors as numbers, filters on the placement, and searches', () => {
    expect(names({ sort: { property: 'vectors', direction: 'desc' } })).toEqual(['notes', 'chat_c1', 'docs']);
    const filters = [{ id: 'f', property: 'placement' as const, operator: 'is' as const, value: 'Platform' }];
    expect(names({ filters })).toEqual(['docs']);
    expect(names({}, 'chat')).toEqual(['chat_c1']);
  });

  it('keeps a saved view\'s properties it knows', () => {
    const [saved] = sanitizeViews(
      [{ id: '1', name: 'Mine', type: 'list', visible: ['vectors', 'updated'], filters: [], sort: null, groupBy: 'placement' }],
      COLLECTION_VIEWS,
    )!;
    expect(saved.visible).toEqual(['vectors']);
    expect(saved.groupBy).toBe('placement');
  });
});

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

function props(overrides: Partial<VectorsDashboardProps> = {}): VectorsDashboardProps {
  return {
    scope: 'workspace',
    collections: COLLECTIONS,
    placementOf: workspacePlacement('ws-1'),
    onOpen: vi.fn(),
    ...overrides,
  };
}

/** The count badge next to the page's title. */
const titleBadge = (host: HTMLElement) => host.querySelector('h2')?.nextElementSibling?.textContent ?? null;

describe('VectorsDashboard', () => {
  it('titles the page Vectors with its collection count, a card per collection, and no KPI', async () => {
    const onOpen = vi.fn();
    mounted = await mount(VectorsDashboard, props({ onOpen }));
    expect(mounted.host.querySelector('h2')?.textContent).toBe('Vectors');
    expect(titleBadge(mounted.host)).toBe('3 collections');
    expect(mounted.host.textContent).toContain('Vector collections: embeddings to inspect and search');
    expect(mounted.host.querySelector('.vector-collection-stats')).toBeNull();
    const cards = [...mounted.host.querySelectorAll('[data-collection]')];
    expect(cards.map((c) => c.getAttribute('data-collection'))).toEqual(['chat_c1', 'docs', 'notes']);
    expect(cards[1].textContent).toContain('Platform');
    expect(cards[2].textContent).toContain('1,500');
    await mounted.click(cards[1]);
    expect(onOpen).toHaveBeenCalledWith(COLLECTIONS[1]);
  });

  it('shows the page\'s actions top right, and none when it gives none', async () => {
    const { createElement } = await import('react');
    mounted = await mount(VectorsDashboard, props({ actions: createElement('button', { 'data-action': 'new-collection' }, 'New collection') }));
    expect(mounted.host.querySelector('[data-action="new-collection"]')?.textContent).toBe('New collection');
    await mounted.unmount();
    mounted = await mount(VectorsDashboard, props());
    expect(mounted.host.querySelector('[data-action="new-collection"]')).toBeNull();
  });

  it('says when it loads, or when there is no collection', async () => {
    mounted = await mount(VectorsDashboard, props({ collections: [], loading: true }));
    expect(mounted.host.textContent).toContain('Loading collections…');
    expect(titleBadge(mounted.host)).toBeNull();
    await mounted.unmount();
    mounted = await mount(VectorsDashboard, props({ collections: [] }));
    expect(mounted.host.textContent).toContain('No vector collections yet');
    expect(titleBadge(mounted.host)).toBe('0 collections');
  });
});

function fakeApi(over: Partial<VectorsApi> = {}): VectorsApi {
  return {
    scope: 'workspace',
    list: vi.fn(async () => COLLECTIONS),
    describe: vi.fn(),
    vectors: vi.fn(),
    search: vi.fn(),
    create: vi.fn(async (c) => collection(c.name, { dimension: c.dimension, distance: c.distance, workspace_id: 'ws-1' })),
    deleteVectors: vi.fn(),
    drop: vi.fn(),
    ...over,
  } as VectorsApi;
}

const field = (name: string) => document.querySelector(`[data-field="${name}"]`) as HTMLInputElement;

describe('NewCollectionDialog', () => {
  it('creates a collection from its name, dimension and distance', async () => {
    const api = fakeApi();
    const onCreated = vi.fn();
    mounted = await mount(NewCollectionDialog, { api, onClose: vi.fn(), onCreated });
    await mounted.type(field('name'), 'acme_notes');
    await mounted.type(field('dimension'), '384');
    await mounted.select(field('distance'), 'dot');
    await mounted.click(document.querySelector('[data-action="create-collection"]'));
    await mounted.flush();
    expect(api.create).toHaveBeenCalledWith({ name: 'acme_notes', dimension: 384, distance: 'dot' });
    expect(onCreated).toHaveBeenCalledWith(expect.objectContaining({ name: 'acme_notes' }));
  });

  it('says a taken name under the name, as the API answers it (409)', async () => {
    const api = fakeApi({
      create: vi.fn(async () => {
        throw new VectorsApiError('Collection demo already exists', 409);
      }),
    });
    const onCreated = vi.fn();
    mounted = await mount(NewCollectionDialog, { api, onClose: vi.fn(), onCreated });
    await mounted.type(field('name'), 'demo');
    await mounted.type(field('dimension'), '3');
    await mounted.click(document.querySelector('[data-action="create-collection"]'));
    await mounted.flush();
    expect(onCreated).not.toHaveBeenCalled();
    const alert = field('name').parentElement?.querySelector('[role="alert"]');
    expect(alert?.textContent).toBe('Collection demo already exists');
  });

  it('checks the fields before calling the API', async () => {
    const api = fakeApi();
    mounted = await mount(NewCollectionDialog, { api, taken: ['notes'], onClose: vi.fn(), onCreated: vi.fn() });
    await mounted.type(field('name'), 'notes');
    await mounted.type(field('dimension'), '0');
    await mounted.click(document.querySelector('[data-action="create-collection"]'));
    expect(api.create).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain('A collection named notes already exists.');
    expect(document.body.textContent).toContain('A whole number from 1 to 65,536.');
  });
});
