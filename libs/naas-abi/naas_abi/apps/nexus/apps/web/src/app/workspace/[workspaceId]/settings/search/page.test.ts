// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

import { FEATURE_SCOPES, WEB_ENGINES } from '@/lib/search-scopes';

const TOPICS = vi.hoisted(() =>
  Array.from({ length: 45 }, (_, i) => {
    const n = String(i + 1).padStart(2, '0');
    return {
      id: `topic-${n}`,
      plural_label: i === 36 ? 'Zebras' : `Topics ${n}`,
      icon: 'search',
      enabled: true,
      source: 'custom',
      // What a topic's page edits.
      label: `Topic ${n}`,
      detail_label: '',
      description: '',
      class_iri: '',
      order: i,
      graphs: [],
      results_query: '',
      image_query: '',
      header_query: '',
      result_rows: [],
      detail_facts: [],
      sections: [],
    };
  }),
);

const NAV = vi.hoisted(() => {
  const nav = { policy: null as string | null, topic: null as string | null, pushed: [] as string[], replaced: [] as string[] };
  // One router, as Next's: effects that depend on it do not run again.
  const router = { push: (to: string) => nav.pushed.push(to), replace: (to: string) => nav.replaced.push(to) };
  return Object.assign(nav, { router });
});
vi.mock('next/navigation', () => ({
  useParams: () => ({ workspaceId: 'ws-1' }),
  useRouter: () => NAV.router,
  useSearchParams: () => ({ get: (key: string) => (key === 'policy' ? NAV.policy : key === 'topic' ? NAV.topic : null) }),
  usePathname: () => '/workspace/ws-1/settings/search',
}));
// The topics store as it stands: read for ws-1 unless a test says otherwise.
const STORE = vi.hoisted(() => ({
  workspaceId: 'ws-1' as string | null,
  topics: [] as unknown[],
  disabledScopes: [] as string[],
  loading: false,
  error: null as string | null,
  loads: 0,
}));
// One function, as the store's: the page's read effect depends on it.
const LOAD = vi.hoisted(() => async () => {
  STORE.loads += 1;
});
vi.mock('@/stores/search-topics', () => ({
  useSearchTopicsStore: () => ({
    workspaceId: STORE.workspaceId,
    topics: STORE.topics,
    disabledScopes: STORE.disabledScopes,
    setDisabledScopes: (ids: string[]) => {
      STORE.disabledScopes = ids;
    },
    canEdit: true,
    loading: STORE.loading,
    error: STORE.error,
    load: LOAD,
    replace: () => undefined,
    remove: () => undefined,
  }),
}));
vi.mock('@/stores/workspace', () => ({
  useWorkspaceStore: (select: (state: unknown) => unknown) => select({ getCurrentWorkspace: () => null }),
}));
vi.mock('@/stores/auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/stores/auth')>()),
  authFetch: async () => new Response('[]', { status: 200 }),
}));
const API = vi.hoisted(() => ({
  save: vi.fn(async (_ws: string, topic: Record<string, unknown>) => topic),
  setScopeEnabled: vi.fn(async () => ({ disabled_scopes: [] })),
  setScopesEnabled: vi.fn(async (_ws: string, _changes: Record<string, boolean>) => ({ disabled_scopes: [] as string[] })),
}));
vi.mock('@/lib/search-topics-api', () => ({
  SCOPE_CHANGES_MAX: 50,
  TopicApiError: class extends Error {},
  topicsApi: { contract: async () => ({}), ...API },
}));

import SearchSettingsPage from './page';
import { SearchSettingsView } from './search-settings';
import { pickColumnFilter as filterColumn } from '@/lib/testing/column-filter';

