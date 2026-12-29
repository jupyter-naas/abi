import { msg, type Message } from '@/i18n/message';
import { BFO_BUCKET_BY_TYPE, BFO_BUCKET_DEFS, type BfoBucketDef } from './bfo-buckets';
import type { ExplorerClass } from './graph-explorer';
import type { PathsQuery } from './graph-paths';
import type { TimelineState } from './graph-timeline';

/**
 * The Network tab as an exploration workspace (#2023): four modes over one shared
 * exploration state, the subgraph a person built (individuals, relations, what was expanded,
 * pinned, hidden), and the pure computations the canvases draw: layouts, the Overview's
 * knowledge universe and composition, the clusters. Nothing here loads a whole graph: every
 * set is bounded by the budgets below.
 */

export type ExplorationMode = 'explore' | 'clusters' | 'paths' | 'timeline';
/** Each mode with what it is for (its tab's hover), as catalog messages (`graph.exploration.modes`). */
export const EXPLORATION_MODES: Array<{ id: ExplorationMode; label: Message; description: Message }> = [
  { id: 'explore', label: msg('graph.exploration.modes.explore.label'), description: msg('graph.exploration.modes.explore.description') },
  { id: 'clusters', label: msg('graph.exploration.modes.clusters.label'), description: msg('graph.exploration.modes.clusters.description') },
  { id: 'paths', label: msg('graph.exploration.modes.paths.label'), description: msg('graph.exploration.modes.paths.description') },
  { id: 'timeline', label: msg('graph.exploration.modes.timeline.label'), description: msg('graph.exploration.modes.timeline.description') },
];
export type ExploreLayout = 'zones' | 'force' | 'radial';
/** The layouts of Explore; their names and hovers are the catalog's (`graph.exploration.layouts`). */
export const EXPLORE_LAYOUTS: ExploreLayout[] = ['force', 'radial', 'zones'];

/** Budgets (#2025): what one step loads, what the canvas holds. */
export const EXPLORE_BUDGET = {
  seed: 50,
  autoNeighbors: 50,
  neighborPage: 100,
  subgraph: 500,
  /** Above this many relations drawn, their labels are left out. */
  labelledEdges: 150,
} as const;

export interface ExploreNode {
  id: string;
  label: string;
  classUri: string;
  classLabel: string;
  graphUri: string;
  /** Its logo or portrait URL, when the graph holds one. */
  image?: string;
  /** Its neighbours were asked for (at least one page). */
  expanded?: boolean;
}
export interface ExploreEdge {
  id: string;
  source: string;
  target: string;
  predicate: string;
  label: string;
  graphUri: string;
}

export interface ExplorationState {
  graphUri: string;
  mode: ExplorationMode;
  layout: ExploreLayout;
  nodes: Record<string, ExploreNode>;
  edges: Record<string, ExploreEdge>;
  selected: string | null;
  focus: string | null;
  pinned: string[];
  hidden: string[];
  /** BFO category types left out of the drawing (a business filter). */
  hiddenBuckets: string[];
  /** Classes left out of the drawing (a business filter). */
  hiddenClasses: string[];
  /** Predicates left out of the drawing (a business filter). */
  hiddenPredicates: string[];
  /** Visual settings. */
  showRelations: boolean;
  showPredicates: boolean;
  zones: boolean;
  /** The seed the canvas was started from: kept so Reset starts again from it. */
  seed: string;
  /** What Paths searches (#2027): its ends and options, and the search last asked for. */
  paths?: PathsQuery;
  /** What Timeline shows (#2028): its view, its period and the classes left out. */
  timeline?: TimelineState;
  /** What the last step could not load (budget reached, page cut). */
  notice: Message | null;
}

export function emptyExploration(graphUri: string): ExplorationState {
  return {
    graphUri,
    mode: 'explore',
    layout: 'force',
    nodes: {},
    edges: {},
    selected: null,
    focus: null,
    pinned: [],
    hidden: [],
    hiddenBuckets: [],
    hiddenClasses: [],
    hiddenPredicates: [],
    showRelations: true,
    showPredicates: false,
    zones: true,
    seed: '',
    notice: null,
  };
}

export interface ReadIndividual {
  uri: string;
  /** Its logo or portrait URL, when the graph holds one. */
  image?: string;
  label?: string;
  class_uri?: string;
  class_label?: string;
  graph_uri?: string;
}
export interface ReadRelation {
  source: string;
  target: string;
  predicate: string;
  label?: string;
  graph_uri?: string;
}

