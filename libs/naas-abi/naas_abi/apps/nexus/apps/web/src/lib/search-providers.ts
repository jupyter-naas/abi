'use client';

/**
 * One provider per search scope (see `search-scopes.ts`). A provider takes the
 * query and returns `ScopeHit`s; it reads the feature's own store or API, so
 * search sees exactly what the feature would show this user.
 *
 * Feature providers filter lists client-side with `rankItems` — enough for
 * workspace-sized lists, and the reason a feature with a large corpus (files)
 * says what it does not cover in `note`. Moving a feature to a server-side
 * index changes its provider only.
 */
import { formatter, mediumDate } from '@/i18n/format';
import { msg, translate, type Message } from '@/i18n/message';
import { getApiUrl } from '@/lib/config';
import { termViews } from '@/lib/ontology-navigation';
import { rankItems, type ScopeHit, type ScopeResult, type SearchScope } from '@/lib/search-scopes';
import { topicsApi } from '@/lib/search-topics-api';
import { mapsDatasets } from '@/app/workspace/[workspaceId]/maps/lib/datasets';
import { layerGroupText } from '@/app/workspace/[workspaceId]/maps/lib/maps-layer-groups';
import { readOfficeProjects } from '@/lib/office-lists';
import { useAppsStore } from '@/stores/apps';
import { authFetch, useAuthStore } from '@/stores/auth';
import { readDatasetsList } from '@/stores/datasets';
import { readVectorCollections } from '@/stores/vectors';
import { useOntologyDictionaryStore } from '@/stores/ontology-dictionary';
import { useSearchStore, WEB_ENGINE_IDS } from '@/stores/search';

export interface ProviderContext { workspaceId: string; limit: number }
type Provider = (q: string, ctx: ProviderContext) => Promise<ScopeResult>;

const ws = (ctx: ProviderContext, path: string) => `/workspace/${encodeURIComponent(ctx.workspaceId)}${path}`;
const href = (value: string): ScopeHit['action'] => ({ kind: 'href', href: value });

// The results are texts in the page's language, made when the scope runs (the search pages show
// `title`, `subtitle` and `note` as they are, and an error's `message`).
const updated = (value: string | null | undefined): string | null =>
  value ? translate(msg('shell.sidebar.search.providers.updated', { date: mediumDate(formatter(), value) })) : null;
const untitledChat = () => translate(msg('shell.sidebar.search.providers.untitledChat'));

// Lists that do not change while someone types, and that no feature store keeps: fetched
// once a minute per workspace. The feature lists (Office, Datasets, Vectors) are read through
// the resource cache instead (`lib/feature-list-cache.ts`), the same answer the pages show.
const LIST_TTL_MS = 60_000;
const listCache = new Map<string, { at: number; value: Promise<unknown> }>();
function cachedList<T>(key: string, load: () => Promise<T>): Promise<T> {
  const hit = listCache.get(key);
  if (hit && Date.now() - hit.at < LIST_TTL_MS) return hit.value as Promise<T>;
  const value = load().catch(error => { listCache.delete(key); throw error; });
  listCache.set(key, { at: Date.now(), value });
  return value;
}

async function getJson<T>(path: string, init?: RequestInit): Promise<T> {
  return okJson<T>(await authFetch(`${getApiUrl()}${path}`, init));
}

async function okJson<T>(response: Response): Promise<T> {
  if (!response.ok) throw new Error(translate(msg('shell.sidebar.search.providers.requestFailed', { status: response.status })));
  return response.json() as Promise<T>;
}

function officeProvider(kind: 'documents' | 'slides' | 'sheets'): Provider {
  return async (q, ctx) => {
    const projects = await okJson<{ slug: string; title: string; updated_at?: string | null; archived?: boolean }[]>(
      await readOfficeProjects(kind, ctx.workspaceId),
    );
    const ranked = rankItems(projects.filter(p => !p.archived), q, p => [p.title || p.slug, p.slug], ctx.limit);
    return {
      hasMore: ranked.hasMore,
      hits: ranked.items.map(p => ({
        id: p.slug,
        title: p.title || p.slug,
        subtitle: updated(p.updated_at),
        action: href(ws(ctx, `/${kind}/${encodeURIComponent(p.slug)}`)),
      })),
    };
  };
}

