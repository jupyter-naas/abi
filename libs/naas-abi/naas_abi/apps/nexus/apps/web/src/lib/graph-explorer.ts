import { msg, type Text } from '@/i18n/message';
import type { DictionaryTerm } from './ontology-dictionary-tree';
import type { FeatureResource } from './feature-office-agents';
import type { TemporalInventory } from './graph-timeline';

export interface ExplorerGraph {
  id: string;
  uri: string;
  label: string;
  role_label: string;
  can_write?: boolean;
  /** The catalog's last change of the graph (ISO), when it records one. */
  updated_at?: string | null;
  /** What the graph holds, as typed when it was created or edited. */
  description?: string | null;
  /** The workspace IAM placed the graph in (its owner), none when placed nowhere. */
  owner_workspace_id?: string | null;
  owner_workspace_name?: string | null;
  /** The graph's logo: a URL (`nexus:logo`) or a path in the storage (`nexus:logo_path`). */
  logo?: string | null;
  logo_path?: string | null;
  /** The logo URL as the browser loads it (a module asset, an upload: from the API). */
  logo_src?: string | null;
}
export interface ExplorerClass {
  uri: string;
  label: string;
  count: number;
  parents: string[];
  /** Its `owl:equivalentClass`es in the schema graph, stated either way round. */
  equivalents?: string[];
  /** Its description in the schema graph (skos:definition, IAO definition, rdfs:comment). */
  description?: string;
}
/** `null` = the metric could not be computed (e.g. a store read error), never 0. */
export interface ExplorerKpis {
  instances: number | null;
  named_individuals: number | null;
  triples: number;
  classes: number | null;
  predicates: number | null;
  relations: number | null;
  literal_values: number | null;
  labeled_instances: number | null;
}
export interface ExplorerGraphMetrics extends ExplorerGraph, ExplorerKpis {
  unavailable?: string[];
  computed_at?: string | null;
  /** Snapshot still being computed server-side; metrics are null meanwhile. */
  pending?: boolean;
}
export interface ExplorerOverview {
  permissions?: { can_create_graph: boolean };
  graphs: ExplorerGraph[];
  selected_graphs: string[];
  kpis: ExplorerKpis;
  graph_metrics: ExplorerGraphMetrics[];
  classes: ExplorerClass[];
  /** Metrics missing for at least one graph in the selection. */
  unavailable?: string[];
  /** KPI key -> graph URIs left out of that consolidated total (metric unreadable there). */
  excluded?: Partial<Record<keyof ExplorerKpis, string[]>>;
  /** Graph URI -> predicates whose objects could not be read (left out of relations/literals). */
  unreadable_predicates?: Record<string, string[]>;
  /** Graph URIs whose snapshot is still computing; they are excluded from the totals meanwhile. */
  pending?: string[];
  /** When the oldest of these counts was computed (ISO); null while any is pending. */
  computed_at?: string | null;
  /** The counts come from the server's read model (#1737), computed in the background. */
  read_model?: boolean;
  /** IRI-object triples per predicate, heaviest first (#2024); null until the counts are refreshed. */
  relation_types?: Array<{ uri: string; label: string; count: number }> | null;
  /** Relations aggregated by the classes of their ends (#2024); null until the counts are refreshed. */
  class_links?: Array<{ source: string; target: string; count: number }> | null;
  /** The dates the graph carries, by property and class (#2028); null until the counts are refreshed. */
  temporal?: TemporalInventory | null;
}
export type ExplorerCatalog = Pick<ExplorerOverview, 'permissions' | 'graphs' | 'selected_graphs' | 'classes' | 'pending'>;

export function graphMode(path: string): 'explorer' | 'composer' {
  return /\/graph\/(composer|explore-next|explore)(?:\/|$)/.test(path) ? 'composer' : 'explorer';
}
/**
 * The `view` values that open a graph (or the selection's instances): one graph's tabs
 * (`instances` is its Overview, then `network`, `individuals`, `details`) and an individual's
 * page (`individual`). See `graph-explorer-page.ts`.
 */
const INSTANCE_VIEWS = ['instances', 'network', 'individuals', 'details', 'individual'];
/** The graphs the platform keeps for itself (the ontologies' schema, Nexus's own): never
 *  listed on the Knowledge graph page (the server leaves them out of its reads too). */
export const TECHNICAL_GRAPHS: readonly string[] = ['http://ontology.naas.ai/graph/schema', 'http://ontology.naas.ai/graph/nexus'];

/** What a graph's IRI says of where it comes from: the path before its own name, after
 *  `/graph/` ("people" for .../graph/people/example). A workspace's segment (`ws-…`)
 *  keeps its id, after its name when known (two workspaces' "market" graphs differ by it);
 *  a graph at the root says nothing (null). */