const localName = (uri: string) => uri.split(/[#/:]/).filter(Boolean).pop() || uri;
const edgeId = (r: ReadRelation) => `${r.source}|${r.predicate}|${r.target}`;

function toNode(item: ReadIndividual, graphUri: string): ExploreNode {
  return {
    id: item.uri,
    label: item.label || localName(item.uri),
    classUri: item.class_uri || '',
    classLabel: item.class_label || (item.class_uri ? localName(item.class_uri) : ''),
    graphUri: item.graph_uri || graphUri,
    ...(item.image ? { image: item.image } : {}),
  };
}

/**
 * The state with `items` and `relations` added, within the subgraph budget: individuals past
 * it are left out (and said so), with the relations that would reach them. An individual
 * already drawn keeps what it had (its label, its expansion).
 */
export function addToExploration(
  state: ExplorationState,
  items: ReadIndividual[],
  relations: ReadRelation[],
  options: { expanded?: string; budget?: number } = {},
): ExplorationState {
  const budget = options.budget ?? EXPLORE_BUDGET.subgraph;
  const nodes = { ...state.nodes };
  let left = 0;
  for (const item of items) {
    if (nodes[item.uri]) continue;
    if (Object.keys(nodes).length >= budget) {
      left += 1;
      continue;
    }
    nodes[item.uri] = toNode(item, state.graphUri);
  }
  if (options.expanded && nodes[options.expanded]) nodes[options.expanded] = { ...nodes[options.expanded], expanded: true };
  const edges = { ...state.edges };
  for (const relation of relations) {
    if (!nodes[relation.source] || !nodes[relation.target] || relation.source === relation.target) continue;
    const id = edgeId(relation);
    if (!edges[id])
      edges[id] = {
        id,
        source: relation.source,
        target: relation.target,
        predicate: relation.predicate,
        label: relation.label || localName(relation.predicate),
        graphUri: relation.graph_uri || state.graphUri,
      };
  }
  const hidden = state.hidden.filter((id) => !items.some((item) => item.uri === id));
  return {
    ...state,
    nodes,
    edges,
    hidden,
    notice: left ? msg('graph.exploration.notice', { left, budget }) : null,
  };
}

/** The canvas started again from a read (a page of the graph, a class, an individual). */
export function seedExploration(
  state: ExplorationState,
  seed: string,
  items: ReadIndividual[],
  relations: ReadRelation[],
  neighbors: ReadIndividual[] = [],
): ExplorationState {
  // Every new seed starts in the force layout, whatever the last one was left in.
  const fresh: ExplorationState = {
    ...state,
    layout: 'force',
    nodes: {},
    edges: {},
    selected: null,
    focus: null,
    pinned: [],
    hidden: [],
    // A new seed shows what it asks for: the last seed's filters do not carry over.
    hiddenBuckets: [],
    hiddenClasses: [],
    hiddenPredicates: [],
    seed,
    notice: null,
  };
  return addToExploration(fresh, [...items, ...neighbors], relations);
}

/** What "My graphs" opens on (#2347): a person and what stands around them, in all their graphs. */
export interface ExplorationOpening {
  uri: string;
  graph_uris: string[];
  items: ReadIndividual[];
  relations: ReadRelation[];
  /** Something within two steps is not drawn. */
  truncated: boolean;
}

/** The canvas opened on the person: them in the middle, what surrounds them in rings. */
export function openExploration(state: ExplorationState, seed: string, opening: ExplorationOpening): ExplorationState {
  return {
    ...seedExploration(state, seed, opening.items, opening.relations),
    layout: 'radial',
    focus: opening.uri,
    notice: opening.truncated ? msg('graph.exploration.opening') : null,
  };
}

/**
 * A seed opened on one class (from Clusters) shows only that class: the other classes of the
 * canvas start filtered out. A BFO category shows itself with its neighbours. "Reset all
 * filters" brings everything back.
 */
export function seedFilters(state: ExplorationState, seed: string): ExplorationState {
  const [kind, ...rest] = seed.split(':');
  const uri = rest.join(':');
  const nodes = Object.values(state.nodes);
  if (kind === 'class') {
    const others = [...new Set(nodes.map((node) => node.classUri))].filter((item) => item !== uri);
    return { ...state, hiddenClasses: others };
  }
  return state;
}

export type ClassFilters = { hiddenBuckets: string[]; hiddenClasses: string[] };

/** A class is ticked when neither it nor its BFO category is left out. */
export function classShown(filters: ClassFilters, item: { uri: string; bucket: string }): boolean {
  return !filters.hiddenClasses.includes(item.uri) && !filters.hiddenBuckets.includes(item.bucket);
}

/**
 * Tick or untick a class. A class of a category left out brings the category back with that
 * class alone: the category's other classes stay unticked.
 */
export function toggleClassFilter<T extends ClassFilters>(filters: T, item: { uri: string; bucket: string }, classesOfBucket: string[]): T {
  if (filters.hiddenBuckets.includes(item.bucket)) {
    const others = classesOfBucket.filter((uri) => uri !== item.uri);
    return {
      ...filters,
      hiddenBuckets: filters.hiddenBuckets.filter((type) => type !== item.bucket),
      hiddenClasses: [...new Set([...filters.hiddenClasses.filter((uri) => uri !== item.uri), ...others])],
    };
  }
  const hidden = filters.hiddenClasses.includes(item.uri);
  return { ...filters, hiddenClasses: hidden ? filters.hiddenClasses.filter((uri) => uri !== item.uri) : [...filters.hiddenClasses, item.uri] };
}

/** Every filter of the canvas let go: categories, classes, relationships and hidden individuals. */
export function resetFilters(state: ExplorationState): ExplorationState {
  return { ...state, hiddenBuckets: [], hiddenClasses: [], hiddenPredicates: [], hidden: [] };
}

/** Leave an individual out of the drawing, with its relations (it stays in the state). */
export function hideIndividual(state: ExplorationState, id: string): ExplorationState {
  if (state.hidden.includes(id)) return state;
  return {
    ...state,
    hidden: [...state.hidden, id],
    pinned: state.pinned.filter((item) => item !== id),
    selected: state.selected === id ? null : state.selected,
    focus: state.focus === id ? null : state.focus,
  };
}

/** Collapse an individual: the neighbours only it brought in (not pinned, not expanded) go. */
export function collapseIndividual(state: ExplorationState, id: string): ExplorationState {
  const node = state.nodes[id];
  if (!node) return state;
  const linked = (other: string) =>
    Object.values(state.edges).filter((edge) => edge.source === other || edge.target === other).map((edge) => (edge.source === other ? edge.target : edge.source));
  const drop = new Set(
    linked(id).filter((other) => {
      const n = state.nodes[other];
      if (!n || n.expanded || state.pinned.includes(other) || other === state.focus) return false;
      return linked(other).every((peer) => peer === id);
    }),
  );
  const nodes = Object.fromEntries(Object.entries(state.nodes).filter(([key]) => !drop.has(key)));
  nodes[id] = { ...node, expanded: false };
  const edges = Object.fromEntries(Object.entries(state.edges).filter(([, edge]) => !drop.has(edge.source) && !drop.has(edge.target)));
  return { ...state, nodes, edges, selected: state.selected && drop.has(state.selected) ? id : state.selected };
}

export function togglePinned(state: ExplorationState, id: string): ExplorationState {
  return { ...state, pinned: state.pinned.includes(id) ? state.pinned.filter((item) => item !== id) : [...state.pinned, id] };
}

export function toggleIn(values: string[], value: string): string[] {
  return values.includes(value) ? values.filter((item) => item !== value) : [...values, value];
}

/** The individuals the links lead to from `start`, itself included, each with the one before it
 *  on a shortest way from there. */
export function reachedFrom(start: string, links: Array<{ source: string; target: string }>): Map<string, string | null> {
  const next = new Map<string, string[]>();
  const add = (from: string, to: string) => next.set(from, [...(next.get(from) ?? []), to]);
  for (const { source, target } of links) {
    add(source, target);
    add(target, source);
  }
  const reached = new Map<string, string | null>([[start, null]]);
  for (const id of reached.keys()) for (const other of next.get(id) ?? []) if (!reached.has(other)) reached.set(other, id);
  return reached;
}

/** A shortest way between two individuals, both included; empty when the links do not join them. */
export function wayBetween(from: string, to: string, links: Array<{ source: string; target: string }>): string[] {
  const reached = reachedFrom(from, links);
  const way: string[] = [];
  for (let id: string | null | undefined = reached.has(to) ? to : null; id; id = reached.get(id)) way.push(id);
  return way;
}

/**
 * What the canvas draws: the individuals not hidden whose BFO category is shown, and the
 * relations between them whose predicate is shown (none when relations are off). With an
 * `anchor` (the person of "My graphs"), no individual stands alone: the anchor and the relations
 * are always drawn, and an individual that a filter cuts from it goes with what is left out.
 */
export function visibleExploration(
  state: ExplorationState,
  bucketOf: (classUri: string) => BfoBucketDef,
  anchor?: string,
): { nodes: ExploreNode[]; edges: ExploreEdge[]; dense: boolean } {
  const hidden = new Set(state.hidden);
  const buckets = new Set(state.hiddenBuckets);
  const classes = new Set(state.hiddenClasses ?? []);
  let nodes = Object.values(state.nodes).filter(
    (node) =>
      node.id === anchor || (!hidden.has(node.id) && !buckets.has(bucketOf(node.classUri).type) && !classes.has(node.classUri)),
  );
  const shown = new Set(nodes.map((node) => node.id));
  const predicates = new Set(state.hiddenPredicates);
  let linked = Object.values(state.edges).filter((edge) => shown.has(edge.source) && shown.has(edge.target) && !predicates.has(edge.predicate));
  if (anchor && shown.has(anchor)) {
    const reached = reachedFrom(anchor, linked);
    nodes = nodes.filter((node) => reached.has(node.id));
    linked = linked.filter((edge) => reached.has(edge.source));
  }
  const edges = anchor || state.showRelations ? linked : [];
  return { nodes, edges, dense: edges.length > EXPLORE_BUDGET.labelledEdges };
}

/** The BFO categories, classes and predicates of the subgraph, with how many of each it holds. */
export function explorationFacets(state: ExplorationState, bucketOf: (classUri: string) => BfoBucketDef) {
  const buckets = new Map<string, { bucket: BfoBucketDef; count: number }>();
  for (const node of Object.values(state.nodes)) {
    const bucket = bucketOf(node.classUri);
    const entry = buckets.get(bucket.type) ?? { bucket, count: 0 };
    entry.count += 1;
    buckets.set(bucket.type, entry);
  }
  // Every class drawn: those of a category left out stay listed, unticked (`classShown`).
  const classes = new Map<string, { uri: string; label: string; color: string; bucket: string; count: number }>();
  for (const node of Object.values(state.nodes)) {
    const bucket = bucketOf(node.classUri);
    const entry = classes.get(node.classUri) ?? { uri: node.classUri, label: node.classLabel || localName(node.classUri), color: bucket.color, bucket: bucket.type, count: 0 };
    entry.count += 1;
    classes.set(node.classUri, entry);
  }
  const predicates = new Map<string, { predicate: string; label: string; count: number }>();
  for (const edge of Object.values(state.edges)) {
    const entry = predicates.get(edge.predicate) ?? { predicate: edge.predicate, label: edge.label, count: 0 };
    entry.count += 1;
    predicates.set(edge.predicate, entry);
  }
  return {
    buckets: [...buckets.values()].sort((a, b) => b.count - a.count),
    classes: [...classes.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label)),
    predicates: [...predicates.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label)),
  };
}