const PROVIDERS: Record<string, Provider> = {
  apps: async (q, ctx) => {
    const store = useAppsStore.getState();
    if (store.workspaceId !== ctx.workspaceId || !store.apps.length) await store.fetchApps(ctx.workspaceId);
    // The catalog lists exactly the apps the caller may open here.
    const apps = useAppsStore.getState().apps;
    const ranked = rankItems(apps, q, a => [a.name, a.description, (a.keywords || []).join(' '), a.category], ctx.limit);
    return {
      hasMore: ranked.hasMore,
      hits: ranked.items.map(a => ({
        id: a.app_id,
        title: `${a.icon_emoji ? `${a.icon_emoji} ` : ''}${a.name}`,
        subtitle: a.category,
        snippet: a.description,
        image: a.avatar_url,
        action: href(ws(ctx, `/apps?open=${encodeURIComponent(a.app_id)}`)),
      })),
    };
  },

  chat: async (q, ctx) => {
    // The API returns only the signed-in user's conversations in this workspace;
    // the browser's conversation store is not a safe source (it may hold others).
    // The person's conversations are private: a view asks for none.
    if (useAuthStore.getState().view) return { hasMore: false, hits: [] };
    const userId = useAuthStore.getState().user?.id ?? 'anonymous';
    const conversations = await cachedList(`chat:${userId}:${ctx.workspaceId}`, () =>
      getJson<{ id: string; title: string; archived?: boolean; updated_at?: string | null }[]>(
        `/api/chat/conversations?workspace_id=${encodeURIComponent(ctx.workspaceId)}&limit=200`,
      ));
    const ranked = rankItems(conversations.filter(c => !c.archived), q, c => [c.title || untitledChat()], ctx.limit);
    return {
      hasMore: ranked.hasMore,
      hits: ranked.items.map(c => ({
        id: c.id,
        title: c.title || untitledChat(),
        subtitle: updated(c.updated_at),
        action: href(ws(ctx, `/chat/${encodeURIComponent(c.id)}`)),
      })),
    };
  },

  files: async (q, ctx) => {
    const params = new URLSearchParams({ path: '', workspace_id: ctx.workspaceId, scope: 'workspace', limit: String(ctx.limit + 1) });
    if (q.trim()) params.set('search', q.trim());
    const data = await getJson<{ files: { name: string; path: string; type: string }[] }>(`/api/files/?${params}`);
    const files = data.files.slice(0, ctx.limit);
    return {
      hasMore: data.files.length > ctx.limit,
      note: translate(msg('shell.sidebar.search.providers.filesNote')),
      hits: files.map(f => ({
        id: f.path,
        title: f.name,
        subtitle: f.type === 'folder' ? translate(msg('shell.sidebar.search.providers.folder')) : f.path,
        action: { kind: 'file', source: 'workspace-files', path: f.path, type: f.type === 'folder' ? 'folder' : 'file' },
      })),
    };
  },

  documents: officeProvider('documents'),
  slides: officeProvider('slides'),
  sheets: officeProvider('sheets'),

  datasets: async (q, ctx) => {
    const { datasets } = await okJson<{ datasets: { name: string; namespace: string; columns: { name: string }[] }[] }>(
      await readDatasetsList(ctx.workspaceId),
    );
    const ranked = rankItems(datasets, q, d => [d.name, d.namespace, d.columns.map(c => c.name).join(' ')], ctx.limit);
    return {
      hasMore: ranked.hasMore,
      hits: ranked.items.map(d => ({
        id: `${d.namespace}.${d.name}`,
        title: d.name,
        subtitle: translate(msg('shell.sidebar.search.providers.datasetSubtitle', { namespace: d.namespace, count: d.columns.length })),
        action: href(ws(ctx, `/datasets/${encodeURIComponent(d.namespace)}/${encodeURIComponent(d.name)}`)),
      })),
    };
  },

  vectors: async (q, ctx) => {
    const { collections } = await okJson<{ collections: { name: string; dimension: number | null; distance: string | null; vectors: number }[] }>(
      await readVectorCollections(ctx.workspaceId),
    );
    const ranked = rankItems(collections, q, c => [c.name, c.distance], ctx.limit);
    return {
      hasMore: ranked.hasMore,
      hits: ranked.items.map(c => ({
        id: c.name,
        title: c.name,
        subtitle: [
          translate(msg('shell.sidebar.search.providers.vectors', { count: c.vectors })),
          c.dimension ? translate(msg('shell.sidebar.search.providers.dimensions', { count: c.dimension })) : null,
          c.distance,
        ]
          .filter(Boolean)
          .join(' · '),
        action: href(ws(ctx, `/vectors/${encodeURIComponent(c.name)}`)),
      })),
    };
  },

  ontology: async (q, ctx) => {
    const store = useOntologyDictionaryStore.getState();
    if (store.workspaceId !== ctx.workspaceId) await store.load(ctx.workspaceId);
    const { terms } = useOntologyDictionaryStore.getState();
    const ranked = rankItems(terms, q, t => [t.name, t.id, (t.definitions || []).map(d => d.value).join(' ')], ctx.limit);
    const kind: Record<string, Message> = {
      entity: msg('shell.sidebar.search.providers.kinds.entity'),
      relationship: msg('shell.sidebar.search.providers.kinds.relationship'),
      attribute: msg('shell.sidebar.search.providers.kinds.attribute'),
      annotation: msg('shell.sidebar.search.providers.kinds.annotation'),
      individual: msg('shell.sidebar.search.providers.kinds.individual'),
    };
    return {
      hasMore: ranked.hasMore,
      hits: ranked.items.map(t => ({
        id: `${t.type}:${t.id}`,
        title: t.name,
        subtitle: `${kind[t.type] ? translate(kind[t.type]) : t.type} · ${t.id}`,
        snippet: t.definitions?.[0]?.value,
        action: href(ws(ctx, `/ontology?${new URLSearchParams({ browser: 'dictionary', view: termViews[t.type], term: t.id, termType: t.type })}`)),
      })),
    };
  },

  graph: async (q, ctx) => {
    if (!q.trim()) return { hits: [], hasMore: false, note: translate(msg('shell.sidebar.search.providers.graphNote')) };
    const data = await getJson<{ results: { id: string; title: string; snippet: string }[] }>('/api/search/private', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query: q, source: 'ontology', workspace_id: ctx.workspaceId }),
    });
    const results = data.results.slice(0, ctx.limit);
    return {
      hasMore: data.results.length > ctx.limit,
      hits: results.map(r => ({ id: r.id, title: r.title, subtitle: r.id, snippet: r.snippet || null, action: null })),
    };
  },

  maps: async (q, ctx) => {
    // The built-in layers in the page's language (`shell.sidebar.maps`, on every page).
    const layers = mapsDatasets(translate).map(m => ({ ...m, group: translate(layerGroupText(m.group)) }));
    const ranked = rankItems(layers, q, m => [m.title, m.description, m.group], ctx.limit);
    return {
      hasMore: ranked.hasMore,
      hits: ranked.items.map(m => ({
        id: m.id,
        title: m.title,
        subtitle: m.group,
        snippet: m.description,
        action: href(ws(ctx, `/maps?layer=${encodeURIComponent(m.id)}`)),
      })),
    };
  },

  agents: async (q, ctx) => {
    // The workspace's agents the caller may use, as the API lists them.
    // Not the agents store: it keeps one list across workspaces.
    const agents = await cachedList(`agents:${ctx.workspaceId}`, () =>
      getJson<{ id: string; name: string; description: string; logo_url: string | null }[]>(
        `/api/agents/?workspace_id=${encodeURIComponent(ctx.workspaceId)}`,
      ));
    const ranked = rankItems(agents, q, a => [a.name, a.description], ctx.limit);
    return {
      hasMore: ranked.hasMore,
      hits: ranked.items.map(a => ({
        id: a.id,
        title: a.name,
        snippet: a.description,
        image: a.logo_url,
        action: href(ws(ctx, `/settings/agents/${encodeURIComponent(a.id)}`)),
      })),
    };
  },
};

