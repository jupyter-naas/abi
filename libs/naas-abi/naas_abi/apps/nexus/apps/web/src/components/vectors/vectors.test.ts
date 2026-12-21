// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';
import { sanitizeViews } from '@/components/database-view/use-database-views';
import { VectorsApiError, createPlatformVectorsApi, createWorkspaceVectorsApi, type VectorsApi } from './vectors-api';
import {
  collectionViews,
  DIMENSION_FILTER_ID,
  MAX_CARD_PROPERTIES,
  MODEL_FILTER_ID,
  NO_MODEL_CHOICE,
  cardProperties,
  collectionGroups,
  collectionRecords,
  collectionsSchema,
  withoutQuickFilters,
  workspacePlacement,
  type CollectionKey,
} from './collections-database';
import { VectorsDashboard, type VectorsDashboardProps } from './vectors-dashboard';
import { NewCollectionDialog } from './new-collection-dialog';
import {
  createErrorField,
  EMPTY_SEARCH,
  filterCollections,
  formatScore,
  groupByModel,
  hitText,
  hitTitle,
  markedParts,
  matchesModelDimension,
  metadataKeys,
  modelDimensionOptions,
  modelLock,
  modelOptionLabel,
  modelsForDimension,
  newCollectionProblems as collectionProblems,
  parseFilters,
  placementLabel,
  platformPlacementLabel,
  pointMetadata,
  queryTerms,
  searchQuery as buildSearchQuery,
  NO_MODEL,
  shownMetadata,
  type SearchDraft,
} from './vectors-model';
import type { EmbeddingModelOption, VectorCollection } from './vectors-types';

const en = testTranslator('en');
/** A text as the English page shows it. */
const english = (value: Text): string => (typeof value === 'string' ? value : en(value.key as never, value.values as never));
const COLLECTION_VIEWS = collectionViews(english);

const collection = (name: string, extra: Partial<VectorCollection> = {}): VectorCollection => ({
  name,
  dimension: 384,
  distance: 'cosine',
  vectors: 0,
  workspace_id: null,
  ...extra,
});

const COLLECTIONS = [
  collection('chat_c1', { vectors: 120, workspace_id: 'ws-1', embedding_model: 'acme-embed' }),
  collection('docs', { vectors: 9, dimension: 1536, distance: 'dot' }),
  collection('notes', { vectors: 1500, workspace_id: 'ws-1', embedding_model: 'acme-embed' }),
];