// ── Layouts ──────────────────────────────────────────────────────────────────────────

export type Point = { x: number; y: number };
export type Point3 = { x: number; y: number; z: number };

/** A stable number in [0, 1) for an id: the same graph starts from the same positions. */
export function unitHash(id: string, salt = 0): number {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < id.length; i += 1) {
    h ^= id.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % 100000) / 100000;
}

/**
 * Force-directed positions (Fruchterman-Reingold): linked individuals pull together, all
 * push apart. Deterministic for the same input; `fixed` positions are kept as they are.
 */
export function forceLayout(
  ids: string[],
  links: Array<{ source: string; target: string; weight?: number }>,
  options: { iterations?: number; spacing?: number; fixed?: Record<string, Point> } = {},
): Record<string, Point> {
  // The individuals that link to nothing shown would settle on a wide ring around the others:
  // they go in a compact grid under the linked ones instead.
  const known = new Set(ids);
  const linked = new Set<string>();
  for (const link of links)
    if (link.source !== link.target && known.has(link.source) && known.has(link.target)) {
      linked.add(link.source);
      linked.add(link.target);
    }
  const loose = ids.filter((id) => !linked.has(id) && !options.fixed?.[id]);
  if (loose.length && loose.length < ids.length) {
    const spacing = options.spacing ?? 140;
    const placed = forceLayout(ids.filter((id) => !loose.includes(id)), links, options);
    const points = Object.values(placed);
    const left = Math.min(...points.map((p) => p.x));
    const right = Math.max(...points.map((p) => p.x));
    const bottom = Math.max(...points.map((p) => p.y));
    const columns = Math.max(1, Math.min(loose.length, Math.max(Math.floor((right - left) / spacing) + 1, Math.ceil(Math.sqrt(loose.length * 2)))));
    const width = (columns - 1) * spacing;
    const start = (left + right) / 2 - width / 2;
    loose.forEach((id, i) => {
      placed[id] = { x: Math.round(start + (i % columns) * spacing), y: Math.round(bottom + spacing * (1.5 + Math.floor(i / columns))) };
    });
    return placed;
  }
  const n = ids.length;
  if (!n) return {};
  const spacing = options.spacing ?? 140;
  const area = spacing * spacing * n;
  const k = Math.sqrt(area / n);
  const side = Math.sqrt(area);
  const pos = ids.map((id) => options.fixed?.[id] ?? { x: (unitHash(id, 1) - 0.5) * side, y: (unitHash(id, 2) - 0.5) * side });
  const index = new Map(ids.map((id, i) => [id, i]));
  const edges = links
    .map((link) => [index.get(link.source), index.get(link.target), link.weight ?? 1] as const)
    .filter((edge): edge is readonly [number, number, number] => edge[0] !== undefined && edge[1] !== undefined && edge[0] !== edge[1]);
  const iterations = options.iterations ?? (n > 300 ? 60 : 160);
  let temperature = side / 8;
  const disp = ids.map(() => ({ x: 0, y: 0 }));
  for (let step = 0; step < iterations; step += 1) {
    for (const d of disp) d.x = d.y = 0;
    for (let i = 0; i < n; i += 1)
      for (let j = i + 1; j < n; j += 1) {
        let dx = pos[i].x - pos[j].x;
        let dy = pos[i].y - pos[j].y;
        let dist = Math.hypot(dx, dy);
        if (dist < 0.01) {
          dx = unitHash(ids[i], step) - 0.5;
          dy = unitHash(ids[j], step) - 0.5;
          dist = 0.01;
        }
        const force = (k * k) / dist;
        disp[i].x += (dx / dist) * force;
        disp[i].y += (dy / dist) * force;
        disp[j].x -= (dx / dist) * force;
        disp[j].y -= (dy / dist) * force;
      }
    for (const [a, b, weight] of edges) {
      const dx = pos[a].x - pos[b].x;
      const dy = pos[a].y - pos[b].y;
      const dist = Math.max(Math.hypot(dx, dy), 0.01);
      const force = ((dist * dist) / k) * Math.min(1 + Math.log1p(weight) / 4, 2);
      disp[a].x -= (dx / dist) * force;
      disp[a].y -= (dy / dist) * force;
      disp[b].x += (dx / dist) * force;
      disp[b].y += (dy / dist) * force;
    }
    for (let i = 0; i < n; i += 1) {
      if (options.fixed?.[ids[i]]) continue;
      // A pull to the centre keeps the individuals that link to nothing near the rest, packed
      // in a disc (a lone one settles where the others' push equals it), not on a far ring.
      disp[i].x -= pos[i].x * 3;
      disp[i].y -= pos[i].y * 3;
      const length = Math.max(Math.hypot(disp[i].x, disp[i].y), 0.01);
      pos[i].x += (disp[i].x / length) * Math.min(length, temperature);
      pos[i].y += (disp[i].y / length) * Math.min(length, temperature);
    }
    temperature = Math.max(temperature * 0.95, 1);
  }
  return Object.fromEntries(ids.map((id, i) => [id, { x: Math.round(pos[i].x), y: Math.round(pos[i].y) }]));
}

