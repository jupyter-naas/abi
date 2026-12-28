import { msg, type Message, type Text } from '@/i18n/message';
import { BFO_BUCKET_BY_TYPE, BFO_BUCKET_BY_URI, type BfoBucketDef } from './bfo-buckets';
import { bfoBucketResolver } from './detail-network';
import { classTerms, explorerQuery, type ExplorerClass } from './graph-explorer';
import { SHOWN_EXPLORATION_MODES, type ExplorationMode } from './graph-exploration';
import { groupClassesByBfoBucket, type BfoBucketGroup } from './ontology-bfo-groups';
import type { DictionaryTerm } from './ontology-dictionary-tree';
import type { GraphEdge, GraphNode } from '@/stores/knowledge-graph';

/**
 * One graph's page in the Knowledge graph, laid out as an ontology's (`ontology-detail-page`):
 * Overview · Individuals · Details, then an individual's own page. The URL's
 * `view` is the tab, `mode` the Individuals tab's view; `view=individual&selected=<iri>` is an individual's page, `from` the
 * tab it was opened from and `selectedGraph` its graph when the sidebar spans several.
 */
export type GraphTab = 'overview' | 'individuals' | 'details';

/** The tabs of a graph's page; their names are the catalog's (`graph.explorerPage.tabs`). */
export const GRAPH_TABS: Array<{ id: GraphTab; label: Message }> = [
  { id: 'overview', label: msg('graph.explorerPage.tabs.overview') },
  { id: 'individuals', label: msg('graph.explorerPage.tabs.individuals') },
  { id: 'details', label: msg('graph.explorerPage.tabs.details') },
];

/** Overview keeps `view=instances`, the view every link to a graph already opens. */
const TAB_VIEW: Record<GraphTab, string> = {
  overview: 'instances',
  individuals: 'individuals',
  details: 'details',
};

export const INDIVIDUAL_VIEW = 'individual';

const isTab = (value: string | null): value is GraphTab => GRAPH_TABS.some((tab) => tab.id === value);

export function graphTab(query: string): GraphTab {
  const view = new URLSearchParams(query).get('view');
  // The Graphs tab became the Individuals tab's graph views: its links open there.
  if (view === 'network' || view === 'individuals') return 'individuals';
  return view === 'details' ? 'details' : 'overview';
}

/** The views of the Individuals tab: the graph's (Explore, Clusters, Paths, Timeline), then its database's. */
export type IndividualsView = ExplorationMode | 'table' | 'gallery';
export const DATABASE_VIEWS = ['table', 'gallery'] as const;

/** The Individuals tab's view, from `mode`: Explore unless another is asked for. */
export function individualsView(query: string): IndividualsView {
  const mode = new URLSearchParams(query).get('mode');
  if ((DATABASE_VIEWS as readonly string[]).includes(mode ?? '')) return mode as IndividualsView;
  return SHOWN_EXPLORATION_MODES.some((item) => item.id === mode) ? (mode as ExplorationMode) : 'explore';
}

/** The query of a tab: an individual's page, its origin and the network's pick are left behind. */
export function graphTabQuery(query: string, tab: GraphTab): string {
  return explorerQuery(query, { view: TAB_VIEW[tab], selected: null, selectedGraph: null, from: null, mode: null, seedClass: null, seedBucket: null, focus: null, within: null });
}

/** The individual whose page the query opens, with its graph (the sidebar's, or the one it was opened in). */
export function individualPage(query: string): { uri: string; graph: string | null } | null {
  const p = new URLSearchParams(query);
  const uri = p.get('selected');
  if (p.get('view') !== INDIVIDUAL_VIEW || !uri) return null;
  const graphs = p.getAll('graph');
  return { uri, graph: p.get('selectedGraph') || (graphs.length === 1 ? graphs[0] : null) };
}

