/**
 * Search scopes — everything the search page can look into.
 *
 * Three kinds, one shape:
 * - `feature`: a Nexus feature (Apps, Chat, Files, Ontology…), searched by a
 *   client provider over that feature's own API (`search-providers.ts`);
 * - `topic`:   a SPARQL search topic (People, Organizations…, `search-topics.ts`);
 * - `web`:     the external engines and private sources of the legacy search.
 *
 * Every scope can be switched on or off for the "All" view (sidebar toggles),
 * and opened on its own (`?scope=<id>`). Pure: no store, no fetch.
 */
import { msg, type Message, type Text } from '@/i18n/message';
import type { FeatureKey } from '@/lib/feature-access';
import type { SearchTopic } from '@/lib/search-topics';

export type ScopeKind = 'feature' | 'topic' | 'web';

export interface SearchScope {
  id: string;
  kind: ScopeKind;
  /** A message of the catalog (`access.searchSources`); a topic's own label, from the API. */
  label: Text;
  /** Lucide icon name (see `components/search/topic-icon.tsx`). */
  icon: string;
  description: Text;
  /** Workspace feature flag that must be on for the scope to exist. */
  feature?: FeatureKey;
  /** Off by default in the "All" view (e.g. Web sends the query to third parties). */
  offByDefault?: boolean;
}

export type ScopeHitAction =
  | { kind: 'href'; href: string }
  | { kind: 'external'; href: string }
  | { kind: 'file'; source: string; path: string; type: 'file' | 'folder' }
  /** A topic individual: opens the topic's detail on the search page. */
  | { kind: 'topic-item'; topic: string; uri: string };

export interface ScopeHit {
  id: string;
  title: string;
  subtitle?: string | null;
  snippet?: string | null;
  image?: string | null;
  /** A topic's metadata rows (Organization, Role, LinkedIn…), shown as in the topic's own results. */
  rows?: { id: string; label: string; value: string }[];
  action: ScopeHitAction | null;
}

export interface ScopeResult {
  hits: ScopeHit[];
  hasMore: boolean;
  /** Every match when the scope can count them (topics), not only the hits returned. */
  total?: number;
  /** Caveat shown under the group, e.g. what the provider does not cover yet. */
  note?: string;
}

/** The exact count when the scope gives one, else what came back ("5+" when there is more). */
export function formatHitCount(result: Pick<ScopeResult, 'hits' | 'hasMore' | 'total'>): string {
  if (typeof result.total === 'number') return String(result.total);
  return `${result.hits.length}${result.hasMore ? '+' : ''}`;
}

export const ALL_SCOPE = 'all';
export const WEB_SCOPE = 'web';

/** The Nexus features the search can read: their ids are their feature keys. */
type FeatureScopeId = Extract<
  FeatureKey,
  'chat' | 'apps' | 'slides' | 'documents' | 'sheets' | 'files' | 'datasets' | 'vectors' | 'ontology' | 'graph' | 'maps' | 'agents'
>;

const featureScope = (id: FeatureScopeId, icon: string): SearchScope => ({
  id,
  kind: 'feature',
  feature: id,
  icon,
  label: msg(`access.searchSources.features.${id}.label`),
  description: msg(`access.searchSources.features.${id}.description`),
});

/** Nexus features the search can read, in sidebar order (Agents, not on the sidebar, last). */
export const FEATURE_SCOPES: readonly SearchScope[] = [
  featureScope('chat', 'MessageSquare'),
  featureScope('apps', 'AppWindow'),
  featureScope('slides', 'Presentation'),
  featureScope('documents', 'FileText'),
  featureScope('sheets', 'Sheet'),
  featureScope('files', 'Folder'),
  featureScope('datasets', 'Database'),
  featureScope('vectors', 'Boxes'),
  featureScope('ontology', 'BookOpen'),
  featureScope('graph', 'Network'),
  featureScope('maps', 'MapPin'),
  featureScope('agents', 'Bot'),
];

/**
 * Engines `/api/search/web` implements. Each can be switched off per workspace as "web.<id>".
 * Their labels are brand names, the same in every language.
 */