/**
 * Rings of hops around `center`: the centre, then its neighbours, then theirs; the
 * individuals it does not reach go on an outer ring. Each ring is spread evenly, its
 * members ordered by the ring before so linked ones sit side by side.
 */
/** A radial ring's height to its width. */
const RING_FLATTEN = 0.5;

/** A card of the canvas (180 × 48) with a margin: what two cards must keep between their centres. */
export const CARD_BOX = { width: 200, height: 66 };

/** Moves apart, a little at a time, the cards (`box`, their size plus a margin) that overlap. */
export function separateBoxes(positions: Record<string, Point>, box: { width: number; height: number }, rounds = 60): Record<string, Point> {
  const ids = Object.keys(positions);
  const pos = ids.map((id) => ({ ...positions[id] }));
  for (let round = 0; round < rounds; round += 1) {
    let moved = false;
    for (let i = 0; i < pos.length; i += 1)
      for (let j = i + 1; j < pos.length; j += 1) {
        const dx = pos[j].x - pos[i].x;
        const dy = pos[j].y - pos[i].y;
        const overlapX = box.width - Math.abs(dx);
        const overlapY = box.height - Math.abs(dy);
        if (overlapX <= 0 || overlapY <= 0) continue;
        moved = true;
        // Along the axis that frees them soonest; ties broken by the ids' order.
        if (overlapX / box.width < overlapY / box.height) {
          const push = (overlapX / 2) * (dx === 0 ? (ids[i] < ids[j] ? 1 : -1) : Math.sign(dx));
          pos[i].x -= push;
          pos[j].x += push;
        } else {
          const push = (overlapY / 2) * (dy === 0 ? (ids[i] < ids[j] ? 1 : -1) : Math.sign(dy));
          pos[i].y -= push;
          pos[j].y += push;
        }
      }
    if (!moved) break;
  }
  return Object.fromEntries(ids.map((id, i) => [id, { x: Math.round(pos[i].x), y: Math.round(pos[i].y) }]));
}

