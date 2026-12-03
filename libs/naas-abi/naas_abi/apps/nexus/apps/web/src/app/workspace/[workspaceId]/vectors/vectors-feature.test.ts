// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { VectorCollection } from '@/components/vectors/vectors-types';

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn(), path: '/workspace/ws-1/vectors' }));
vi.mock('next/navigation', () => ({
  usePathname: () => nav.path,
  useRouter: () => nav,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ workspaceId: 'ws-1' }),
}));
vi.mock('@/components/shell/header', () => ({ Header: () => null }));
vi.mock('@/components/shell/sidebar/dock-profile', () => ({ DockProfile: () => null }));
vi.mock('@/components/shell/workspace-switcher', () => ({ WorkspaceSwitcher: () => null }));
// The rail prefetches every section's column: none is needed to list the rail's items.
vi.mock('@/components/shell/sidebar/section-panel', () => ({ prefetchSectionPanel: () => undefined }));

import { useWorkspaceStore, type Workspace } from '@/stores/workspace';
import { useVectorsStore } from '@/stores/vectors';
import { Sidebar } from '@/components/shell/sidebar';
import { MobileMoreSheet } from '@/components/shell/mobile/mobile-more-sheet';
import VectorsCatalog from './vectors';
import { VectorsCollectionList } from './components/vectors-section';
import { parseVectorsRoute, vectorsCollectionPath } from './lib/vectors-route';
import { canWriteVectors } from './lib/vectors-access';

const COLLECTIONS: VectorCollection[] = [
  { name: 'notes', dimension: 3, distance: 'cosine', vectors: 1200, workspace_id: 'ws-1', embedding_model: 'acme-embed' },
  { name: 'chat_c1', dimension: 3, distance: 'dot', vectors: 4, workspace_id: 'ws-1' },
  { name: 'docs', dimension: 1536, distance: 'cosine', vectors: 9, workspace_id: null },
];

function workspace(role: string, featureFlags: Workspace['featureFlags'] = {}): Workspace {
  return { id: 'ws-1', name: 'Acme', slug: 'acme', currentUserRole: role, featureFlags } as Workspace;
}

function setWorkspace(role: string, featureFlags: Workspace['featureFlags'] = {}) {
  useWorkspaceStore.setState({ currentWorkspaceId: 'ws-1', workspaces: [workspace(role, featureFlags)] });
}

class NoResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

let mounted: Mounted | null = null;
beforeEach(() => {
  vi.stubGlobal('ResizeObserver', NoResizeObserver);
  nav.push.mockClear();
  nav.path = '/workspace/ws-1/vectors';
  useVectorsStore.setState({
    collections: COLLECTIONS,
    loading: false,
    error: null,
    workspaceId: 'ws-1',
    searchQuery: '',
    modelDimension: { model: '', dimension: '' },
    fetchCollections: vi.fn(async () => undefined),
  });
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
});

describe('the Vectors routes', () => {
  it('reads the collection of the URL, and builds its path', () => {
    expect(parseVectorsRoute('/workspace/ws-1/vectors')).toEqual({ isVectorsRoute: true, collection: null });
    expect(parseVectorsRoute('/workspace/ws-1/vectors/notes?tab=search')).toEqual({ isVectorsRoute: true, collection: 'notes' });
    expect(parseVectorsRoute('/workspace/ws-1/datasets')).toEqual({ isVectorsRoute: false, collection: null });
    expect(vectorsCollectionPath('ws-1', 'acme~notes')).toBe('/workspace/ws-1/vectors/acme~notes');
    expect(canWriteVectors('admin')).toBe(true);
    expect(canWriteVectors('member')).toBe(false);
  });
});

describe('the Vectors page of a workspace', () => {
  it('offers New collection to owners and admins only', async () => {
    setWorkspace('member');
    mounted = await mount(VectorsCatalog, {});
    expect(mounted.host.querySelector('h2')?.nextElementSibling?.textContent).toBe('3 collections');
    expect(mounted.host.querySelector('[data-action="new-collection"]')).toBeNull();
    await mounted.unmount();

    setWorkspace('admin');
    mounted = await mount(VectorsCatalog, {});
    const create = mounted.host.querySelector('[data-action="new-collection"]');
    expect(create?.textContent).toBe('New collection');
    await mounted.click(create);
    expect(document.querySelector('[data-new-collection]')).not.toBeNull();
  });

  it('opens a collection from its card', async () => {
    setWorkspace('member');
    mounted = await mount(VectorsCatalog, {});
    await mounted.click(mounted.host.querySelector('[data-collection="docs"]'));
    expect(nav.push).toHaveBeenCalledWith('/workspace/ws-1/vectors/docs');
  });
});