/** Open an individual's page from `from` (a tab), or from the sidebar (no tab: back to the instances). */
export function individualPageQuery(query: string, uri: string, options: { from?: GraphTab | null; graph?: string | null } = {}): string {
  const p = new URLSearchParams(query);
  // From one individual to another, the way back stays the tab the first was opened from.
  const from = options.from === undefined ? (p.get('view') === INDIVIDUAL_VIEW ? p.get('from') : null) : options.from;
  return explorerQuery(query, {
    view: INDIVIDUAL_VIEW,
    selected: uri,
    from: from && isTab(from) ? from : null,
    selectedGraph: options.graph === undefined ? p.get('selectedGraph') : options.graph,
  });
}

/** Where an individual's back control leads, and what it says. */
export function individualReturn(query: string): { query: string; label: Message } {
  const p = new URLSearchParams(query);
  const from = p.get('from');
  const changes = { selected: null, selectedGraph: null, from: null };
  if (isTab(from)) return { query: explorerQuery(query, { ...changes, view: TAB_VIEW[from] }), label: GRAPH_TABS.find((tab) => tab.id === from)!.label };
  const single = p.getAll('graph').length === 1 && !p.get('class') && !p.has('classFilter');
  return { query: explorerQuery(query, { ...changes, view: 'instances' }), label: single ? msg('graph.explorerPage.tabs.overview') : msg('graph.explorerPage.tabs.individuals') };
}

const UNKNOWN = BFO_BUCKET_BY_TYPE.Unknown;

/**
 * A class's BFO bucket, through its superclasses: those the workspace dictionary declares
 * (with the buckets the server resolved through imports) and those the graph catalog read
 * from the schema graph. Asked once per class.
 */
export function classBucketResolver(classes: ExplorerClass[], dictionary: DictionaryTerm[]): (classUri: string) => BfoBucketDef {
  const resolve = bfoBucketResolver([...dictionary, ...classTerms(classes)], { entityFallback: true });
  const known = new Map<string, BfoBucketDef>();
  return (classUri) => {
    if (!classUri) return UNKNOWN;
    let bucket = known.get(classUri);
    if (!bucket) {
      const iri = resolve(classUri);
      bucket = (iri && BFO_BUCKET_BY_URI[iri]) || UNKNOWN;
      known.set(classUri, bucket);
    }
    return bucket;
  };
}

/** The sidebar's BFO 7B list: the classes shown, grouped by bucket, nested under their superclasses. */
export function graphClassBuckets(shown: ExplorerClass[], all: ExplorerClass[], dictionary: DictionaryTerm[]): BfoBucketGroup[] {
  return groupClassesByBfoBucket(classTerms(shown), [...dictionary, ...classTerms(all)]);
}

export interface GraphIndividual {
  uri: string;
  label: string;
  graph_uri?: string;
  class_uri: string;
  class_label: string;
  domain_relations_count?: number;
  range_relations_count?: number;
  properties_count?: number;
}

/** An individual as the Individuals database's record. */
export interface IndividualRecord {
  key: string;
  uri: string;
  label: string;
  graphUri: string;
  classUri: string;
  classLabel: string;
  bucket: BfoBucketDef;
  outgoing: number | null;
  incoming: number | null;
  properties: number | null;
}