export function radialLayout(
  ids: string[],
  links: Array<{ source: string; target: string }>,
  center: string | null,
  ringGap = 220,
): Record<string, Point> {
  if (!ids.length) return {};
  const root = center && ids.includes(center) ? center : ids[0];
  const adjacent = new Map<string, string[]>(ids.map((id) => [id, []]));
  for (const link of links) {
    if (!adjacent.has(link.source) || !adjacent.has(link.target)) continue;
    adjacent.get(link.source)!.push(link.target);
    adjacent.get(link.target)!.push(link.source);
  }
  const depth = new Map<string, number>([[root, 0]]);
  const rings: string[][] = [[root]];
  for (let r = 0; rings[r]?.length; r += 1) {
    const next: string[] = [];
    for (const id of rings[r])
      for (const other of [...adjacent.get(id)!].sort())
        if (!depth.has(other)) {
          depth.set(other, r + 1);
          next.push(other);
        }
    if (next.length) rings.push(next);
  }
  const unreached = ids.filter((id) => !depth.has(id)).sort();
  if (unreached.length) rings.push(unreached);
  const out: Record<string, Point> = { [root]: { x: 0, y: 0 } };
  let last = 0;
  rings.forEach((ring, r) => {
    if (r === 0) return;
    // Wide rings get more room so their cards do not overlap. Cards are wide and low: the
    // rings are ellipses, flatter than wide, so the canvas is not mostly empty height.
    // Each ring goes around the one before, however many cards that one holds.
    const radius = Math.max(last + ringGap, (ring.length * 190) / (2 * Math.PI));
    const height = Math.max(radius * RING_FLATTEN, (ring.length * 70) / (2 * Math.PI));
    last = radius;
    ring.forEach((id, i) => {
      const angle = (2 * Math.PI * i) / ring.length - Math.PI / 2;
      out[id] = { x: Math.round(Math.cos(angle) * radius), y: Math.round(Math.sin(angle) * height) };
    });
  });
  return out;
}

// ── Overview: composition and universe ──────────────────────────────────────────────

export interface ClassLink {
  source: string;
  target: string;
  count: number;
}
export interface RelationType {
  uri: string;
  label: string;
  count: number;
}

/** Individuals per BFO category, from the classes' counts (an individual of several classes counts in each). */
export function bucketDistribution(classes: ExplorerClass[], bucketOf: (classUri: string) => BfoBucketDef) {
  const found = new Map<string, { bucket: BfoBucketDef; count: number; classes: number }>();
  for (const item of classes) {
    if (!item.count) continue;
    const bucket = bucketOf(item.uri);
    const entry = found.get(bucket.type) ?? { bucket, count: 0, classes: 0 };
    entry.count += item.count;
    entry.classes += 1;
    found.set(bucket.type, entry);
  }
  const order = BFO_BUCKET_DEFS.map((def) => def.type);
  return [...found.values()].sort((a, b) => b.count - a.count || order.indexOf(a.bucket.type) - order.indexOf(b.bucket.type));
}

export interface UniverseNode {
  id: string;
  label: string;
  count: number;
  bucket: BfoBucketDef;
  /** Its radius in scene units: the cube root of its individuals, so volume follows the count. */
  radius: number;
}
export interface UniverseLink {
  source: string;
  target: string;
  count: number;
  /** In scene units, from the log of the relations it aggregates. */
  width: number;
}

/**
 * The knowledge universe of a graph: one super-node per class (its individuals), the
 * heaviest `budget` of them, and the aggregated relations between those classes (the
 * read model's class links; a class's links to itself are left out of the drawing).
 */
