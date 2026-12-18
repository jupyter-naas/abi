// @vitest-environment jsdom
import { createElement, type ComponentType } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { VectorsApi } from '@/components/vectors/vectors-api';
import type { VectorCollection } from '@/components/vectors/vectors-types';

const nav = vi.hoisted(() => ({ query: '', push: vi.fn(), replace: vi.fn() }));
// The configured services (`GET /api/admin/services`): the vector store's adapter.
const services = vi.hoisted(() => ({ list: [{ id: 'vector_store', adapters: ['qdrant'] }] as unknown[] }));
vi.mock('@/stores/auth', async (original) => ({
  ...(await original<typeof import('@/stores/auth')>()),
  authFetch: vi.fn(async () => new Response(JSON.stringify(services.list), { status: 200 })),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: nav.push, replace: nav.replace }),
  usePathname: () => '/settings/data/vector-store',
  useSearchParams: () => new URLSearchParams(nav.query),
  notFound: () => {
    throw new Error('not found');
  },
}));

// `next/dynamic` as the page's loaders resolve: the component once its module is loaded.
// Every load is kept, so a test awaits them all: one still importing when the file
// ends fails the run with an EnvironmentTeardownError.
const dynamicLoads = vi.hoisted(() => [] as Promise<unknown>[]);
vi.mock('next/dynamic', () => ({
  default: (loader: () => Promise<ComponentType<Record<string, unknown>>>) => {
    let loaded: ComponentType<Record<string, unknown>> | null = null;
    dynamicLoads.push(
      loader().then((component) => {
        loaded = component;
      }),
    );
    return (props: Record<string, unknown>) => (loaded ? createElement(loaded, props) : null);
  },
}));
vi.mock('../explorer', () => ({
  DataExplorer: ({ service }: { service: string }) => createElement('div', { 'data-explorer': service }),
}));
// The service page's other dashboards, which its module declares beside the Vectors one.
vi.mock('./dataset-dashboard', () => ({ PlatformDatasetsDashboard: () => null, PlatformDatasetTable: () => null }));
vi.mock('./knowledge-graph-dashboard', () => ({ PlatformKnowledgeGraph: () => null }));

const { PlatformVectors, metadataHintFor } = await import('./vectors-dashboard');

const collection = (name: string, extra: Partial<VectorCollection> = {}): VectorCollection => ({
  name,
  dimension: 3,
  distance: 'cosine',
  vectors: 2,
  workspace_id: null,
  workspace_name: null,
  ...extra,
});

const COLLECTIONS = [
  collection('chat_one', { workspace_id: 'ws-1', workspace_name: 'Acme', vectors: 5 }),
  collection('chat_two', { workspace_id: 'ws-2', workspace_name: null }),
  collection('shared'),
];

function fakeApi(over: Partial<VectorsApi> = {}): VectorsApi {
  return {
    scope: 'platform',
    list: vi.fn(async () => COLLECTIONS),
    describe: vi.fn(async (name: string) => ({
      ...(COLLECTIONS.find((c) => c.name === name) ?? collection(name)),
      embedding_model: 'hash-v1',
      text_search: true,
    })),
    vectors: vi.fn(async () => ({ vectors: [{ id: 'c0', metadata: { text: 'chunk 0' }, vector: null }], next_cursor: null, limit: 50 })),
    search: vi.fn(async () => ({ mode: 'text' as const, hits: [] })),
    create: vi.fn(async (c) => collection(c.name, { dimension: c.dimension, distance: c.distance, vectors: 0 })),
    deleteVectors: vi.fn(),
    drop: vi.fn(async () => undefined),
    embeddingModels: vi.fn(async () => []),
    setModel: vi.fn(),
    ...over,
  } as VectorsApi;
}

let mounted: Mounted | null = null;
beforeEach(() => {
  nav.push.mockReset();
  nav.replace.mockReset();
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  nav.query = '';
  document.body.innerHTML = '';
});

async function render(api: VectorsApi = fakeApi()) {
  mounted = await mount(PlatformVectors, { api });
  await mounted.flush();
  return mounted;
}

const button = (m: Mounted, label: string) =>
  [...m.host.querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent?.includes(label)) ?? null;