export const WEB_ENGINES: readonly { id: string; label: string; icon: string; description: Message }[] = [
  { id: 'wikipedia', label: 'Wikipedia', icon: 'BookOpen', description: msg('access.searchSources.engines.wikipedia') },
  { id: 'duckduckgo', label: 'DuckDuckGo', icon: 'Search', description: msg('access.searchSources.engines.duckduckgo') },
];
export const WEB_ENGINE_IDS: readonly string[] = WEB_ENGINES.map(e => e.id);
export const webEngineScopeId = (engineId: string) => `web.${engineId}`;

/**
 * Every source of the search the workspace's offer names or leaves out
 * (`search_source/<id>`, the API's `search.sources.ALL_SOURCES`).
 */
export const SEARCH_SOURCE_IDS: readonly string[] = [
  ...FEATURE_SCOPES.map(s => s.id),
  ...WEB_ENGINES.map(e => webEngineScopeId(e.id)),
];

/** Engines the workspace has not switched off. */
export function allowedWebEngines(disabled: readonly string[]): string[] {
  return WEB_ENGINE_IDS.filter(id => !disabled.includes(webEngineScopeId(id)));
}

export const WEB_SCOPE_DEF: SearchScope = {
  id: WEB_SCOPE, kind: 'web', label: msg('access.searchSources.web.label'), icon: 'Globe', offByDefault: true,
  description: msg('access.searchSources.web.description'),
};

/** Ids a custom topic may not take: they name features or views of the page. */
export const RESERVED_SCOPE_IDS: readonly string[] = [ALL_SCOPE, WEB_SCOPE, ...FEATURE_SCOPES.map(s => s.id)];

export function topicScope(topic: SearchTopic): SearchScope {
  return { id: topic.id, kind: 'topic', label: topic.plural_label, icon: topic.icon, description: topic.description };
}

/**
 * Every scope available here: enabled topics, the features the workspace has
 * and has not switched off in Settings → Search, then Web while one of its
 * engines is still allowed.
 */
export function availableScopes(
  topics: SearchTopic[],
  featureOn: (feature: FeatureKey) => boolean,
  disabled: readonly string[] = [],
): SearchScope[] {
  return [
    ...topics.filter(t => t.enabled).map(topicScope),
    ...FEATURE_SCOPES.filter(s => (!s.feature || featureOn(s.feature)) && !disabled.includes(s.id)),
    ...(allowedWebEngines(disabled).length ? [WEB_SCOPE_DEF] : []),
  ];
}

/** Toggles store only what differs from the default, so a new topic starts on. */
export function isScopeOn(scope: SearchScope, overrides: Record<string, boolean>): boolean {
  return overrides[scope.id] ?? !scope.offByDefault;
}

/** The name of a kind of scope, as the sidebar and Settings › Search group them. */
export const scopeGroupLabel = (kind: ScopeKind): Message => msg(`access.searchSources.groups.${kind}`);

export function scopeGroups(scopes: SearchScope[]): { id: ScopeKind; label: Message; scopes: SearchScope[] }[] {
  const kinds: ScopeKind[] = ['topic', 'feature', 'web'];
  return kinds
    .map(id => ({ id, label: scopeGroupLabel(id), scopes: scopes.filter(s => s.kind === id) }))
    .filter(g => g.scopes.length > 0);
}

// -- matching ------------------------------------------------------------------

export function fold(value: string): string {
  return value.normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();
}

/** 3 exact, 2 prefix, 1 contained (title or any other field), 0 no match. Every word must match. */
export function matchScore(query: string, title: string, ...fields: (string | null | undefined)[]): number {
  const q = fold(query);
  if (!q) return 1;
  const t = fold(title);
  const rest = fields.filter(Boolean).map(f => fold(f!)).join(' \u0000 ');
  const words = q.split(/\s+/);
  if (!words.every(w => t.includes(w) || rest.includes(w))) return 0;
  if (t === q) return 3;
  if (t.startsWith(q)) return 2;
  return 1;
}

/** Rank items by `matchScore`, then title; keep `limit`, report whether more matched. */
export function rankItems<T>(
  items: readonly T[],
  query: string,
  fields: (item: T) => [string, ...(string | null | undefined)[]],
  limit: number,
): { items: T[]; hasMore: boolean } {
  const scored = items
    .map(item => { const [title, ...rest] = fields(item); return { item, title, score: matchScore(query, title, ...rest) }; })
    .filter(entry => entry.score > 0)
    .sort((a, b) => b.score - a.score || a.title.localeCompare(b.title));
  return { items: scored.slice(0, limit).map(e => e.item), hasMore: scored.length > limit };
}