/** How much a universe of `classes` grows its small spheres and its links. */
export const universeScale = (classes: number) => Math.max(1, Math.cbrt(classes / 30));

export function universeModel(
  classes: ExplorerClass[],
  links: ClassLink[] | null | undefined,
  bucketOf: (classUri: string) => BfoBucketDef,
  labels: Map<string, string>,
  budget = 300,
): { nodes: UniverseNode[]; links: UniverseLink[]; leftOut: number } {
  const counted = classes.filter((item) => item.count > 0).sort((a, b) => b.count - a.count || a.uri.localeCompare(b.uri));
  const kept = counted.slice(0, budget);
  const ids = new Set(kept.map((item) => item.uri));
  const pairs = new Map<string, UniverseLink>();
  for (const link of links ?? []) {
    if (!ids.has(link.source) || !ids.has(link.target) || link.source === link.target) continue;
    const [a, b] = link.source < link.target ? [link.source, link.target] : [link.target, link.source];
    const key = `${a}|${b}`;
    const entry = pairs.get(key) ?? { source: a, target: b, count: 0, width: 0 };
    entry.count += link.count;
    pairs.set(key, entry);
  }
  // Sizes relative to the largest class: a graph of millions draws like a graph of dozens.
  const heaviest = kept[0]?.count ?? 1;
  // Many classes spread the drawing out: the small spheres and the links grow with it, so
  // each still shows once the camera frames them all (x1 up to 30 classes, x2 at 240).
  const scale = universeScale(kept.length);
  return {
    nodes: kept.map((item) => ({
      id: item.uri,
      label: labels.get(item.uri) || item.label || localName(item.uri),
      count: item.count,
      bucket: bucketOf(item.uri),
      radius: Math.round((3 * scale + Math.cbrt(item.count / heaviest) * 11) * 10) / 10,
    })),
    links: [...pairs.values()].map((link) => ({ ...link, width: Math.round((0.25 + Math.log10(1 + link.count) * 0.35) * scale * 100) / 100 })),
    leftOut: counted.length - kept.length,
  };
}

/** 3D force positions for the universe: the 2D algorithm with a third axis. */
/**
 * `gravity` pulls each sphere to the centre: weak for a few linked classes, stronger for many
 * individuals with few links, which would else spread far apart and shrink to dots on screen.
 */
/** Classes linked to none of the main group's are pushed far out by it, and the camera,
 *  framing them all, shrinks the main group to a dot: each smaller group (a class alone, or
 *  a few linked together) is moved in, to just outside the main group, on its own side. */
export function packComponents(pos: Point3[], radii: number[], links: Array<[number, number]>, spacing: number): void {
  const parent = pos.map((_, i) => i);
  const find = (i: number): number => (parent[i] === i ? i : (parent[i] = find(parent[i])));
  for (const [a, b] of links) parent[find(a)] = find(b);
  const groups = new Map<number, number[]>();
  pos.forEach((_, i) => groups.set(find(i), [...(groups.get(find(i)) ?? []), i]));
  const components = [...groups.values()].sort((a, b) => b.length - a.length);
  if (components.length < 2) return;
  const centreOf = (members: number[]): Point3 => ({
    x: members.reduce((s, i) => s + pos[i].x, 0) / members.length,
    y: members.reduce((s, i) => s + pos[i].y, 0) / members.length,
    z: members.reduce((s, i) => s + pos[i].z, 0) / members.length,
  });
  const reachOf = (members: number[], c: Point3) =>
    Math.max(...members.map((i) => Math.hypot(pos[i].x - c.x, pos[i].y - c.y, pos[i].z - c.z) + radii[i]));
  const main = components[0];
  const centre = centreOf(main);
  const reach = reachOf(main, centre);
  components.slice(1).forEach((members, order) => {
    const c = centreOf(members);
    let dx = c.x - centre.x;
    let dy = c.y - centre.y;
    let dz = c.z - centre.z;
    let dist = Math.hypot(dx, dy, dz);
    if (dist < 1e-6) {
      // Right on the centre: a side of its own, by its rank.
      const angle = order * 2.399963;
      [dx, dy, dz, dist] = [Math.cos(angle), Math.sin(angle), 0, 1];
    }
    const wanted = reach + reachOf(members, c) + spacing / 2;
    if (dist <= wanted) return;
    const shift = wanted / dist - 1;
    for (const i of members) {
      pos[i].x += dx * shift;
      pos[i].y += dy * shift;
      pos[i].z += dz * shift;
    }
  });
}