describe('Platform Settings › Data › Vector store', () => {
  it('says Qdrant\'s word for metadata when the vector store is Qdrant, and nothing otherwise', () => {
    expect(metadataHintFor([{ id: 'vector_store', adapters: ['qdrant'] }])).toBe('Qdrant: payload');
    expect(metadataHintFor([{ id: 'vector_store', adapters: ['python'] }])).toBeNull();
    expect(metadataHintFor([])).toBeNull();
    expect(metadataHintFor(null)).toBeNull();
  });

  it('renders the workspace\'s Vectors page over every collection, placements by workspace name', async () => {
    const m = await render();
    const page = m.host.querySelector('.vectors-dashboard');
    expect(page?.getAttribute('data-scope')).toBe('platform');
    expect(page?.querySelector('h2')?.textContent).toBe('Vector store');
    expect(page?.textContent).toContain('3 collections');
    const cards = [...m.host.querySelectorAll('[data-collection]')];
    expect(cards.map((c) => c.getAttribute('data-collection'))).toEqual(['chat_one', 'chat_two', 'shared']);
    // The workspace's name, its id when the name is unknown; none for the platform's own (the default).
    expect(cards[0].textContent).toContain('Acme');
    expect(cards[0].textContent).not.toContain('ws-1');
    expect(cards[1].textContent).toContain('Workspace ws-2');
    expect(cards[2].textContent).not.toContain('Platform');
  });

  it('opens a collection on its page, with the platform admin\'s rights', async () => {
    let m = await render();
    await m.click(m.host.querySelector('[data-collection="chat_one"]'));
    expect(nav.push).toHaveBeenCalledWith('/settings/data/vector-store?collection=chat_one');

    await m.unmount();
    nav.query = 'collection=chat_one&tab=info';
    m = await render();
    const page = m.host.querySelector('.vector-collection');
    expect(page?.getAttribute('data-scope')).toBe('platform');
    expect(page?.querySelector('h2')?.textContent).toBe('chat_one');
    expect(m.host.querySelector('[data-info]')?.textContent).toContain('Acme');
    expect(m.host.querySelector('[data-action="drop-collection"]')).not.toBeNull();

    // The platform admin sets the model of any collection.
    expect(m.host.querySelector('[data-model-form]')).not.toBeNull();

    await m.click([...m.host.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find((t) => t.textContent?.startsWith('Table'))!);
    expect(nav.replace).toHaveBeenCalledWith('/settings/data/vector-store?collection=chat_one&tab=table', { scroll: false });
    await m.click([...m.host.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find((t) => t.textContent?.startsWith('Info'))!);
    expect(nav.replace).toHaveBeenLastCalledWith('/settings/data/vector-store?collection=chat_one&tab=info', { scroll: false });
    // Search, the default tab, leaves no tab in the URL.
    await m.click([...m.host.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find((t) => t.textContent?.startsWith('Search'))!);
    expect(nav.replace).toHaveBeenLastCalledWith('/settings/data/vector-store?collection=chat_one', { scroll: false });
    await m.unmount();
    nav.query = 'collection=chat_one&tab=table';
    m = await render();
    await m.flush();
    expect(m.host.querySelector('[data-select-row="c0"]')).not.toBeNull();
    // Qdrant's word next to the Metadata label.
    expect(m.host.querySelector('[data-metadata-label]')?.textContent).toBe('Columns: metadata keys (Qdrant: payload)');

    await m.click(m.host.querySelector('[data-action="back"]'));
    expect(nav.push).toHaveBeenLastCalledWith('/settings/data/vector-store');
  });

  it('creates a collection placed in no workspace, then opens it', async () => {
    const api = fakeApi();
    const m = await render(api);
    await m.click(m.host.querySelector('[data-action="new-collection"]'));
    const dialog = document.querySelector('[role="dialog"]')!;
    expect(dialog.textContent).toContain('placed in no workspace');
    const inputs = dialog.querySelectorAll('input');
    await m.type(inputs[0], 'notes');
    await m.type(inputs[1], '4');
    await m.click(dialog.querySelector('[data-action="create-collection"]'));
    await m.flush();
    // The registry offers no model here: "No model", a free dimension.
    expect(api.create).toHaveBeenCalledWith({ name: 'notes', dimension: 4, distance: 'cosine', embedding_model: null });
    expect(nav.push).toHaveBeenCalledWith('/settings/data/vector-store?collection=notes');
  });

  it('keeps the browser for raw changes: "Browse and edit", on the page and on a collection', async () => {
    let m = await render();
    await m.click(button(m, 'Browse and edit'));
    expect(nav.push).toHaveBeenCalledWith('/settings/data/vector-store?browse=1');

    await m.unmount();
    nav.query = 'collection=chat_one';
    m = await render();
    await m.click(button(m, 'Browse and edit'));
    const target = new URLSearchParams((nav.push.mock.calls.at(-1)?.[0] as string).split('?')[1]);
    expect(JSON.parse(target.get('in') ?? '[]')).toEqual([['chat_one', 'chat_one']]);
  });
});

describe('the Vector store service page', () => {
  async function servicePage(query: string) {
    const { ServicePage } = await import('../service-page');
    // The dynamic modules load, and the service's view the page loads beside them.
    await Promise.all(dynamicLoads);
    await import('./registry').then((r) => r.loadServiceView('vector_store'));
    nav.query = query;
    mounted = await mount(ServicePage, { service: 'vector_store' });
    await mounted.flush();
    return mounted;
  }

  it('shows the Vectors page, and the browser for ?browse=1, ?in= and ?item=', async () => {
    let m = await servicePage('');
    expect(m.host.querySelector('[data-explorer]')).toBeNull();
    expect(m.host.querySelector('.vectors-dashboard, [data-scope="platform"]')).not.toBeNull();
    for (const query of ['browse=1', 'in=%5B%5B%22chat_one%22%2C%22chat_one%22%5D%5D', 'item=chat_one%2Fc0']) {
      await m.unmount();
      m = await servicePage(query);
      expect(m.host.querySelector('[data-explorer]')?.getAttribute('data-explorer')).toBe('vector_store');
    }
  });
});

describe('one icon for vectors', () => {
  it('is the same in Platform Settings and in the workspace', async () => {
    const { VectorsIcon } = await import('@/components/vectors/vectors-icon');
    const { SERVICE_ICONS } = await import('../../../lib/nav');
    const { vectorStoreView } = await import('./vector-store');
    const { SETTINGS_GROUPS } = await import('@/components/shell/settings-nav');
    expect(SERVICE_ICONS.vector_store).toBe(VectorsIcon);
    expect(vectorStoreView.icon).toBe(VectorsIcon);
    const workspaceItem = SETTINGS_GROUPS.flatMap((g) => g.items).find((i) => i.href === '/settings/vectors');
    expect(workspaceItem?.icon).toBe(VectorsIcon);
  });
});