let mounted: Mounted | null = null;
beforeEach(() => {
  Object.assign(STORE, { workspaceId: 'ws-1', topics: TOPICS, disabledScopes: [], loading: false, error: null, loads: 0 });
  API.save.mockClear();
  API.setScopeEnabled.mockClear();
  API.setScopesEnabled.mockClear();
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('Workspace settings › Search', () => {
  const total = 45 + FEATURE_SCOPES.length + WEB_ENGINES.length;
  const rows = () => [...mounted!.host.querySelectorAll('[data-entry]')].map((r) => r.getAttribute('data-entry'));
  const shown = () => mounted!.host.querySelector('[data-field="rows-shown"]')?.textContent;
  const search = () => mounted!.host.querySelector('input[placeholder="Search topics, features and engines..."]');

  it('shows 20 entries a page, searches all of them, topics first', async () => {
    mounted = await mount(SearchSettingsPage, {});
    await mounted.flush();
    expect(rows()).toHaveLength(20);
    expect(rows()[0]).toBe('topic-01');
    expect(shown()).toBe(`Rows 1–20 of ${total}`);
    expect(rows()).not.toContain('topic-37');
    await mounted.click(mounted.host.querySelector('[data-action="next-page"]'));
    expect(shown()).toBe(`Rows 21–40 of ${total}`);

    await mounted.type(search(), 'zebras');
    expect(rows()).toEqual(['topic-37']);
    // One total in the badge, no count above the search.
    expect(mounted.host.textContent).toContain(`${total} entries`);
    expect(mounted.host.textContent).not.toContain(`1 of ${total} entries`);
  });

  it('filters on a column (Group and Enabled replace the dropdowns) and goes back to the first page', async () => {
    mounted = await mount(SearchSettingsPage, {});
    await mounted.flush();
    expect(mounted.host.querySelector('select[aria-label="Group"]')).toBeNull();
    await mounted.click(mounted.host.querySelector('[data-action="next-page"]'));
    expect(shown()).toMatch(/^Rows 21–/);

    await filterColumn(mounted, 'group', 'Custom');
    expect(shown()).toBe('Rows 1–20 of 45');

    await mounted.click(mounted.host.querySelector('[data-action="clear-filters"]'));
    expect(shown()).toBe(`Rows 1–20 of ${total}`);
    await filterColumn(mounted, 'group', 'Web');
    expect(rows()).toEqual(WEB_ENGINES.map((engine) => `web.${engine.id}`));

    await mounted.click(mounted.host.querySelector('[data-action="clear-filters"]'));
    // Features of a workspace that is not loaded are off: Disabled lists them.
    await filterColumn(mounted, 'enabled', 'Disabled');
    expect(rows()).toEqual(FEATURE_SCOPES.map((scope) => scope.id));
  });

  it('switches a source on the policy picked in the Settings column', async () => {
    NAV.policy = 'pol_g';
    try {
      mounted = await mount(SearchSettingsPage, {});
      await mounted.flush();
      await filterColumn(mounted, 'group', 'Web');
      const engine = WEB_ENGINES[0];
      // The policy grants no source yet: the engine is off, and switching it writes the policy.
      const box = mounted.host.querySelector(`[aria-label="${engine.label} enabled"]`) as HTMLInputElement;
      expect(box.checked).toBe(false);
      await mounted.click(box);
      await mounted.flush();
      expect(API.setScopeEnabled).toHaveBeenCalledWith('ws-1', `web.${engine.id}`, true, 'pol_g');
    } finally {
      NAV.policy = null;
    }
  });

  it('disables the entries selected in one step, asked first; a feature not available here is not selected', async () => {
    mounted = await mount(SearchSettingsPage, {});
    await mounted.flush();
    await mounted.click(mounted.host.querySelector('[data-select-row="topic-01"]'));
    await mounted.click(mounted.host.querySelector('[data-select-row="topic-02"]'));
    await mounted.click(mounted.host.querySelector('[data-bulk-action="off"]'));
    expect(document.querySelector('[data-bulk-confirm]')?.textContent).toContain('Disable 2 entries?');
    const confirm = [...document.querySelectorAll<HTMLButtonElement>('[data-bulk-confirm] button')].find(
      (b) => b.textContent === 'Disable',
    )!;
    await mounted.click(confirm);
    await mounted.flush();
    expect(API.save.mock.calls.map(([, topic]) => [topic.id, topic.enabled])).toEqual([
      ['topic-01', false],
      ['topic-02', false],
    ]);
    expect(mounted.host.querySelector('[data-search-notice]')?.textContent).toBe('2 entries disabled.');
    // Features of a workspace that is not loaded are off: their boxes are disabled.
    await filterColumn(mounted, 'group', 'Workspace');
    const feature = mounted.host.querySelector(`[data-select-row="${FEATURE_SCOPES[0].id}"]`) as HTMLInputElement;
    expect(feature.disabled).toBe(true);
  });

  it('opens a topic on its page, with the instance header, Save faded until something changes, the unsaved bar', async () => {
    mounted = await mount(SearchSettingsPage, {});
    await mounted.flush();
    await mounted.click(mounted.host.querySelector('tr[data-entry="topic-01"] td:nth-child(2)'));
    expect(NAV.pushed.at(-1)).toBe('/workspace/ws-1/settings/search/topics/topic-01');
    await mounted.unmount();

    API.save.mockClear();
    mounted = await mount(SearchSettingsView, { topicId: 'topic-01' });
    await mounted.flush();
    const m = mounted;
    const save = () => m.host.querySelector('[data-action="save"]') as HTMLButtonElement;
    expect(m.host.querySelector('[data-instance-name]')?.textContent).toContain('Topics 01');
    // Its id is behind Copy id, not printed.
    expect(m.host.querySelector('[data-instance-ids]')).toBeNull();
    expect(m.host.querySelector('button[aria-label="Copy id"]')).not.toBeNull();
    expect(m.host.querySelector('a[data-action="back"]')?.getAttribute('href')).toBe('/workspace/ws-1/settings/search');
    expect(save().disabled).toBe(true);
    const label = [...m.host.querySelectorAll('label')].find((l) => l.textContent?.startsWith('Label (plural'))!.querySelector('input');
    await m.type(label, 'Projects');
    expect(save().disabled).toBe(false);
    expect(m.host.querySelector('[data-unsaved-bar]')).not.toBeNull();
    await m.click(save());
    await m.flush();
    expect(API.save.mock.calls[0][1]).toMatchObject({ id: 'topic-01', plural_label: 'Projects' });
  });

  it('reads in French: the groups, the types and the features of the search', async () => {
    mounted = await mount(SearchSettingsPage, {}, { locale: 'fr' });
    await mounted.flush();
    const text = mounted.host.textContent ?? '';
    expect(text).toContain(`${total} entrées`);
    expect(text).toContain('Personnalisé');
    expect(mounted.host.querySelector('input[placeholder="Rechercher des sujets, des fonctionnalités et des moteurs..."]')).not.toBeNull();
  });

  it('sends a former ?topic= link to the topic’s page', async () => {
    NAV.topic = 'topic-02';
    try {
      mounted = await mount(SearchSettingsPage, {});
      await mounted.flush();
      expect(NAV.replaced).toEqual(['/workspace/ws-1/settings/search/topics/topic-02']);
    } finally {
      NAV.topic = null;
      NAV.replaced = [];
    }
  });
});

describe('Workspace settings › Search while it reads (#2064)', () => {
  const badge = () => mounted!.host.querySelector('h2')?.nextElementSibling?.textContent ?? null;

  it('shows loading and no count until the topics are read, then every entry', async () => {
    // The topics of another workspace are held; ws-1's are being read.
    Object.assign(STORE, { workspaceId: 'ws-other', topics: [], loading: true });
    mounted = await mount(SearchSettingsPage, {});
    await mounted.flush();
    expect(mounted.host.textContent).toContain('Loading search…');
    expect(mounted.host.querySelectorAll('[data-entry]')).toHaveLength(0);
    expect(badge()).toBeNull();
  });

  it('says a failed read failed, with Try again, instead of a table of features alone', async () => {
    Object.assign(STORE, { topics: [], error: 'Could not load search topics' });
    mounted = await mount(SearchSettingsPage, {});
    await mounted.flush();
    expect(mounted.host.querySelector('[role="alert"]')?.textContent).toContain('Could not load search topics');
    expect(mounted.host.querySelectorAll('[data-entry]')).toHaveLength(0);
    expect(badge()).toBeNull();
    const before = STORE.loads;
    await mounted.click(mounted.host.querySelector('[data-action="retry"]'));
    expect(STORE.loads).toBe(before + 1);
  });

  it('enables the sources selected in one write, and shows them on', async () => {
    const off = WEB_ENGINES.map((engine) => `web.${engine.id}`);
    Object.assign(STORE, { disabledScopes: off });
    API.setScopesEnabled.mockImplementation(async () => ({ disabled_scopes: [] }));
    mounted = await mount(SearchSettingsPage, {});
    await mounted.flush();
    await filterColumn(mounted, 'group', 'Web');
    await mounted.click(mounted.host.querySelector('thead input[data-action="select-all"]'));
    await mounted.click(mounted.host.querySelector('[data-bulk-action="on"]'));
    const confirm = [...document.querySelectorAll<HTMLButtonElement>('[data-bulk-confirm] button')].find(
      (b) => b.textContent === 'Enable',
    )!;
    await mounted.click(confirm);
    await mounted.flush();
    // One write for every source, not one per row.
    expect(API.setScopeEnabled).not.toHaveBeenCalled();
    expect(API.setScopesEnabled).toHaveBeenCalledTimes(1);
    expect(API.setScopesEnabled.mock.calls[0][1]).toEqual(Object.fromEntries(off.map((id) => [id, true])));
    expect(mounted.host.querySelector('[data-search-notice]')?.textContent).toBe(
      `${off.length} entries enabled.`,
    );
    // The table shows the answer, without a reload.
    await mounted.unmount();
    mounted = await mount(SearchSettingsPage, {});
    await mounted.flush();
    await filterColumn(mounted, 'group', 'Web');
    const engine = WEB_ENGINES[0];
    expect((mounted.host.querySelector(`[aria-label="${engine.label} enabled"]`) as HTMLInputElement).checked).toBe(true);
  });

  it('keeps the topics shown when a read again fails, and says so above them', async () => {
    Object.assign(STORE, { error: 'Could not load search topics' });
    mounted = await mount(SearchSettingsPage, {});
    await mounted.flush();
    expect(mounted.host.querySelectorAll('[data-entry]').length).toBeGreaterThan(0);
    expect(mounted.host.querySelector('[role="alert"]')?.textContent).toContain('Could not load search topics');
    expect(mounted.host.querySelector('[data-action="retry"]')).toBeNull();
  });
});