export function forceLayout3d(nodes: UniverseNode[], links: UniverseLink[], iterations = 140, spacing = 60, gravity = 0.05): Record<string, Point3> {
  const n = nodes.length;
  if (!n) return {};
  const k = spacing;
  const side = k * Math.cbrt(n) * 2;
  const pos = nodes.map((node) => ({ x: (unitHash(node.id, 1) - 0.5) * side, y: (unitHash(node.id, 2) - 0.5) * side, z: (unitHash(node.id, 3) - 0.5) * side }));
  const index = new Map(nodes.map((node, i) => [node.id, i]));
  let temperature = side / 6;
  for (let step = 0; step < iterations; step += 1) {
    const disp = nodes.map(() => ({ x: 0, y: 0, z: 0 }));
    for (let i = 0; i < n; i += 1)
      for (let j = i + 1; j < n; j += 1) {
        const dx = pos[i].x - pos[j].x;
        const dy = pos[i].y - pos[j].y;
        const dz = pos[i].z - pos[j].z;
        const dist = Math.max(Math.hypot(dx, dy, dz), 0.1);
        const force = ((k + nodes[i].radius + nodes[j].radius) ** 2) / dist / 2;
        disp[i].x += (dx / dist) * force;
        disp[i].y += (dy / dist) * force;
        disp[i].z += (dz / dist) * force;
        disp[j].x -= (dx / dist) * force;
        disp[j].y -= (dy / dist) * force;
        disp[j].z -= (dz / dist) * force;
      }
    for (const link of links) {
      const a = index.get(link.source);
      const b = index.get(link.target);
      if (a === undefined || b === undefined) continue;
      const dx = pos[a].x - pos[b].x;
      const dy = pos[a].y - pos[b].y;
      const dz = pos[a].z - pos[b].z;
      const dist = Math.max(Math.hypot(dx, dy, dz), 0.1);
      const force = ((dist * dist) / k) * (1 + link.width);
      disp[a].x -= (dx / dist) * force;
      disp[a].y -= (dy / dist) * force;
      disp[a].z -= (dz / dist) * force;
      disp[b].x += (dx / dist) * force;
      disp[b].y += (dy / dist) * force;
      disp[b].z += (dz / dist) * force;
    }
    for (let i = 0; i < n; i += 1) {
      disp[i].x -= pos[i].x * gravity;
      disp[i].y -= pos[i].y * gravity;
      disp[i].z -= pos[i].z * gravity;
      const length = Math.max(Math.hypot(disp[i].x, disp[i].y, disp[i].z), 0.01);
      const move = Math.min(length, temperature);
      pos[i].x += (disp[i].x / length) * move;
      pos[i].y += (disp[i].y / length) * move;
      pos[i].z += (disp[i].z / length) * move;
    }
    temperature = Math.max(temperature * 0.95, 0.5);
  }
  packComponents(pos, nodes.map((node) => node.radius), links.flatMap((link) => {
    const a = index.get(link.source);
    const b = index.get(link.target);
    return a === undefined || b === undefined ? [] : [[a, b] as [number, number]];
  }), spacing);
  // Seen from the front: depth flattened, and no sphere covering another on the screen.
  for (const p of pos) p.z *= 0.45;
  separateSpheres(pos, nodes.map((node) => node.radius), Math.min(14, spacing / 4), 60, true);
  return Object.fromEntries(nodes.map((node, i) => [node.id, pos[i]]));
}

/**
 * Push overlapping spheres apart until none hides another (`gap` between surfaces); `planar`
 * measures them from the front (x, y), so none covers another on the screen.
 */
export function separateSpheres(pos: Point3[], radii: number[], gap = 4, passes = 40, planar = false): void {
  const n = pos.length;
  for (let pass = 0; pass < passes; pass += 1) {
    let moved = false;
    for (let i = 0; i < n; i += 1)
      for (let j = i + 1; j < n; j += 1) {
        let dx = pos[j].x - pos[i].x;
        let dy = pos[j].y - pos[i].y;
        let dz = planar ? 0 : pos[j].z - pos[i].z;
        let dist = Math.hypot(dx, dy, dz);
        const need = radii[i] + radii[j] + gap;
        if (dist >= need) continue;
        if (dist < 0.01) {
          // Same place: part them along a direction of their own.
          dx = unitHash(String(i), j) - 0.5;
          dy = unitHash(String(j), i) - 0.5;
          dz = planar ? 0 : 0.1;
          dist = Math.hypot(dx, dy, dz);
          dx /= dist;
          dy /= dist;
          dz /= dist;
          dist = 0.01;
        } else {
          dx /= dist;
          dy /= dist;
          dz /= dist;
        }
        const push = (need - dist) / 2;
        pos[i].x -= dx * push;
        pos[i].y -= dy * push;
        pos[i].z -= dz * push;
        pos[j].x += dx * push;
        pos[j].y += dy * push;
        pos[j].z += dz * push;
        moved = true;
      }
    if (!moved) return;
  }
}

/**
 * Where the camera looks and how far the view reaches: the centre of the spheres, the
 * distance holding 90% of them, and how far they all reach across and up (a view is wider
 * than high, so the two bind apart).
 */
export function universeFrame(
  nodes: UniverseNode[],
  positions: Record<string, Point3>,
): { centre: Point3; reach: number; across: number; up: number; depth: number } {
  if (!nodes.length) return { centre: { x: 0, y: 0, z: 0 }, reach: 10, across: 10, up: 10, depth: 0 };
  // The middle of the box the spheres fill, not their mean: a crowded side would pull the mean
  // off and leave the drawing off centre on screen.
  const middle = (axis: 'x' | 'y' | 'z') => {
    const low = Math.min(...nodes.map((node) => positions[node.id][axis] - node.radius));
    const high = Math.max(...nodes.map((node) => positions[node.id][axis] + node.radius));
    return (low + high) / 2;
  };
  const centre = { x: middle('x'), y: middle('y'), z: middle('z') };
  const reaches = nodes
    .map((node) => {
      const p = positions[node.id];
      return Math.hypot(p.x - centre.x, p.y - centre.y, p.z - centre.z) + node.radius;
    })
    .sort((a, b) => a - b);
  const reach = reaches[Math.min(reaches.length - 1, Math.floor(reaches.length * 0.9))];
  // Across and up hold every class: the layout keeps them together, so none is far out.
  const across = Math.max(...nodes.map((node) => Math.abs(positions[node.id].x - centre.x) + node.radius));
  const up = Math.max(...nodes.map((node) => Math.abs(positions[node.id].y - centre.y) + node.radius));
  // How far the nearest sphere stands out toward the camera: seen closer, it is drawn further out.
  const depth = Math.max(...nodes.map((node) => positions[node.id].z - centre.z + node.radius));
  return { centre, reach: Math.max(reach, 12), across: Math.max(across, 12), up: Math.max(up, 12), depth: Math.max(depth, 0) };
}