const MODELS: EmbeddingModelOption[] = [
  { id: 'acme-embed', name: 'Acme embed', provider: 'acme', dimension: 384, default: true },
  { id: 'acme-large', name: 'Acme large', provider: 'acme', dimension: 1536, default: false },
  { id: 'acme-any', name: 'Acme any', provider: 'demo', dimension: null, default: false },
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

  it('lists the registry\'s embedding models, sets a model, and sends keyword and min score options', async () => {
    const fetcher = vi.fn(async (_url: string, _init?: RequestInit) => json({ models: MODELS }));
    const api = createWorkspaceVectorsApi('ws-1', fetcher);
    expect(await api.embeddingModels()).toEqual(MODELS);
    expect(fetcher.mock.calls[0][0]).toBe('/api/vectors/registry/embedding-models?workspace_id=ws-1');

    fetcher.mockResolvedValueOnce(json(collection('notes', { embedding_model: 'acme-embed' })));
    await api.setModel('notes', 'acme-embed');
    expect(fetcher.mock.calls[1][0]).toBe('/api/vectors/notes/model?workspace_id=ws-1');
    expect(fetcher.mock.calls[1][1]).toMatchObject({ method: 'PUT', body: JSON.stringify({ embedding_model: 'acme-embed' }) });
    fetcher.mockResolvedValueOnce(json(collection('notes')));
    await api.setModel('notes', null);
    expect(fetcher.mock.calls[2][1]?.body).toBe(JSON.stringify({ embedding_model: null }));

    for (const query of [
      { mode: 'text' as const, text: 'lead', k: 5, minScore: 0.4 },
      { mode: 'keyword' as const, keyword: 'python', k: 5, fields: ['text', 'headline'], filters: { sites: 'Paris' } },
      { mode: 'keyword' as const, keyword: 'python', k: 5, fields: [], filters: {} },
    ]) {
      fetcher.mockResolvedValueOnce(json({ mode: query.mode, hits: [] }));
      await api.search('notes', query);
    }
    expect(fetcher.mock.calls.slice(3).map(([, init]) => init?.body)).toEqual([
      JSON.stringify({ text: 'lead', k: 5, min_score: 0.4 }),
      JSON.stringify({ keyword: 'python', k: 5, fields: ['text', 'headline'], filters: { sites: 'Paris' } }),
      JSON.stringify({ keyword: 'python', k: 5 }),
    ]);

    fetcher.mockResolvedValueOnce(json(collection('people'), 201));
    await api.create({ name: 'people', distance: 'cosine', embedding_model: 'acme-embed', dimension: 384 });
    expect(fetcher.mock.calls.at(-1)?.[1]?.body).toBe(
      JSON.stringify({ name: 'people', distance: 'cosine', embedding_model: 'acme-embed', dimension: 384 }),
    );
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
    fetcher.mockResolvedValueOnce(json({ models: MODELS }));
    await api.embeddingModels();
    fetcher.mockResolvedValueOnce(json(collection('notes')));
    await api.setModel('notes', 'acme-embed');
    fetcher.mockResolvedValueOnce(json(collection('notes')));
    await api.setModel('notes', 'acme-any', { correct: true });
    // A correction says so; a plain set sends no flag.
    const bodies = fetcher.mock.calls
      .filter(([url]) => String(url).endsWith('/model'))
      .map(([, init]) => JSON.parse(String(init?.body)));
    expect(bodies).toEqual([{ embedding_model: 'acme-embed' }, { embedding_model: 'acme-any', correct: true }]);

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
      ['GET', '/api/vectors/admin/embedding-models'],
      ['PUT', '/api/vectors/admin/collections/notes/model'],
      ['PUT', '/api/vectors/admin/collections/notes/model'],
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
    expect(placementLabel(collection('a', { workspace_id: 'ws-1' }), 'ws-1', english)).toBe('This workspace');
    expect(placementLabel(collection('a'), 'ws-1', english)).toBe('Platform');
    expect(placementLabel(collection('a', { workspace_id: 'ws-2' }), null, english)).toBe('Workspace ws-2');
  });

  it('names the workspace a collection is placed in, as Platform Settings says it', () => {
    expect(platformPlacementLabel(collection('a', { workspace_id: 'ws-1', workspace_name: 'Acme' }), english)).toBe('Acme');
    expect(platformPlacementLabel(collection('a', { workspace_id: 'ws-2', workspace_name: null }), english)).toBe('Workspace ws-2');
    expect(platformPlacementLabel(collection('a', { workspace_id: 'ws-2', workspace_name: '  ' }), english)).toBe('Workspace ws-2');
    expect(platformPlacementLabel(collection('a'), english)).toBe('Platform');
  });

  it('reads a point\'s metadata, {} when it has none, and the metadata keys of points', () => {
    const point = { metadata: { title: 'Root', page: 1, embedding_model: 'm' } };
    expect(pointMetadata(point)).toEqual({ title: 'Root', page: 1, embedding_model: 'm' });
    expect(pointMetadata({ metadata: null })).toEqual({});
    expect(
      metadataKeys([
        { metadata: { title: 'a', page: 1, embedding_model: 'm' } },
        { metadata: { source: 'x', embedding_model: 'm' } },
        { metadata: { title: 'b', source: 'y' } },
        { metadata: null },
      ]),
    ).toEqual(['embedding_model', 'page', 'source', 'title']);
  });

  it('titles a hit by full_name, name, title or label, else its id; shows its metadata without embedding_* and text', () => {
    const hit = (metadata: Record<string, unknown> | null) => ({ id: 'p-1', metadata });
    expect(hitTitle(hit({ full_name: 'Ada Example', name: 'ada', title: 'Lead' }))).toBe('Ada Example');
    expect(hitTitle(hit({ name: 'Acme' }))).toBe('Acme');
    expect(hitTitle(hit({ title: 'From the title' }))).toBe('From the title');
    expect(hitTitle(hit(null))).toBe('p-1');
    expect(hitTitle(hit({ label: '  ' }))).toBe('p-1');
    expect(hitText(hit({ text: 'A long CV' }))).toBe('A long CV');

    expect(hitText(hit({}))).toBe('');
    expect(
      shownMetadata(hit({ page: 2, full_name: 'Ada', text: 'long', embedding_model: 'm', embedding_dimension: 3, skills: ['x'] })),
    ).toEqual({ page: 2, full_name: 'Ada', skills: ['x'] });
    expect(formatScore(0.91234)).toBe('0.912');
  });

  it('searches collections by name, distance or model', () => {
    expect(filterCollections(COLLECTIONS, 'dot').map((c) => c.name)).toEqual(['docs']);
    expect(filterCollections(COLLECTIONS, 'acme-embed').map((c) => c.name)).toEqual(['chat_c1', 'notes']);
    expect(filterCollections(COLLECTIONS, '').length).toBe(3);
  });

  it('groups collections by model, the models A to Z, then No model', () => {
    const groups = groupByModel([...COLLECTIONS, collection('alpha', { embedding_model: 'zeta-embed' })], english(NO_MODEL));
    expect(groups.map((g) => [g.label, g.collections.map((c) => c.name)])).toEqual([
      ['acme-embed', ['chat_c1', 'notes']],
      ['zeta-embed', ['alpha']],
      ['No model', ['docs']],
    ]);
    expect(groupByModel([])).toEqual([]);
  });

  it('says why a collection\'s model cannot change: it holds vectors and records one', () => {
    const lock = (c: VectorCollection) => {
      const message = modelLock(c);
      return message && english(message);
    };
    expect(lock(collection('a', { vectors: 1200, embedding_model: 'acme-embed' }))).toBe(
      'It holds 1,200 vectors embedded with acme-embed: its model cannot change. Re-embed into a new collection.',
    );
    expect(lock(collection('a', { vectors: 1, embedding_model: 'acme-embed' }))).toContain('It holds 1 vector embedded');
    // Empty: changed or cleared. No model yet: a first one is declared, even over vectors.
    expect(modelLock(collection('a', { vectors: 0, embedding_model: 'acme-embed' }))).toBeNull();
    expect(modelLock(collection('a', { vectors: 9, embedding_model: null }))).toBeNull();
    expect(modelLock(collection('a', { vectors: 9 }))).toBeNull();
  });

  it('offers the models of a collection\'s dimension, and those that say none', () => {
    expect(modelsForDimension(MODELS, 384).map((m) => m.id)).toEqual(['acme-embed', 'acme-any']);
    expect(modelsForDimension(MODELS, null).map((m) => m.id)).toEqual(['acme-embed', 'acme-large', 'acme-any']);
    expect(modelOptionLabel(MODELS[0], english)).toBe('Acme embed · acme · 384 dims (default)');
    expect(modelOptionLabel(MODELS[2], english)).toBe('Acme any · demo · any dimension');
  });

  it('marks the query\'s words in a text: whole words, any case, no stop word', () => {
    expect(queryTerms('Les états financiers selon IFRS 18 of the group')).toEqual(['états', 'financiers', 'selon', 'ifrs', '18', 'group']);
    expect(queryTerms('a 1 x')).toEqual(['1']);
    expect(markedParts('IFRS 18 and ifrs-9; IFRSs, 180', ['ifrs', '18'])).toEqual([
      { text: 'IFRS', match: true },
      { text: ' ', match: false },
      { text: '18', match: true },
      { text: ' and ', match: false },
      { text: 'ifrs', match: true },
      { text: '-9; IFRSs, 180', match: false },
    ]);
    expect(markedParts('États financiers', ['états'])).toEqual([
      { text: 'États', match: true },
      { text: ' financiers', match: false },
    ]);
    expect(markedParts('no match here', [])).toEqual([{ text: 'no match here', match: false }]);
    expect(markedParts('', ['ifrs'])).toEqual([]);
  });

  it('builds a semantic or a keyword query, and refuses what the collection cannot do', () => {
    const draft = (patch: Partial<SearchDraft>): SearchDraft => ({ ...EMPTY_SEARCH, ...patch });
    const both = { textSearch: true, keywordSearch: true };
    // The query, or its error as the English page shows it.
    const searchQuery = (form: SearchDraft, can: typeof both) => {
      const built = buildSearchQuery(form, can);
      return 'error' in built ? { error: english(built.error) } : built;
    };
    expect(EMPTY_SEARCH.mode).toBe('semantic');
    expect(searchQuery(draft({ text: ' hello ' }), both)).toEqual({ query: { mode: 'text', text: 'hello', k: 10, minScore: null } });
    expect(searchQuery(draft({ text: 'hello', minScore: '0.25', k: '3' }), both)).toEqual({
      query: { mode: 'text', text: 'hello', k: 3, minScore: 0.25 },
    });
    expect(searchQuery(draft({ text: 'hello', minScore: 'high' }), both)).toMatchObject({ error: expect.stringContaining('minimum score') });
    expect(searchQuery(draft({ text: 'hello' }), { ...both, textSearch: false })).toMatchObject({
      error: expect.stringContaining('no embedding model'),
    });
    expect(searchQuery(draft({ mode: 'keyword', text: 'python', fields: 'text, headline ,', filters: 'sites = Paris\n' }), both)).toEqual({
      query: { mode: 'keyword', keyword: 'python', k: 10, fields: ['text', 'headline'], filters: { sites: 'Paris' } },
    });
    expect(searchQuery(draft({ mode: 'keyword', text: 'python' }), { ...both, keywordSearch: false })).toMatchObject({
      error: expect.stringContaining('keyword'),
    });
    expect(searchQuery(draft({ mode: 'keyword', text: 'python', filters: 'sites' }), both)).toMatchObject({
      error: expect.stringContaining('metadata key = value'),
    });
    expect(searchQuery(draft({ text: 'x', k: '101' }), both)).toMatchObject({ error: expect.stringContaining('Top k') });
    expect(parseFilters('a = 1\n\nb=x = y')).toEqual({ filters: { a: '1', b: 'x = y' } });
  });

  it('checks a new collection by field, and puts the API\'s refusals under theirs', () => {
    const newCollectionProblems = (...args: Parameters<typeof collectionProblems>) =>
      Object.fromEntries(Object.entries(collectionProblems(...args)).map(([field, text]) => [field, english(text as Text)]));
    expect(newCollectionProblems({ name: '', dimension: '' })).toEqual({
      name: 'Give the collection a name.',
      dimension: 'Give the dimension of its vectors.',
    });
    expect(newCollectionProblems({ name: '-bad', dimension: '0' })).toMatchObject({ name: expect.any(String), dimension: expect.any(String) });
    expect(newCollectionProblems({ name: 'notes', dimension: '384' }, ['notes']).name).toBe('A collection named notes already exists.');
    expect(newCollectionProblems({ name: 'acme.v2~demo', dimension: '1536' })).toEqual({});
    // A model that says its dimension: none asked for.
    expect(newCollectionProblems({ name: 'people', dimension: '', modelDimension: 1024 })).toEqual({});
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
  const records = collectionRecords(COLLECTIONS, workspacePlacement('ws-1', english));
  const names = (patch: Parameters<typeof view>[0] = {}, search = '') =>
    collectionGroups(records, view(patch), search, collectionsSchema(english)).flatMap((g) => g.records.map((r) => r.name));

  it('reads a record per collection, with its placement', () => {
    expect(records.map((r) => [r.name, r.placement, r.model])).toEqual([
      ['chat_c1', 'This workspace', 'acme-embed'],
      ['docs', 'Platform', ''],
      ['notes', 'This workspace', 'acme-embed'],
    ]);
  });

  it('offers Gallery, Table and List, and has no Updated property', () => {
    expect(COLLECTION_VIEWS.defaultViews().map((v) => v.type)).toEqual(['gallery', 'table', 'list']);
    expect(COLLECTION_VIEWS.propertyKeys).toEqual(['name', 'model', 'placement', 'distance', 'dimension', 'vectors']);
    // Model and Dimension shown by default in every view.
    for (const v of COLLECTION_VIEWS.defaultViews()) expect(v.visible.slice(0, 2)).toEqual(['model', 'dimension']);
  });

  it('narrows by model (or No model) and by dimension, the sidebar\'s choice', () => {
    expect(modelDimensionOptions(COLLECTIONS)).toEqual({ models: ['acme-embed'], noModel: true, dimensions: [384, 1536] });
    const pick = (model: string, dimension: string) =>
      COLLECTIONS.filter((c) => matchesModelDimension(c, { model, dimension })).map((c) => c.name);
    expect(pick('', '')).toEqual(['chat_c1', 'docs', 'notes']);
    expect(pick('acme-embed', '')).toEqual(['chat_c1', 'notes']);
    expect(pick(NO_MODEL_CHOICE, '')).toEqual(['docs']);
    expect(pick('', '1536')).toEqual(['docs']);
    expect(pick('acme-embed', '1536')).toEqual([]);
  });

  it('drops the old bar\'s dropdown filters from a view, and keeps the others', () => {
    const other = { id: 'f1', property: 'placement' as const, operator: 'is' as const, value: 'Platform' };
    const filters = [
      { id: MODEL_FILTER_ID, property: 'model' as const, operator: 'is' as const, value: 'acme-embed' },
      { id: DIMENSION_FILTER_ID, property: 'dimension' as const, operator: 'is' as const, value: '384' },
      other,
    ];
    expect(withoutQuickFilters(filters)).toEqual([other]);
  });

  it('sorts vectors as numbers, filters on the placement, and searches', () => {
    expect(names({ sort: { property: 'vectors', direction: 'desc' } })).toEqual(['notes', 'chat_c1', 'docs']);
    const filters = [{ id: 'f', property: 'placement' as const, operator: 'is' as const, value: 'Platform' }];
    expect(names({ filters })).toEqual(['docs']);
    expect(names({}, 'chat')).toEqual(['chat_c1']);
  });

  it('shows five properties on a card at most, and counts the others', () => {
    const all: CollectionKey[] = ['name', 'model', 'dimension', 'placement', 'distance', 'vectors'];
    expect(cardProperties(all)).toEqual({ shown: all.slice(1), hidden: [] });
    const more = [...all, 'extra' as CollectionKey, 'other' as CollectionKey];
    expect(cardProperties(more)).toEqual({ shown: all.slice(1), hidden: ['extra', 'other'] });
    expect(MAX_CARD_PROPERTIES).toBe(5);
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
    placementOf: workspacePlacement('ws-1', english),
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
    // The platform's collections are the default: no Platform badge; a workspace's own says so.
    const badgesOf = (name: string) =>
      [...mounted!.host.querySelectorAll(`[data-collection="${name}"] .data-card-badges > *`)].map((b) => b.textContent);
    expect(cards.flatMap((c) => badgesOf(c.getAttribute('data-collection')!))).not.toContain('Platform');
    expect(badgesOf('chat_c1')).toContain('This workspace');
    // One height for every card: the gallery's rows take the tallest's.
    expect(mounted.host.querySelector('.vectors-collections-db .database-gallery')).not.toBeNull();
    expect(mounted.host.querySelector('[data-more-properties]')).toBeNull();
    expect(cards[1].textContent).not.toContain('Platform');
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

  it('has no All models or All dimensions of its own, in a workspace or the platform, and shows only what it includes', async () => {
    const options = (host: HTMLElement) => [...host.querySelectorAll('option')].map((o) => o.textContent);
    mounted = await mount(VectorsDashboard, props({ include: (c) => c.name !== 'docs' }));
    expect(options(mounted.host)).not.toContain('All models');
    expect(options(mounted.host)).not.toContain('All dimensions');
    const cards = [...mounted.host.querySelectorAll('[data-collection]')];
    expect(cards.map((c) => c.getAttribute('data-collection'))).toEqual(['chat_c1', 'notes']);
    expect(titleBadge(mounted.host)).toBe('3 collections');
    await mounted.unmount();
    mounted = await mount(VectorsDashboard, props({ scope: 'platform' }));
    expect(options(mounted.host)).not.toContain('All models');
    expect(options(mounted.host)).not.toContain('All dimensions');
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
    create: vi.fn(async (c) => collection(c.name, { dimension: c.dimension ?? null, distance: c.distance, workspace_id: 'ws-1' })),
    deleteVectors: vi.fn(),
    drop: vi.fn(),
    embeddingModels: vi.fn(async () => MODELS),
    setModel: vi.fn(),
    ...over,
  } as VectorsApi;
}

const field = (name: string) => document.querySelector(`[data-field="${name}"]`) as HTMLInputElement;

describe('NewCollectionDialog', () => {
  it('offers the registry\'s models, the default first, and takes the dimension of the one chosen', async () => {
    const api = fakeApi();
    const onCreated = vi.fn();
    mounted = await mount(NewCollectionDialog, { api, onClose: vi.fn(), onCreated });
    await mounted.flush();
    const models = field('embedding-model') as unknown as HTMLSelectElement;
    expect([...models.options].map((o) => o.value)).toEqual(['acme-embed', 'acme-large', 'acme-any', '']);
    expect(models.value).toBe('acme-embed');
    expect(field('dimension').value).toBe('384');
    expect(field('dimension').disabled).toBe(true);
    await mounted.select(models, 'acme-large');
    expect(field('dimension').value).toBe('1536');
    await mounted.type(field('name'), 'people');
    await mounted.click(document.querySelector('[data-action="create-collection"]'));
    await mounted.flush();
    expect(api.create).toHaveBeenCalledWith({ name: 'people', dimension: 1536, distance: 'cosine', embedding_model: 'acme-large' });
    expect(onCreated).toHaveBeenCalled();
  });

  it('creates a collection with no model from its name, a free dimension and its distance', async () => {
    const api = fakeApi();
    const onCreated = vi.fn();
    mounted = await mount(NewCollectionDialog, { api, onClose: vi.fn(), onCreated });
    await mounted.flush();
    await mounted.select(field('embedding-model'), '');
    expect(field('dimension').disabled).toBe(false);
    await mounted.type(field('name'), 'acme_notes');
    await mounted.type(field('dimension'), '384');
    await mounted.select(field('distance'), 'dot');
    await mounted.click(document.querySelector('[data-action="create-collection"]'));
    await mounted.flush();
    expect(api.create).toHaveBeenCalledWith({ name: 'acme_notes', dimension: 384, distance: 'dot', embedding_model: null });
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
    await mounted.flush();
    await mounted.type(field('name'), 'demo');
    await mounted.click(document.querySelector('[data-action="create-collection"]'));
    await mounted.flush();
    expect(onCreated).not.toHaveBeenCalled();
    const alert = field('name').parentElement?.querySelector('[role="alert"]');
    expect(alert?.textContent).toBe('Collection demo already exists');
  });

  it('checks the fields before calling the API', async () => {
    const api = fakeApi();
    mounted = await mount(NewCollectionDialog, { api, taken: ['notes'], onClose: vi.fn(), onCreated: vi.fn() });
    await mounted.flush();
    await mounted.select(field('embedding-model'), '');
    await mounted.type(field('name'), 'notes');
    await mounted.type(field('dimension'), '0');
    await mounted.click(document.querySelector('[data-action="create-collection"]'));
    expect(api.create).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain('A collection named notes already exists.');
    expect(document.body.textContent).toContain('A whole number from 1 to 65,536.');
  });
});
