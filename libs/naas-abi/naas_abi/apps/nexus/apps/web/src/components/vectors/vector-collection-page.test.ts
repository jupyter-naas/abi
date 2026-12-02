// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { VectorsApiError, createPlatformVectorsApi, createWorkspaceVectorsApi, type VectorsApi } from './vectors-api';
import { platformPlacementLabel } from './vectors-model';
import { VectorCollectionPage, collectionTab, type VectorCollectionPageProps } from './vector-collection-page';
import type { VectorCollection, VectorDocument, VectorPage } from './vectors-types';

const NOTES: VectorCollection = {
  name: 'notes',
  dimension: 3,
  distance: 'cosine',
  vectors: 3,
  workspace_id: 'ws-1',
  embedding_model: null,
  text_search: false,
};

const doc = (id: string, payload: Record<string, unknown> | null, metadata: Record<string, unknown> = {}): VectorDocument => ({
  id,
  payload,
  metadata,
  vector: null,
});

const FIRST: VectorPage = {
  vectors: [doc('v1', { title: 'Alpha' }, { source: 'a.pdf' }), doc('v2', { title: 'Beta', page: 2 })],
  next_cursor: 'cursor-2',
  limit: 50,
};
const SECOND: VectorPage = { vectors: [doc('v3', { title: 'Gamma' }, { lang: 'en' })], next_cursor: null, limit: 50 };

function fakeApi(over: Partial<VectorsApi> = {}, collection: VectorCollection = NOTES): VectorsApi {
  return {
    scope: 'workspace',
    list: vi.fn(),
    describe: vi.fn(async () => collection),
    vectors: vi.fn(async (_name: string, options?: { cursor?: string | null }) => (options?.cursor ? SECOND : FIRST)),
    search: vi.fn(async () => ({ mode: 'id' as const, hits: [{ id: 'v2', score: 0.91234, metadata: {}, payload: { title: 'Beta' }, vector: null }] })),
    create: vi.fn(),
    deleteVectors: vi.fn(async () => ({ ...collection, vectors: collection.vectors - 1, embedding_model: null, text_search: false })),
    drop: vi.fn(async () => undefined),
    ...over,
  } as VectorsApi;
}

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

async function render(over: Partial<VectorCollectionPageProps> = {}) {
  const props: VectorCollectionPageProps = { api: fakeApi(), name: 'notes', workspaceId: 'ws-1', ...over };
  mounted = await mount(VectorCollectionPage, props);
  await mounted.flush();
  return mounted;
}

