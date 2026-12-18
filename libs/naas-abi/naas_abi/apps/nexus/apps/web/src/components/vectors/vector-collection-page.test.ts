// @vitest-environment jsdom
import { createElement, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { VectorsApiError, createPlatformVectorsApi, createWorkspaceVectorsApi, type VectorsApi } from './vectors-api';
import { platformPlacementLabel } from './vectors-model';
import { NOT_SET, VectorCollectionPage, collectionTab, type VectorCollectionPageProps } from './vector-collection-page';
import type { SearchRun } from './vector-search';
import type { EmbeddingModelOption, VectorCollection, VectorDocument, VectorPage } from './vectors-types';

const NOTES: VectorCollection = {
  name: 'notes',
  dimension: 3,
  distance: 'cosine',
  vectors: 3,
  workspace_id: 'ws-1',
  embedding_model: null,
  text_search: false,
  keyword_search: true,
};

const MODELS: EmbeddingModelOption[] = [
  { id: 'acme-embed', name: 'Acme embed', provider: 'acme', dimension: 3, default: true },
  { id: 'acme-large', name: 'Acme large', provider: 'acme', dimension: 1024, default: false },
  { id: 'acme-any', name: 'Acme any', provider: 'acme', dimension: null, default: false },
];

const doc = (id: string, fields: Record<string, unknown>, metadata: Record<string, unknown> = {}): VectorDocument => ({
  id,
  metadata: { ...fields, ...metadata },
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
    search: vi.fn(async () => ({
      mode: 'text' as const,
      hits: [
        {
          id: 'p-1',
          score: 0.91234,
          metadata: {
            full_name: 'Ada Example',
            headline: 'Data lead',
            skills: ['python', 'sql'],
            text: 'A long CV text',
            embedding_model: 'acme-embed',
            embedding_dimension: 3,
            // A legacy point's nested payload, read back into its metadata by the API.
            title: 'Legacy title',
            page: 4,
          },
          vector: null,
        },
        { id: 'p-2', score: 0.5, metadata: {}, vector: null },
      ],
    })),
    create: vi.fn(),
    deleteVectors: vi.fn(async () => ({ ...collection, vectors: collection.vectors - 1, embedding_model: null, text_search: false })),
    drop: vi.fn(async () => undefined),
    embeddingModels: vi.fn(async () => MODELS),
    setModel: vi.fn(async (_name: string, model: string | null) => ({
      ...collection,
      embedding_model: model,
      text_search: !!model,
    })),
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

/** The page's tabs (not the Search tab's own modes). */
const tabs = (m: Mounted) =>
  [...m.host.querySelectorAll('[role="tab"]')].filter((t) => !t.closest('[aria-label="Search mode"]')).map((t) => t.textContent);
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
    expect(collectionTab('table')).toBe('table');
    // The Table tab's old name still opens it.
    expect(collectionTab('vectors')).toBe('table');
    expect(collectionTab('info')).toBe('info');
    // Search is the default.
    expect(collectionTab('nope')).toBe('search');
    expect(collectionTab(null)).toBe('search');
  });

  it('opens on Search, then Table and Info last, under its KPIs', async () => {
    const m = await render();
    expect(kpis(m)).toEqual([
      expect.stringContaining('Vectors3'),
      expect.stringContaining('Dimension3'),
      expect.stringContaining('Distancecosine'),
      // title, page, source: the metadata keys of the first page.
      expect.stringContaining('Metadata fields3'),
    ]);
    expect(tabs(m)).toEqual(['Search', 'Table3', 'Info']);
    expect(tab(m, 'Search').getAttribute('aria-selected')).toBe('true');
    expect(m.host.querySelector('[data-search-mode]')).not.toBeNull();
    await m.click(tab(m, 'Info'));
    const info = m.host.querySelector('[data-info]')!;
    expect(info.textContent).toContain('This workspace');
    expect(info.querySelector('[data-embedding-model]')?.textContent).toContain('None');
    expect(info.querySelector('[data-model-status]')?.textContent).toBe('No model: semantic search is off');
  });

  it('lists one column per metadata key of the vectors loaded, with no search box', async () => {
    const m = await render({ tab: 'table' });
    expect(headers(m)).toEqual(['#', 'ID', 'page', 'source', 'title']);
    expect(rows(m)).toEqual(['v1', 'v2']);
    expect(m.host.querySelector('[data-loaded]')?.textContent).toContain('2 of 3 vectors loaded');
    expect(m.host.querySelector('[data-vectors-table] input[type="search"]')).toBeNull();
    expect(m.host.querySelector('[data-action="more-like-this"]')).toBeNull();
  });

  it('shows the collection\'s model on Info, as the vector store records it', async () => {
    const m = await render({ api: fakeApi({}, { ...NOTES, embedding_model: 'acme-embed', text_search: true }), tab: 'info' });
    expect(m.host.querySelector('[data-embedding-model]')?.textContent).toContain('acme-embed');
    expect(m.host.querySelector('[data-model-status]')?.textContent).toBe('Semantic search embeds the query with it');
    // No source any more: the model is the collection's.
    expect(m.host.querySelector('[data-model-source]')).toBeNull();
  });

  it('asks for a first model on Info, the default of its dimension chosen, even when it holds vectors', async () => {
    const api = fakeApi();
    const onModelChanged = vi.fn();
    const m = await render({ api, canWrite: true, onModelChanged, tab: 'info' });
    await m.flush();
    expect(m.host.querySelector('[data-model-required]')?.textContent).toContain('no embedding model');
    const select = m.host.querySelector('[data-field="embedding-model"]') as HTMLSelectElement;
    // No "No model" to keep: the models of its dimension, then the others, listed but not offered.
    const options = [...select.options].map((o) => [o.value, o.disabled]);
    expect(options).toEqual([
      ['acme-embed', false],
      ['acme-any', false],
      ['acme-large', true],
    ]);
    expect(select.options[2].textContent).toContain('1,024 dims');
    expect(select.value).toBe('acme-embed');
    await m.click(m.host.querySelector('[data-action="set-model"]'));
    await m.flush();
    expect(api.setModel).toHaveBeenCalledWith('notes', 'acme-embed');
    expect(onModelChanged).toHaveBeenCalledWith(expect.objectContaining({ embedding_model: 'acme-embed' }));
    expect(m.host.querySelector('[data-embedding-model]')?.textContent).toContain('acme-embed');
  });

  it('keeps Set model off when no model of the registry has its dimension', async () => {
    const api = fakeApi({ embeddingModels: vi.fn(async () => MODELS.filter((x) => x.dimension !== null)) }, { ...NOTES, dimension: 7 });
    const m = await render({ api, canWrite: true, tab: 'info' });
    await m.flush();
    const select = m.host.querySelector('[data-field="embedding-model"]') as HTMLSelectElement;
    expect([...select.options].every((o) => o.disabled)).toBe(true);
    expect((m.host.querySelector('[data-action="set-model"]') as HTMLButtonElement).disabled).toBe(true);
    expect(m.host.querySelector('[data-model-form]')?.textContent).toContain('No model of the registry has 7 dimensions');
  });

  it('says who sets the model of a collection without one that the caller cannot write', async () => {
    const m = await render({ canWrite: false, tab: 'info' });
    expect(m.host.querySelector('[data-model-form]')).toBeNull();
    expect(m.host.querySelector('[data-model-required]')?.textContent).toContain('owners and admins');
  });

  it('sends a platform collection without a model to Platform Settings, read-only in a workspace', async () => {
    const api = fakeApi({}, { ...NOTES, workspace_id: null });
    const m = await render({ api, canWrite: true, tab: 'info' });
    await m.flush();
    expect(m.host.querySelector('[data-model-form]')).toBeNull();
    const hint = m.host.querySelector('[data-model-required]')!;
    expect(hint.textContent).toContain('A platform collection');
    expect(hint.querySelector('a')?.getAttribute('href')).toBe('/settings/data/vector-store?collection=notes&tab=info');
  });

  it('changes or clears the model of an empty collection', async () => {
    const api = fakeApi({}, { ...NOTES, vectors: 0, embedding_model: 'acme-embed', text_search: true });
    const m = await render({ api, canWrite: true, tab: 'info' });
    await m.flush();
    const select = m.host.querySelector('[data-field="embedding-model"]') as HTMLSelectElement;
    expect(select.value).toBe('acme-embed');
    // A recorded model of an empty collection may be cleared: "No model" is offered first.
    expect(select.options[0].textContent).toBe(NOT_SET);
    expect(m.host.querySelector('[data-model-locked]')).toBeNull();
    await m.select(select, '');
    await m.click(m.host.querySelector('[data-action="set-model"]'));
    await m.flush();
    expect(api.setModel).toHaveBeenCalledWith('notes', null);
    expect(m.host.querySelector('[data-model-status]')?.textContent).toBe('No model: semantic search is off');
  });

  it('says why the model of a filled collection cannot change, with no picker', async () => {
    const api = fakeApi({}, { ...NOTES, embedding_model: 'acme-embed', text_search: true });
    const m = await render({ api, canWrite: true, tab: 'info' });
    await m.flush();
    expect(m.host.querySelector('[data-model-form]')).not.toBeNull();
    expect(m.host.querySelector('[data-field="embedding-model"]')).toBeNull();
    const locked = m.host.querySelector('[data-model-locked]')?.textContent ?? '';
    expect(locked).toContain('3 vectors');
    expect(locked).toContain('acme-embed');
    expect(locked).toContain('Re-embed into a new collection');
    expect(api.setModel).not.toHaveBeenCalled();
  });

  it('lets the platform admin correct the locked model of a filled collection, after a warning', async () => {
    const api = { ...fakeApi({}, { ...NOTES, embedding_model: 'acme-embed', text_search: true }), scope: 'platform' } as VectorsApi;
    const m = await render({ api, canWrite: true, tab: 'info' });
    await m.flush();
    expect(m.host.querySelector('[data-model-locked]')?.textContent).toContain('3 vectors');
    expect(m.host.querySelector('[data-field="embedding-model"]')).toBeNull();
    await m.click(m.host.querySelector('[data-action="correct-model"]'));
    expect(m.host.querySelector('[data-model-correcting]')?.textContent).toContain('left as they are');
    const select = m.host.querySelector('[data-field="embedding-model"]') as HTMLSelectElement;
    // "No model" first: a correction may clear it.
    expect(select.options[0].textContent).toBe(NOT_SET);
    expect(select.value).toBe('acme-embed');
    await m.select(select, 'acme-any');
    await m.click(m.host.querySelector('[data-action="set-model"]'));
    await m.flush();
    expect(api.setModel).toHaveBeenCalledWith('notes', 'acme-any', { correct: true });
    expect(m.host.querySelector('[data-embedding-model]')?.textContent).toContain('acme-any');
  });

  it('cancels a correction without saving', async () => {
    const api = { ...fakeApi({}, { ...NOTES, embedding_model: 'acme-embed', text_search: true }), scope: 'platform' } as VectorsApi;
    const m = await render({ api, canWrite: true, tab: 'info' });
    await m.flush();
    await m.click(m.host.querySelector('[data-action="correct-model"]'));
    await m.click(m.host.querySelector('[data-action="cancel-correct-model"]'));
    expect(m.host.querySelector('[data-field="embedding-model"]')).toBeNull();
    expect(api.setModel).not.toHaveBeenCalled();
  });

  it('offers no correction in a workspace: it says a platform admin can', async () => {
    const api = fakeApi({}, { ...NOTES, embedding_model: 'acme-embed', text_search: true });
    const m = await render({ api, canWrite: true, tab: 'info' });
    await m.flush();
    expect(m.host.querySelector('[data-action="correct-model"]')).toBeNull();
    expect(m.host.querySelector('[data-model-locked]')?.textContent).toContain('A platform admin can correct');
  });

  it('shows the vector store\'s refusal when it keeps the model', async () => {
    const reason = "Collection 'notes' holds 3 vectors: its embedding model cannot change. Re-embed into a new collection.";
    const api = fakeApi({
      setModel: vi.fn(async () => {
        throw new VectorsApiError(reason, 409);
      }),
    });
    const onModelChanged = vi.fn();
    const m = await render({ api, canWrite: true, onModelChanged, tab: 'info' });
    await m.flush();
    await m.select(m.host.querySelector('[data-field="embedding-model"]') as HTMLSelectElement, 'acme-embed');
    await m.click(m.host.querySelector('[data-action="set-model"]'));
    await m.flush();
    expect(m.host.querySelector('[data-model-form]')?.textContent).toContain(reason);
    expect(onModelChanged).not.toHaveBeenCalled();
    expect(m.host.querySelector('[data-embedding-model]')?.textContent).toContain('None');
  });

  it('hides the model picker from a member, and from another workspace\'s collection', async () => {
    const member = await render({ canWrite: false });
    expect(member.host.querySelector('[data-model-form]')).toBeNull();
    await member.unmount();
    mounted = null;
    const other = await render({ api: fakeApi({}, { ...NOTES, workspace_id: null }), canWrite: true, tab: 'info' });
    expect(other.host.querySelector('[data-model-form]')).toBeNull();
  });

  it('loads the next page with the cursor, after the rows loaded, until there is none', async () => {
    const api = fakeApi();
    const m = await render({ api, tab: 'table' });
    expect(api.vectors).toHaveBeenCalledWith('notes', { limit: 50 }, expect.any(AbortSignal));
    await m.click(m.host.querySelector('[data-action="load-more"]'));
    await m.flush();
    expect(api.vectors).toHaveBeenLastCalledWith('notes', { limit: 50, cursor: 'cursor-2' });
    expect(rows(m)).toEqual(['v1', 'v2', 'v3']);
    expect(headers(m)).toContain('lang');
    expect(m.host.querySelector('[data-action="load-more"]')).toBeNull();
  });

  it('hides every write from a member: no selection, no delete, no Delete collection', async () => {
    const m = await render({ canWrite: false, canDrop: false, tab: 'table' });
    expect(m.host.querySelector('[data-select-row]')).toBeNull();
    expect(m.host.querySelector('[data-action="select-all"]')).toBeNull();
    await m.click(tab(m, 'Info'));
    expect(m.host.querySelector('[data-action="drop-collection"]')).toBeNull();
  });

  it('lets an owner delete the vectors selected, in the workspace\'s own collection only', async () => {
    const api = fakeApi();
    const m = await render({ api, canWrite: true, tab: 'table' });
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
    const platform = await render({ api: fakeApi({}, { ...NOTES, workspace_id: null }), canWrite: true, tab: 'table' });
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
    [...m.host.querySelectorAll<HTMLButtonElement>('[aria-label="Search mode"] [role="tab"]')].find((t) => t.textContent === label);
  const input = (m: Mounted, name: string) => m.host.querySelector(`[data-field="${name}"]`) as HTMLInputElement;
  const WITH_MODEL: VectorCollection = { ...NOTES, embedding_model: 'acme-embed', text_search: true };

  it('searches one text, Semantic by default, with k and a minimum score; no vector or id mode', async () => {
    const api = fakeApi({}, WITH_MODEL);
    const m = await render({ api, tab: 'search' });
    expect(mode(m, 'Semantic')?.getAttribute('aria-selected')).toBe('true');
    expect(mode(m, 'Vector')).toBeUndefined();
    expect(mode(m, 'More like this')).toBeUndefined();
    expect(m.host.querySelector('[data-field="vector"], [data-field="id"]')).toBeNull();
    await m.type(input(m, 'text'), 'data lead');
    await m.type(input(m, 'k'), '4');
    await m.type(input(m, 'min-score'), '0.5');
    await m.click(m.host.querySelector('[data-action="search"]'));
    await m.flush();
    expect(api.search).toHaveBeenCalledWith('notes', { mode: 'text', text: 'data lead', k: 4, minScore: 0.5 }, expect.any(AbortSignal));
  });

  it('shows the results as a table: rank, score to 3 decimals, title, metadata as JSON', async () => {
    const m = await render({ api: fakeApi({}, WITH_MODEL), tab: 'search' });
    await m.type(input(m, 'text'), 'long CV of ada');
    await m.click(m.host.querySelector('[data-action="search"]'));
    await m.flush();
    const head = [...m.host.querySelectorAll('table[aria-label="Search results"] thead th')].map((th) => th.textContent);
    expect(head).toEqual(['#', 'Score', 'Title', 'Metadata']);
    const hit = m.host.querySelector('[data-hit="p-1"]')!;
    expect(hit.querySelector('[data-score]')?.textContent).toBe('0.912');
    expect(hit.querySelector('[data-hit-title]')?.textContent).toBe('Ada Example');
    const metadata = JSON.parse(hit.querySelector('[data-hit-metadata]')?.textContent ?? '{}');
    // No embedding_* nor text.
    expect(metadata).toEqual({
      full_name: 'Ada Example',
      headline: 'Data lead',
      skills: ['python', 'sql'],
      title: 'Legacy title',
      page: 4,
    });
    expect(hit.querySelector('[data-hit-metadata]')?.textContent).toContain('\n  "full_name"');
    // A hit without a name is titled by its id, and has no text to show.
    expect(m.host.querySelector('[data-hit="p-2"] [data-hit-title]')?.textContent).toBe('p-2');
    expect(m.host.querySelector('[data-hit="p-2"] [data-action="show-text"]')).toBeNull();
    // The headers share one style (the results table's class).
    expect(m.host.querySelector('table[aria-label="Search results"]')?.classList.contains('vector-hits-table')).toBe(true);
    // The query's words are marked (yellow), in the title and the text; "of" is not.
    expect([...hit.querySelectorAll('[data-hit-mark]')].map((mark) => mark.textContent)).toEqual(['Ada', 'long', 'CV']);
    // The text's first lines show under the title; More opens it whole in the title's cell, Less closes it.
    expect(hit.querySelector('[data-hit-preview]')?.textContent).toBe('A long CV text');
    const more = hit.querySelector('[data-action="show-text"]')!;
    expect(more.textContent).toBe('More');
    expect(more.getAttribute('title')).toBe('The full text of the indexed document');
    expect(m.host.querySelector('[data-hit-text="p-1"]')).toBeNull();
    await m.click(more);
    expect(hit.querySelector('[data-hit-title]')?.parentElement?.querySelector('[data-hit-text="p-1"]')?.textContent).toBe('A long CV text');
    expect(hit.querySelector('[data-hit-preview]')).toBeNull();
    expect(more.textContent).toBe('Less');
    await m.click(more);
    expect(m.host.querySelector('[data-hit-text="p-1"]')).toBeNull();
  });

  it('says why Semantic is off without an embedding model', async () => {
    const m = await render({ tab: 'search' });
    expect(m.host.querySelector('[data-text-search="off"]')?.textContent).toContain('no embedding model');
    await m.type(input(m, 'text'), 'north');
    await m.click(m.host.querySelector('[data-action="search"]'));
    expect(m.host.textContent).toContain('set one on the Info tab');
  });

  it('searches by keyword over metadata fields, with exact filters, unranked', async () => {
    const api = fakeApi({}, WITH_MODEL);
    const m = await render({ api, tab: 'search' });
    await m.click(mode(m, 'Keyword')!);
    expect(input(m, 'min-score')).toBeNull();
    await m.type(input(m, 'text'), 'python');
    await m.type(input(m, 'fields'), 'text, headline');
    await m.type(input(m, 'filters'), 'sites = Paris');
    await m.click(m.host.querySelector('[data-action="search"]'));
    await m.flush();
    expect(api.search).toHaveBeenCalledWith(
      'notes',
      { mode: 'keyword', keyword: 'python', k: 10, fields: ['text', 'headline'], filters: { sites: 'Paris' } },
      expect.any(AbortSignal),
    );
  });

  it('runs the search the page\'s URL holds, and tells the page each search run', async () => {
    const api = fakeApi({}, WITH_MODEL);
    const onSearched = vi.fn();
    const m = await render({ api, tab: 'search', search: { text: 'north', mode: 'keyword' }, onSearched });
    await m.flush();
    // Run once, in its mode, the form showing it.
    expect(api.search).toHaveBeenCalledTimes(1);
    expect(api.search).toHaveBeenCalledWith(
      'notes',
      expect.objectContaining({ mode: 'keyword', keyword: 'north', k: 10 }),
      expect.any(AbortSignal),
    );
    expect(input(m, 'text').value).toBe('north');
    expect(mode(m, 'Keyword')?.getAttribute('aria-selected')).toBe('true');
    expect(onSearched).toHaveBeenLastCalledWith({ text: 'north', mode: 'keyword' });
    // Back to Semantic, the text still there: searched again, in Semantic.
    await m.click(mode(m, 'Semantic')!);
    await m.flush();
    expect(api.search).toHaveBeenCalledTimes(2);
    expect(onSearched).toHaveBeenLastCalledWith({ text: 'north', mode: 'semantic' });
    // A search of the form: told to the page (it writes the URL).
    await m.type(input(m, 'text'), 'south');
    await m.click(m.host.querySelector('[data-action="search"]'));
    await m.flush();
    expect(api.search).toHaveBeenCalledTimes(3);
    expect(onSearched).toHaveBeenLastCalledWith({ text: 'south', mode: 'semantic' });
  });

  it('keeps Keyword in the URL: a mode change searches again, and a keyword search is echoed back by the URL', async () => {
    const api = fakeApi({}, WITH_MODEL);
    const runs: SearchRun[] = [];
    // The page as the route renders it: the URL's search in, each run written back to it.
    function Routed() {
      const [search, setSearch] = useState<SearchRun | null>({ text: 'east', mode: 'semantic' });
      return createElement(VectorCollectionPage, {
        api,
        name: 'notes',
        workspaceId: 'ws-1',
        tab: 'search',
        search,
        onSearched: (run: SearchRun) => {
          runs.push(run);
          setSearch(run);
        },
      });
    }
    mounted = await mount(Routed, {});
    const m = mounted;
    await m.flush();
    // The URL's semantic search ran; Keyword chosen with its text there: searched again, in Keyword.
    expect(runs).toEqual([{ text: 'east', mode: 'semantic' }]);
    await m.click(mode(m, 'Keyword')!);
    await m.flush();
    expect(runs.at(-1)).toEqual({ text: 'east', mode: 'keyword' });
    await m.type(input(m, 'text'), 'north');
    await m.click(m.host.querySelector('[data-action="search"]'));
    await m.flush();
    await m.flush();
    expect(runs.at(-1)).toEqual({ text: 'north', mode: 'keyword' });
    expect(mode(m, 'Keyword')?.getAttribute('aria-selected')).toBe('true');
    expect(api.search).toHaveBeenLastCalledWith('notes', expect.objectContaining({ mode: 'keyword' }), expect.any(AbortSignal));
    expect(runs.filter((run) => run.text === 'north')).toHaveLength(1);
  });

  it('hides Keyword when the store cannot search by keyword', async () => {
    const m = await render({ api: fakeApi({}, { ...WITH_MODEL, keyword_search: false }), tab: 'search' });
    expect(mode(m, 'Keyword')).toBeUndefined();
    expect(m.host.querySelector('[aria-label="Search mode"]')).toBeNull();
  });
});

describe('the same page in both scopes', () => {
  /** The API's answers, by route: the workspace's and the platform's routes answer the same. */
  function fetcherFor(described: VectorCollection) {
    return vi.fn(async (url: string, init?: RequestInit) => {
      const path = url.split('?')[0];
      const answer = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
      if (init?.method === 'POST' && path.endsWith('/search'))
        return answer({ mode: 'text', hits: [{ id: 'v2', score: 0.5, metadata: { title: 'Beta' }, vector: null }] });
      if (path.endsWith('/vectors')) return answer(FIRST);
      if (path.endsWith('embedding-models')) return answer({ models: MODELS });
      return answer(described);
    });
  }

  async function renderIn(scope: 'workspace' | 'platform') {
    const described: VectorCollection = {
      ...NOTES,
      embedding_model: 'acme-embed',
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
      await m.click(tab(m, 'Info'));
      expect(m.host.querySelector('.vector-collection')?.getAttribute('data-scope')).toBe(scope);
      expect(m.host.querySelector('[data-info]')?.textContent).toContain(scope === 'workspace' ? 'This workspace' : 'Acme');
      expect(!!m.host.querySelector('[data-action="drop-collection"]')).toBe(scope === 'platform');
      // Both set the model: the workspace its own collection's, the platform admin any.
      expect(m.host.querySelector('[data-model-form]')).not.toBeNull();
      await m.click(tab(m, 'Table'));
      seen[scope] = { kpis: kpis(m), tabs: tabs(m), headers: headers(m), rows: rows(m) };
      // Both write: the workspace its own collection, the platform admin any.
      expect(m.host.querySelector('[data-select-row="v1"]')).not.toBeNull();
      const urls = fetcher.mock.calls.map(([url]) => url as string);
      expect(
        urls.every((url) =>
          scope === 'platform'
            ? url.startsWith('/api/vectors/admin/collections/') || url === '/api/vectors/admin/embedding-models'
            : url.includes('workspace_id=ws-1'),
        ),
      ).toBe(true);
      await m.unmount();
      mounted = null;
    }
    expect(seen.platform).toEqual(seen.workspace);
  });

  it('searches the platform\'s collection by meaning and by keyword', async () => {
    const { m, fetcher } = await renderIn('platform');
    await m.click(tab(m, 'Search'));
    const mode = (label: string) =>
      [...m.host.querySelectorAll<HTMLButtonElement>('[aria-label="Search mode"] [role="tab"]')].find((t) => t.textContent === label)!;
    const field = (name: string) => m.host.querySelector(`[data-field="${name}"]`) as HTMLInputElement;
    const run = async () => {
      await m.click(m.host.querySelector('[data-action="search"]'));
      await m.flush();
    };
    await m.type(field('text'), 'north');
    await run();
    // Keyword chosen with the text there: searched again, by keyword.
    await m.click(mode('Keyword'));
    await m.flush();
    const searches = fetcher.mock.calls.filter(([, init]) => init?.method === 'POST');
    expect(searches.map(([url]) => url)).toEqual(Array(2).fill('/api/vectors/admin/collections/notes/search'));
    expect(searches.map(([, init]) => JSON.parse(String(init?.body)))).toEqual([
      { text: 'north', k: 10 },
      { keyword: 'north', k: 10 },
    ]);
    expect(m.host.querySelector('[data-hit="v2"]')).not.toBeNull();
  });
});