async function topicProvider(scope: SearchScope, q: string, ctx: ProviderContext): Promise<ScopeResult> {
  const page = await topicsApi.results(ctx.workspaceId, scope.id, q, 0, ctx.limit);
  return {
    hasMore: page.has_more,
    total: page.total ?? undefined,
    hits: page.items.map(item => ({
      id: item.uri,
      title: item.title,
      subtitle: item.subtitle,
      snippet: item.snippet,
      image: item.image,
      // The same card as the topic's own results: its metadata rows, not a summary line.
      rows: item.rows || [],
      action: { kind: 'topic-item', topic: scope.id, uri: item.uri },
    })),
  };
}

async function webProvider(q: string, ctx: ProviderContext): Promise<ScopeResult> {
  if (!q.trim()) return { hits: [], hasMore: false, note: translate(msg('shell.sidebar.search.providers.webNote')) };
  const store = useSearchStore.getState();
  if (!store.sources.some(s => s.enabled && (store.allowedEngineIds ?? WEB_ENGINE_IDS).includes(s.id))) {
    return { hits: [], hasMore: false, note: translate(msg('shell.sidebar.search.providers.noWebEngine')) };
  }
  if (store.query !== q) await store.search(q);
  const { results, sources } = useSearchStore.getState();
  const sorted = [...results].sort((a, b) => (b.relevance || 0) - (a.relevance || 0));
  return {
    hasMore: sorted.length > ctx.limit,
    hits: sorted.slice(0, ctx.limit).map(r => ({
      id: `${r.sourceId}:${r.id}`,
      title: r.title,
      subtitle: sources.find(s => s.id === r.sourceId)?.name || r.sourceId,
      snippet: r.snippet,
      image: (r.metadata?.image as string | undefined) || null,
      action: r.url ? { kind: 'external', href: r.url } : null,
    })),
  };
}

export function runScope(scope: SearchScope, q: string, ctx: ProviderContext): Promise<ScopeResult> {
  if (scope.kind === 'topic') return topicProvider(scope, q, ctx);
  if (scope.kind === 'web') return webProvider(q, ctx);
  const provider = PROVIDERS[scope.id];
  if (!provider) return Promise.resolve({ hits: [], hasMore: false, note: translate(msg('shell.sidebar.search.providers.notSearchable')) });
  return provider(q, ctx);
}