describe('Vectors in the sidebar', () => {
  const railIds = (host: HTMLElement) => [...host.querySelectorAll('[data-nav-id]')].map((n) => n.getAttribute('data-nav-id'));

  it('shows the Vectors rail item only with the feature', async () => {
    setWorkspace('member');
    mounted = await mount(Sidebar, {});
    expect(railIds(mounted.host)).toContain('vectors');
    await mounted.unmount();

    setWorkspace('member', { vectors: false });
    mounted = await mount(Sidebar, {});
    expect(railIds(mounted.host)).not.toContain('vectors');
    expect(railIds(mounted.host)).toContain('datasets');
  });

  it('shows Vectors in the mobile sheet only with the feature', async () => {
    setWorkspace('viewer');
    mounted = await mount(MobileMoreSheet, { open: true, onClose: vi.fn() });
    expect(document.body.textContent).toContain('Vectors');
    await mounted.unmount();
    document.body.innerHTML = '';

    setWorkspace('viewer', { vectors: false });
    mounted = await mount(MobileMoreSheet, { open: true, onClose: vi.fn() });
    expect(document.body.textContent).not.toContain('Vectors');
  });

  it('lists the collections by model, No model last, each A to Z; searches them, and opens one', async () => {
    setWorkspace('member');
    nav.path = '/workspace/ws-1/vectors/notes';
    mounted = await mount(VectorsCollectionList, {});
    const rows = () => [...mounted!.host.querySelectorAll('[data-collection-row]')].map((r) => r.getAttribute('data-collection-row'));
    const groups = () =>
      [...mounted!.host.querySelectorAll('[data-model-group]')].map((g) => [
        g.querySelector('.vectors-section-label')?.textContent,
        [...g.querySelectorAll('[data-collection-row]')].map((r) => r.getAttribute('data-collection-row')),
      ]);
    expect(groups()).toEqual([
      ['acme-embed', ['notes']],
      ['No model', ['chat_c1', 'docs']],
    ]);
    expect(rows()).toEqual(['notes', 'chat_c1', 'docs']);
    expect(mounted.host.querySelector('[data-collection-row="notes"]')?.getAttribute('aria-current')).toBe('page');
    expect(mounted.host.querySelector('[data-collection-row="notes"]')?.textContent).toContain('1,200');
    await mounted.type(mounted.host.querySelector('input[aria-label="Search collections"]'), 'dot');
    expect(rows()).toEqual(['chat_c1']);
    await mounted.click(mounted.host.querySelector('[data-collection-row="chat_c1"]'));
    expect(nav.push).toHaveBeenCalledWith('/workspace/ws-1/vectors/chat_c1');
    await mounted.click(mounted.host.querySelector('button.shell-sidebar-home'));
    expect(nav.push).toHaveBeenLastCalledWith('/workspace/ws-1/vectors');
  });

  it('holds All models and All dimensions under All collections; they narrow the list and the page', async () => {
    setWorkspace('member');
    mounted = await mount(VectorsCollectionList, {});
    const home = mounted.host.querySelector('button.shell-sidebar-home');
    const filters = home?.nextElementSibling;
    expect(filters?.classList.contains('vectors-section-filters')).toBe(true);
    const [models, dimensions] = [...filters!.querySelectorAll('select')];
    expect([...models.options].map((o) => o.textContent)).toEqual(['All models', 'acme-embed', 'No model']);
    expect([...dimensions.options].map((o) => o.textContent)).toEqual(['All dimensions', '3', '1,536']);
    const rows = () => [...mounted!.host.querySelectorAll('[data-collection-row]')].map((r) => r.getAttribute('data-collection-row'));

    await mounted.select(models, '__none__');
    expect(rows()).toEqual(['chat_c1', 'docs']);
    await mounted.select(dimensions, '1536');
    expect(rows()).toEqual(['docs']);
    await mounted.unmount();

    // The page shows the same choice, and has no such dropdowns of its own.
    mounted = await mount(VectorsCatalog, {});
    const cards = [...mounted.host.querySelectorAll('[data-collection]')].map((c) => c.getAttribute('data-collection'));
    expect(cards).toEqual(['docs']);
    expect([...mounted.host.querySelectorAll('option')].map((o) => o.textContent)).not.toContain('All models');
  });
});