const tabs = (m: Mounted) => [...m.host.querySelectorAll('[role="tab"]')].map((t) => t.textContent);
const tab = (m: Mounted, label: string) =>
  [...m.host.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find((t) => t.textContent?.startsWith(label))!;
const kpis = (m: Mounted) =>
  [...m.host.querySelectorAll('[aria-label="Collection figures"] > div')].map((card) => card.textContent);
const headers = (m: Mounted) => [...m.host.querySelectorAll('table[aria-label="Vectors"] thead th')].map((th) => th.textContent);
const rows = (m: Mounted) => [...m.host.querySelectorAll('tr[data-vector]')].map((tr) => tr.getAttribute('data-vector'));

describe('VectorCollectionPage', () => {
  it('goes back by the arrow before its title, and reads its tab from the page', async () => {
    const onBack = vi.fn();
    const m = await render({ onBack });
    expect(m.host.querySelector('h2')?.textContent).toBe('notes');
    await m.click(m.host.querySelector('[data-action="back"]'));
    expect(onBack).toHaveBeenCalled();
    expect(collectionTab('search')).toBe('search');
    expect(collectionTab('nope')).toBe('vectors');
    expect(collectionTab(null)).toBe('vectors');
  });

  it('shows its KPIs and the tabs Vectors, Search and Info', async () => {
    const m = await render();
    expect(kpis(m)).toEqual([
      expect.stringContaining('Vectors3'),
      expect.stringContaining('Dimension3'),
      expect.stringContaining('Distancecosine'),
      // title and page (payload), source (metadata): the keys of the first page.
      expect.stringContaining('Payload fields3'),
    ]);
    expect(tabs(m)).toEqual(['Vectors3', 'Search', 'Info']);
    expect(tab(m, 'Vectors').getAttribute('aria-selected')).toBe('true');

    await m.click(tab(m, 'Info'));
    const info = m.host.querySelector('[data-info]')!;
    expect(info.textContent).toContain('This workspace');
    expect(info.querySelector('[data-embedding-model]')?.textContent).toContain('None recorded');
    await m.click(tab(m, 'Search'));
    expect(m.host.querySelector('[data-search-mode]')).not.toBeNull();
  });

  it('lists the payload, then the metadata, columns of the vectors loaded', async () => {
    const m = await render();
    expect(headers(m)).toEqual(['#', 'ID', 'page', 'title', 'metadata.source', '']);
    expect(rows(m)).toEqual(['v1', 'v2']);
    expect(m.host.querySelector('[data-loaded]')?.textContent).toBe('2 of 3 vectors loaded');
  });

  it('loads the next page with the cursor, after the rows loaded, until there is none', async () => {
    const api = fakeApi();
    const m = await render({ api });
    expect(api.vectors).toHaveBeenCalledWith('notes', { limit: 50 }, expect.any(AbortSignal));
    await m.click(m.host.querySelector('[data-action="load-more"]'));
    await m.flush();
    expect(api.vectors).toHaveBeenLastCalledWith('notes', { limit: 50, cursor: 'cursor-2' });
    expect(rows(m)).toEqual(['v1', 'v2', 'v3']);
    expect(headers(m)).toContain('metadata.lang');
    expect(m.host.querySelector('[data-action="load-more"]')).toBeNull();
  });

  it('hides every write from a member: no selection, no delete, no Delete collection', async () => {
    const m = await render({ canWrite: false, canDrop: false });
    expect(m.host.querySelector('[data-select-row]')).toBeNull();
    expect(m.host.querySelector('[data-action="select-all"]')).toBeNull();
    await m.click(tab(m, 'Info'));
    expect(m.host.querySelector('[data-action="drop-collection"]')).toBeNull();
  });

  it('lets an owner delete the vectors selected, in the workspace\'s own collection only', async () => {
    const api = fakeApi();
    const m = await render({ api, canWrite: true });
    await m.click(m.host.querySelector('[data-select-row="v1"]'));
    await m.click(m.host.querySelector('[data-action="delete-selected"]'));
    const confirm = [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find((b) => b.textContent === 'Delete')!;
    await m.click(confirm);
    await m.flush();
    expect(api.deleteVectors).toHaveBeenCalledWith('notes', ['v1']);
    expect(rows(m)).toEqual(['v2']);
    await m.unmount();
    mounted = null;

    // A platform collection is read-only in the workspace: no selection there, even for its owner.
    const platform = await render({ api: fakeApi({}, { ...NOTES, workspace_id: null }), canWrite: true });
    expect(platform.host.querySelector('[data-select-row]')).toBeNull();
  });

  it('lets the platform admin delete the collection from Info, the name typed back', async () => {
    const api = fakeApi();
    const onDropped = vi.fn();
    const m = await render({ api, canDrop: true, onDropped });
    await m.click(tab(m, 'Info'));
    await m.click(m.host.querySelector('[data-action="drop-collection"]'));
    const dialog = document.querySelector('[role="dialog"]')!;
    await m.type(dialog.querySelector('input'), 'notes');
    const confirm = [...dialog.querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent === 'Delete collection')!;
    await m.click(confirm);
    await m.flush();
    expect(api.drop).toHaveBeenCalledWith('notes');
    expect(onDropped).toHaveBeenCalled();
  });

  it('says a collection it may not see is not found', async () => {
    const api = fakeApi({
      describe: vi.fn(async () => {
        throw new VectorsApiError('Collection not found', 404);
      }),
    });
    const m = await render({ api });
    expect(m.host.textContent).toContain('Collection not found');
    expect(m.host.querySelector('[role="tab"]')).toBeNull();
  });
});

describe('the Search tab', () => {
  const mode = (m: Mounted, label: string) =>
    [...m.host.querySelectorAll<HTMLButtonElement>('[aria-label="Search by"] [role="tab"]')].find((t) => t.textContent === label)!;
  const input = (m: Mounted, name: string) => m.host.querySelector(`[data-field="${name}"]`) as HTMLInputElement;

  it('searches by a pasted vector of the collection\'s dimension, with k', async () => {
    const api = fakeApi();
    const m = await render({ api, tab: 'search' });
    expect(mode(m, 'Vector').getAttribute('aria-selected')).toBe('true');
    await m.type(input(m, 'vector'), '[1, 2]');
    await m.click(m.host.querySelector('[data-action="search"]'));
    expect(api.search).not.toHaveBeenCalled();
    expect(m.host.textContent).toContain('this collection takes 3');
    await m.type(input(m, 'vector'), '[1, 2, 3]');
    await m.type(input(m, 'k'), '4');
    await m.click(m.host.querySelector('[data-action="search"]'));
    await m.flush();
    expect(api.search).toHaveBeenCalledWith('notes', { mode: 'vector', vector: [1, 2, 3], k: 4 }, expect.any(AbortSignal));
    expect(m.host.querySelector('[data-hit="v2"] [data-score]')?.textContent).toBe('0.9123');
  });

  it('disables Text without an embedding model, and says why', async () => {
    const m = await render({ tab: 'search' });
    expect(mode(m, 'Text').disabled).toBe(true);
    expect(m.host.querySelector('[data-text-search="off"]')?.textContent).toContain('no embedding model');
  });

  it('searches by text with the model the collection records', async () => {
    const api = fakeApi({}, { ...NOTES, embedding_model: 'text-embedding-3-small', text_search: true });
    const m = await render({ api, tab: 'search' });
    expect(mode(m, 'Text').disabled).toBe(false);
    expect(m.host.querySelector('[data-text-search="off"]')).toBeNull();
    await m.click(mode(m, 'Text'));
    await m.type(input(m, 'text'), 'quarterly report');
    await m.click(m.host.querySelector('[data-action="search"]'));
    await m.flush();
    expect(api.search).toHaveBeenCalledWith('notes', { mode: 'text', text: 'quarterly report', k: 10 }, expect.any(AbortSignal));
  });

  it('runs "More like this" from a row of the Vectors tab', async () => {
    const api = fakeApi();
    const m = await render({ api });
    const row = m.host.querySelector('tr[data-vector="v1"]')!;
    await m.click(row.querySelector('[data-action="more-like-this"]'));
    await m.flush();
    expect(tab(m, 'Search').getAttribute('aria-selected')).toBe('true');
    expect(mode(m, 'More like this').getAttribute('aria-selected')).toBe('true');
    expect(input(m, 'id').value).toBe('v1');
    expect(api.search).toHaveBeenCalledWith('notes', { mode: 'id', id: 'v1', k: 10 }, expect.any(AbortSignal));
  });
});

describe('the same page in both scopes', () => {
  /** The API's answers, by route: the workspace's and the platform's routes answer the same. */
  function fetcherFor(described: VectorCollection) {
    return vi.fn(async (url: string, init?: RequestInit) => {
      const path = url.split('?')[0];
      const answer = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
      if (init?.method === 'POST' && path.endsWith('/search'))
        return answer({ mode: 'text', hits: [{ id: 'v2', score: 0.5, metadata: {}, payload: { title: 'Beta' }, vector: null }] });
      if (path.endsWith('/vectors')) return answer(FIRST);
      return answer(described);
    });
  }

  async function renderIn(scope: 'workspace' | 'platform') {
    const described: VectorCollection = {
      ...NOTES,
      embedding_model: 'hash-v1',
      text_search: true,
      ...(scope === 'platform' ? { workspace_name: 'Acme' } : {}),
    };
    const fetcher = fetcherFor(described);
    const props: VectorCollectionPageProps =
      scope === 'workspace'
        ? { api: createWorkspaceVectorsApi('ws-1', fetcher), name: 'notes', workspaceId: 'ws-1', canWrite: true }
        : { api: createPlatformVectorsApi(fetcher), name: 'notes', placementOf: platformPlacementLabel, canWrite: true, canDrop: true };
    const m = await render(props);
    return { m, fetcher };
  }

  it('shows the same KPIs, tabs and columns; the placement in each scope\'s words', async () => {
    const seen: Record<string, unknown> = {};
    for (const scope of ['workspace', 'platform'] as const) {
      const { m, fetcher } = await renderIn(scope);
      expect(m.host.querySelector('.vector-collection')?.getAttribute('data-scope')).toBe(scope);
      seen[scope] = { kpis: kpis(m), tabs: tabs(m), headers: headers(m), rows: rows(m) };
      // Both write: the workspace its own collection, the platform admin any.
      expect(m.host.querySelector('[data-select-row="v1"]')).not.toBeNull();
      await m.click(tab(m, 'Info'));
      expect(m.host.querySelector('[data-info]')?.textContent).toContain(scope === 'workspace' ? 'This workspace' : 'Acme');
      expect(!!m.host.querySelector('[data-action="drop-collection"]')).toBe(scope === 'platform');
      const urls = fetcher.mock.calls.map(([url]) => url as string);
      expect(urls.every((url) => (scope === 'platform' ? url.startsWith('/api/vectors/admin/collections/') : url.includes('workspace_id=ws-1')))).toBe(true);
      await m.unmount();
      mounted = null;
    }
    expect(seen.platform).toEqual(seen.workspace);
  });

  it('searches the platform\'s collection in all three modes', async () => {
    const { m, fetcher } = await renderIn('platform');
    await m.click(tab(m, 'Search'));
    const mode = (label: string) =>
      [...m.host.querySelectorAll<HTMLButtonElement>('[aria-label="Search by"] [role="tab"]')].find((t) => t.textContent === label)!;
    const field = (name: string) => m.host.querySelector(`[data-field="${name}"]`) as HTMLInputElement;
    const run = async () => {
      await m.click(m.host.querySelector('[data-action="search"]'));
      await m.flush();
    };
    await m.type(field('vector'), '[1, 0, 0]');
    await run();
    await m.click(mode('More like this'));
    await m.type(field('id'), 'v1');
    await run();
    expect(mode('Text').disabled).toBe(false);
    await m.click(mode('Text'));
    await m.type(field('text'), 'north');
    await run();
    const searches = fetcher.mock.calls.filter(([, init]) => init?.method === 'POST');
    expect(searches.map(([url]) => url)).toEqual(Array(3).fill('/api/vectors/admin/collections/notes/search'));
    expect(searches.map(([, init]) => JSON.parse(String(init?.body)))).toEqual([
      { vector: [1, 0, 0], k: 10 },
      { id: 'v1', k: 10 },
      { text: 'north', k: 10 },
    ]);
    expect(m.host.querySelector('[data-hit="v2"]')).not.toBeNull();
  });
});