// ── Clusters ─────────────────────────────────────────────────────────────────────────

export type ClusterGrouping = 'bucket' | 'class';
export interface Cluster {
  id: string;
  label: string;
  count: number;
  color: string;
  border: string;
  /** The classes it gathers, heaviest first. */
  classes: Array<{ uri: string; label: string; count: number }>;
  /** Relations between two of its classes (or a class and itself). */
  internal: number;
  /** Relations to the other clusters. */
  external: number;
}
export interface ClusterLink {
  source: string;
  target: string;
  count: number;
}

/**
 * Deterministic clusters of a graph (#2026): its classes grouped by BFO category, or one
 * cluster per class (within one category when `within` names it), with the read model's
 * class links summed between clusters. Every cluster is a real group of individuals.
 */
export function clusterGraph(
  classes: ExplorerClass[],
  links: ClassLink[] | null | undefined,
  bucketOf: (classUri: string) => BfoBucketDef,
  labels: Map<string, string>,
  grouping: ClusterGrouping,
  /** A category's name as the page shows it: `bfoBucketName(bucket, text)`. */
  bucketName: (bucket: BfoBucketDef) => string,
  within: string | null = null,
): { clusters: Cluster[]; links: ClusterLink[] } {
  const clusterOf = new Map<string, string>();
  const clusters = new Map<string, Cluster>();
  for (const item of classes) {
    if (!item.count) continue;
    const bucket = bucketOf(item.uri);
    if (within && bucket.type !== within) continue;
    const id = grouping === 'bucket' ? bucket.type : item.uri;
    const label = labels.get(item.uri) || item.label || localName(item.uri);
    clusterOf.set(item.uri, id);
    const entry =
      clusters.get(id) ??
      {
        id,
        label: grouping === 'bucket' ? bucketName(bucket) : label,
        count: 0,
        color: bucket.color,
        border: bucket.border,
        classes: [],
        internal: 0,
        external: 0,
      };
    entry.count += item.count;
    entry.classes.push({ uri: item.uri, label, count: item.count });
    clusters.set(id, entry);
  }
  const pairs = new Map<string, ClusterLink>();
  for (const link of links ?? []) {
    const a = clusterOf.get(link.source);
    const b = clusterOf.get(link.target);
    if (!a || !b) continue;
    if (a === b) {
      clusters.get(a)!.internal += link.count;
      continue;
    }
    clusters.get(a)!.external += link.count;
    clusters.get(b)!.external += link.count;
    const [x, y] = a < b ? [a, b] : [b, a];
    const key = `${x}|${y}`;
    const entry = pairs.get(key) ?? { source: x, target: y, count: 0 };
    entry.count += link.count;
    pairs.set(key, entry);
  }
  for (const cluster of clusters.values()) cluster.classes.sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
  return {
    clusters: [...clusters.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label)),
    links: [...pairs.values()].sort((a, b) => b.count - a.count),
  };
}

export const bucketByType = (type: string): BfoBucketDef => BFO_BUCKET_BY_TYPE[type] ?? BFO_BUCKET_BY_TYPE.Unknown;

// ── Shared state across modes and pages ──────────────────────────────────────────────

const STORAGE = 'nexus.graph.exploration.v1';

/** The exploration of a graph, as the person left it (this browser tab only). */
export function loadExploration(key: string, graphUri: string): ExplorationState {
  if (typeof window === 'undefined') return emptyExploration(graphUri);
  try {
    const raw = window.sessionStorage.getItem(`${STORAGE}:${key}`);
    if (!raw) return emptyExploration(graphUri);
    const saved = JSON.parse(raw) as Partial<ExplorationState>;
    return saved.graphUri === graphUri ? { ...emptyExploration(graphUri), ...saved, notice: null } : emptyExploration(graphUri);
  } catch {
    return emptyExploration(graphUri);
  }
}

export function saveExploration(key: string, state: ExplorationState): void {
  if (typeof window === 'undefined') return;
  try {
    window.sessionStorage.setItem(`${STORAGE}:${key}`, JSON.stringify(state));
  } catch {
    // A full session storage only loses the way back, never the canvas.
  }
}

/** A label on screen: its centre and size, in pixels. */
export interface LabelBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** Which labels show, in their order (the heaviest first): each one that overlaps none
 *  shown before it, with a gap of `gap` pixels; null (behind the camera) never shows. */
export function declutterLabels(boxes: Array<LabelBox | null>, gap = 2): boolean[] {
  const shown: LabelBox[] = [];
  return boxes.map((box) => {
    if (!box) return false;
    const clear = shown.every(
      (other) =>
        Math.abs(box.x - other.x) * 2 >= box.width + other.width + gap * 2 ||
        Math.abs(box.y - other.y) * 2 >= box.height + other.height + gap * 2,
    );
    if (clear) shown.push(box);
    return clear;
  });
}