export function graphModule(uri: string, workspaceName?: string | null): string | null {
  const at = uri.indexOf('/graph/');
  if (at < 0) return null;
  const segments = uri.slice(at + '/graph/'.length).split(/[/#]/).filter(Boolean).slice(0, -1);
  if (!segments.length) return null;
  return segments.map((segment) => (/^ws-[0-9a-f]+$/i.test(segment) && workspaceName ? `${workspaceName} · ${segment}` : segment)).join(' / ');
}

export function explorerScope(query: string) {
  const p = new URLSearchParams(query);
  return {
    graphs: [...new Set(p.getAll('graph'))].sort(),
    classes: [...new Set(p.getAll('classFilter'))].sort(),
    activeClass: p.get('class') || '',
    hierarchy: p.get('list') === 'hierarchy',
    /** The sidebar's classes grouped by BFO 7 bucket (`list=bfo`). */
    bfo: p.get('list') === 'bfo',
    dashboard: !INSTANCE_VIEWS.includes(p.get('view') || '') && !p.get('class') && !p.has('classFilter'),
  };
}
/** The graph the page has open, for the Knowledge Graph agent's pane (its tools default to it):
 *  the URL's one graph, else the graph of the individual whose page is open; none over several. */
export function openGraphResource(query: string): FeatureResource | null {
  const graphs = explorerScope(query).graphs;
  const id = graphs.length === 1 ? graphs[0] : new URLSearchParams(query).get('selectedGraph');
  return id ? { feature: 'graph', kind: 'graph', id } : null;
}
export function explorerQuery(query: string, changes: Record<string, string | string[] | null>) {
  const p = new URLSearchParams(query);
  for (const [key, value] of Object.entries(changes)) {
    p.delete(key);
    for (const entry of Array.isArray(value) ? value : value === null ? [] : [value])
      if (entry) p.append(key, entry);
  }
  return p.toString();
}
export function toggleValue(values: string[], value: string) {
  return values.includes(value) ? values.filter((item) => item !== value) : [...values, value];
}
export function classTerms(classes: ExplorerClass[]): DictionaryTerm[] {
  const names = new Map(classes.map((item) => [item.uri, item.label]));
  return classes.map((item) => ({
    id: item.uri,
    name: item.label,
    type: 'entity',
    parents: item.parents.map((id) => ({ id, name: names.get(id) || id })),
    equivalents: (item.equivalents ?? []).map((id) => ({ id, name: names.get(id) || id })),
  }));
}
export interface ExplorerInstanceHit {
  uri: string;
  label: string;
  graph_uri: string;
  class_uri: string;
  class_label: string;
  /** Every graph it is in, once merged (`mergeInstanceHits`): `graph_uri` is the first. */
  graph_uris?: string[];
}

/**
 * One row per instance: an IRI found in several graphs is listed once, its graphs gathered
 * in `graph_uris` (in the order found), at the place of its first row.
 */
export function mergeInstanceHits<T extends { uri: string; graph_uri?: string }>(hits: T[]): Array<T & { graph_uris: string[] }> {
  const merged = new Map<string, T & { graph_uris: string[] }>();
  for (const hit of hits) {
    const found = merged.get(hit.uri);
    if (!found) merged.set(hit.uri, { ...hit, graph_uris: hit.graph_uri ? [hit.graph_uri] : [] });
    else if (hit.graph_uri && !found.graph_uris.includes(hit.graph_uri)) found.graph_uris.push(hit.graph_uri);
  }
  return [...merged.values()];
}

/** A row's graph hint: its graph's name, or "N graphs" when it is in several. */
export function instanceGraphsHint(graphUris: string[], graphLabels: Record<string, string>): { text: Text; title: string } {
  const names = graphUris.map((uri) => graphLabels[uri] || uri);
  return { text: names.length > 1 ? msg('common.graphCount', { count: names.length }) : names[0] || '', title: names.join('\n') };
}

export interface ClassInstanceGroup {
  class_uri: string;
  class_label: string;
  instance_count: number;
  instances: ExplorerInstanceHit[];
}

export const EXPLORER_SIDEBAR_INSTANCE_LIMIT = 50;

/** All Graphs (empty selection) or two or more named graphs. One selected graph is never mixed. */
export function explorerScopeHasMultipleGraphs(
  scopeGraphs: readonly string[],
  workspaceGraphCount: number,
): boolean {
  return scopeGraphs.length > 1 || (scopeGraphs.length === 0 && workspaceGraphCount > 1);
}

/** Trailing graph hint only when the current list can actually mix graphs. */
export function explorerShowsGraphHint(
  scopeGraphs: readonly string[],
  workspaceGraphCount: number,
  visibleGraphUris: readonly string[],
): boolean {
  if (!explorerScopeHasMultipleGraphs(scopeGraphs, workspaceGraphCount)) return false;
  const seen = new Set<string>();
  for (const uri of visibleGraphUris) {
    if (uri) seen.add(uri);
  }
  return seen.size > 1;
}

/** Nest search hits as class parents with instance children. Class-only hits stay empty so the sidebar can load members. */
export function groupSearchHitsByClass(
  hits: Array<{
    uri: string;
    label: string;
    kind: 'class' | 'individual';
    class_uri: string;
    class_label: string;
    graph_uri: string;
    instance_count: number;
  }>,
): ClassInstanceGroup[] {
  const groups = new Map<string, ClassInstanceGroup>();
  function group(uri: string, label: string, count = 0): ClassInstanceGroup {
    const existing = groups.get(uri);
    if (existing) {
      if (label && existing.class_label === existing.class_uri) existing.class_label = label;
      if (count) existing.instance_count = count;
      return existing;
    }
    const created: ClassInstanceGroup = {
      class_uri: uri,
      class_label: label || uri,
      instance_count: count,
      instances: [],
    };
    groups.set(uri, created);
    return created;
  }
  for (const hit of hits) {
    if (hit.kind === 'class') {
      group(hit.uri, hit.class_label || hit.label, hit.instance_count);
      continue;
    }
    const parent = group(hit.class_uri || hit.uri, hit.class_label || hit.class_uri || hit.label);
    parent.instances.push({
      uri: hit.uri,
      label: hit.label,
      graph_uri: hit.graph_uri,
      class_uri: hit.class_uri,
      class_label: hit.class_label,
    });
  }
  for (const item of groups.values()) {
    item.instances = mergeInstanceHits(item.instances);
    item.instances.sort((a, b) => a.label.localeCompare(b.label) || a.uri.localeCompare(b.uri));
  }
  return [...groups.values()].sort(
    (a, b) => a.class_label.localeCompare(b.class_label) || a.class_uri.localeCompare(b.class_uri),
  );
}

export function groupComposerViews<
  T extends { path?: string | null; name?: string | null; label: string },
>(views: T[]) {
  const groups = new Map<string, T[]>();
  for (const view of views) {
    const path = view.path || '';
    groups.set(path, [...(groups.get(path) || []), view]);
  }
  return [...groups]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([path, items]) => ({
      path,
      views: items.sort((a, b) => (a.name || a.label).localeCompare(b.name || b.label)),
    }));
}

/** Poll delay while server-side snapshots compute: 5 s, doubling, capped at 30 s. */
export function pendingPollDelay(attempt: number): number {
  return Math.min(5_000 * 2 ** attempt, 30_000);
}

/**
 * Where the Knowledge graph page reads: a workspace's graphs (the workspace feature),
 * every graph of the catalog (Platform Settings › Data › Knowledge graph, platform
 * administrators only) or an organization's graph (Organization Settings › Knowledge graph,
 * its administrators only). Only a workspace's graphs are changed there.
 */
export type KnowledgeGraphTarget =
  | { scope: 'workspace'; workspaceId: string }
  | { scope: 'platform' }
  | { scope: 'organization'; orgId: string };

/** Where Explore reads: as the Knowledge graph page, or the caller's own graphs (Account › My graphs, #2347). */
export type ExplorerTarget = KnowledgeGraphTarget | { scope: 'me' };

export type ExplorerRead = 'catalog' | 'overview' | 'instances' | 'network' | 'neighbors' | 'paths' | 'timeline' | 'recount' | 'opening';

/** The Explorer route and body of a read: a workspace names itself, the platform reads the
 *  admin routes (`/api/graph/admin/explorer/…`), an organization its own
 *  (`/api/graph/organizations/<id>/explorer/…`), a person theirs (`/api/graph/me/explorer/…`). */
export function explorerRequest(
  target: ExplorerTarget,
  read: ExplorerRead,
  body: Record<string, unknown>,
): { endpoint: string; body: Record<string, unknown> } {
  switch (target.scope) {
    case 'platform':
      return { endpoint: `admin/explorer/${read}`, body };
    case 'organization':
      return { endpoint: `organizations/${encodeURIComponent(target.orgId)}/explorer/${read}`, body };
    case 'me':
      return { endpoint: `me/explorer/${read}`, body };
    case 'workspace':
      return { endpoint: `explorer/${read}`, body: { workspace_id: target.workspaceId, ...body } };
  }
}