const localName = (uri: string) => uri.split(/[#/:]/).filter(Boolean).pop() || uri;

export function individualRecords(items: GraphIndividual[], bucketOf: (classUri: string) => BfoBucketDef, graphUri = ''): IndividualRecord[] {
  return items.map((item) => ({
    key: `${item.graph_uri || graphUri}|${item.uri}`,
    uri: item.uri,
    label: item.label || localName(item.uri),
    graphUri: item.graph_uri || graphUri,
    classUri: item.class_uri,
    classLabel: item.class_label || (item.class_uri ? localName(item.class_uri) : ''),
    bucket: bucketOf(item.class_uri),
    outgoing: item.domain_relations_count ?? null,
    incoming: item.range_relations_count ?? null,
    properties: item.properties_count ?? null,
  }));
}

export interface IndividualsNetworkData {
  items: GraphIndividual[];
  neighbors?: GraphIndividual[];
  relations?: Array<{ source: string; target: string; predicate: string; label: string }>;
}

/**
 * The individuals drawn in the BFO 7 buckets, as the ontology's classes are: one card per
 * individual, in its class's bucket, its class written under its name. With `relations`
 * the links between them are drawn too, with the individuals they reach outside the page.
 */
export function individualsNetwork(
  data: IndividualsNetworkData,
  bucketOf: (classUri: string) => BfoBucketDef,
  { relations }: { relations: boolean },
): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const nodes = new Map<string, GraphNode>();
  const add = (item: GraphIndividual) => {
    if (nodes.has(item.uri)) return;
    const classLabel = item.class_label || (item.class_uri ? localName(item.class_uri) : '');
    nodes.set(item.uri, {
      id: item.uri,
      label: item.label || localName(item.uri),
      type: bucketOf(item.class_uri).type,
      properties: { iri: item.uri, detail: classLabel, class_uri: item.class_uri, class_label: classLabel, graph_uri: item.graph_uri ?? '' },
    });
  };
  data.items.forEach(add);
  if (!relations) return { nodes: [...nodes.values()], edges: [] };
  (data.neighbors ?? []).forEach(add);
  const edges = new Map<string, GraphEdge>();
  for (const relation of data.relations ?? []) {
    if (!nodes.has(relation.source) || !nodes.has(relation.target) || relation.source === relation.target) continue;
    const id = `${relation.source}|${relation.predicate}|${relation.target}`;
    if (!edges.has(id)) edges.set(id, { id, source: relation.source, target: relation.target, type: relation.predicate, label: relation.label || localName(relation.predicate) });
  }
  return { nodes: [...nodes.values()], edges: [...edges.values()] };
}

/**
 * The network read narrowed to the individuals a view keeps (its search): those of the page,
 * the relations that touch them, and the neighbours those relations reach. `null` keeps all.
 */
export function keptNetworkData(data: IndividualsNetworkData, keep: ReadonlySet<string> | null): IndividualsNetworkData {
  if (!keep) return data;
  const items = data.items.filter((item) => keep.has(item.uri));
  const relations = (data.relations ?? []).filter((relation) => keep.has(relation.source) || keep.has(relation.target));
  const onPage = new Set(data.items.map((item) => item.uri));
  const reached = new Set(relations.flatMap((relation) => [relation.source, relation.target]));
  const neighbors = (data.neighbors ?? []).filter((item) => reached.has(item.uri) && !onPage.has(item.uri));
  return { items, neighbors, relations };
}

type CountKind = 'outgoing' | 'incoming' | 'properties';

/**
 * The lines the view's Properties ask the network to write under each individual, after its
 * class (always written): its bucket, its IRI, its relation and property counts.
 */
export function presentIndividualsNetwork(
  network: { nodes: GraphNode[]; edges: GraphEdge[] },
  records: IndividualRecord[],
  fields: readonly string[],
  /** The component's `useText()`: the counts are written "3 outgoing", "1 property" in the page's language. */
  text: (value: Text) => string,
): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const counted = (value: number | null, kind: CountKind) =>
    value === null ? '' : text(msg(`graph.explorerPage.counts.${kind}`, { count: value }));
  const shown = fields.filter((key) => key !== 'name' && key !== 'class');
  if (!shown.length) return network;
  const byUri = new Map(records.map((record) => [record.uri, record]));
  return {
    ...network,
    nodes: network.nodes.map((node) => {
      const record = byUri.get(node.id);
      if (!record) return node;
      const parts = [record.classLabel];
      for (const key of shown) {
        if (key === 'bucket' && record.bucket.type !== 'Unknown') parts.push(record.bucket.type);
        else if (key === 'iri') parts.push(record.uri);
        else if (key === 'outgoing') parts.push(counted(record.outgoing, 'outgoing'));
        else if (key === 'incoming') parts.push(counted(record.incoming, 'incoming'));
        else if (key === 'properties') parts.push(counted(record.properties, 'properties'));
      }
      return { ...node, properties: { ...node.properties, detail: parts.filter(Boolean).join(' · ') } };
    }),
  };
}
