import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));

import { authFetch, useAuthStore } from './auth';
import { useWorkspaceStore, type Conversation } from './workspace';

/** A Storage of a map, as the browser's. */
function memoryStorage(entries: Record<string, string>): Storage {
  const map = new Map(Object.entries(entries));
  return {
    get length() {
      return map.size;
    },
    key: (i: number) => [...map.keys()][i] ?? null,
    getItem: (k: string) => map.get(k) ?? null,
    setItem: (k: string, v: string) => void map.set(k, String(v)),
    removeItem: (k: string) => void map.delete(k),
    clear: () => map.clear(),
  };
}

/** One key of each kind the app writes (review round 1 of #912). */
const NEXUS_KEYS = {
  'nexus-workspace-storage': '{"state":{}}',
  'nexus-maps': '{}',
  'nexus-datasets': '{}',
  'nexus-search-scopes': '{}',
  'nexus-starred-files': '[]',
  'nexus-models': '{}',
  'nexus:documents:selected': 'quarterly-report',
  'nexus:code:selected-repo': 'acme/secret-repo',
  'nexus.chat.slidesOpenBySlug': '{"deck":"conv-1"}',
  'nexus.tasks.pane-dismissed': '1',
  'nexus.apps.last_open.ws-1': 'crm',
  'nexus.system.jobs.failures-seen': '3',
  'graph-imports-ws-1': '[{"file":"customers.csv","count":1200}]',
  'ontology-imports-ws-1': '[{"file":"acme.ttl"}]',
  'composer-inspect-width-v2': '420',
  'models-panel-visible-columns-v2': '["model"]',
};

let local: Storage;
let session: Storage;

beforeEach(() => {
  // `theme` is the device's light/dark choice (next-themes): not the person's data.
  local = memoryStorage({ ...NEXUS_KEYS, theme: 'dark' });
  session = memoryStorage({ 'nexus-page-draft': 'x', 'ontology-route:ws-1': '/x' });
  vi.stubGlobal('localStorage', local);
  vi.stubGlobal('sessionStorage', session);
  vi.stubGlobal('window', { location: { pathname: '/workspace/w', href: '' }, localStorage: local, sessionStorage: session });
  vi.stubGlobal('document', { cookie: '' });
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', { status: 200 })));
  useAuthStore.setState({ isAuthenticated: true, csrfToken: 'c' });
});

afterEach(() => vi.unstubAllGlobals());

describe('sign-out leaves no Nexus data in the browser (#904, Gn5)', () => {
  it('removes everything the origin kept but the theme, whatever its key', () => {
    useAuthStore.getState().logout();
    expect(Object.keys(NEXUS_KEYS).filter((k) => local.getItem(k) !== null)).toEqual([]);
    expect(session.length).toBe(0);
    expect(local.getItem('theme')).toBe('dark');
    expect(local.length).toBe(1);
  });

  it('removes them when the session expires too', async () => {
    useAuthStore.setState({ isAuthenticated: false });
    vi.mocked(fetch).mockResolvedValue(new Response('{}', { status: 401 }));
    await authFetch('/api/agents');
    expect(local.getItem('nexus-maps')).toBeNull();
    expect(local.getItem('nexus-workspace-storage')).toBeNull();
  });
});

describe('the persisted workspace state (#904, Gn5)', () => {
  it('keeps no message bodies: a conversation reloads them from the API', () => {
    const conversation: Conversation = {
      id: 'conv-1',
      workspaceId: 'w',
      title: 'Q3 numbers',
      messages: [{ id: 'm1', role: 'user', content: 'the secret plan', timestamp: new Date() }] as Conversation['messages'],
      agent: 'abi' as Conversation['agent'],
      createdAt: new Date(),
      updatedAt: new Date(),
    };
    const partialize = useWorkspaceStore.persist.getOptions().partialize!;
    const persisted = partialize({ ...useWorkspaceStore.getState(), conversations: [conversation] }) as {
      conversations: Conversation[];
    };
    expect(persisted.conversations).toHaveLength(1);
    expect(persisted.conversations[0].title).toBe('Q3 numbers');
    expect(persisted.conversations[0].messages).toEqual([]);
    expect(JSON.stringify(persisted)).not.toContain('the secret plan');
  });
});
