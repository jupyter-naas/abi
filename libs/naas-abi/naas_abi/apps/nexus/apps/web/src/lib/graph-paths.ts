/**
 * Network › Paths (#2027): what the screen asks of the server's bounded path search, and how
 * it draws the answer. A path is a chain of asserted triples, never a cause.
 */
import { CARD_BOX, separateBoxes, type Point, type ReadIndividual, type ReadRelation } from './graph-exploration';

export type PathDirection = 'any' | 'out' | 'in';
export const PATH_DIRECTIONS: PathDirection[] = ['any', 'out', 'in'];
export const PATH_DEPTHS = [1, 2, 3, 4, 5];
/** An individual with more links than this is a hub: not crossed unless asked. */
export const HUB_LIMIT = 200;

export interface PathsOptions {
  source: ReadIndividual | null;
  target: ReadIndividual | null;
  depth: number;
  direction: PathDirection;
  skipHubs: boolean;
  /** Relationships: every one but these, or (once all were deselected) only these. */
  relations: { only: boolean; uris: string[] };
}
/** The options on screen, and those of the search the paths shown come from. */
export interface PathsQuery {
  draft: PathsOptions;
  asked: PathsOptions | null;
}

export interface FoundPath {
  nodes: string[];
  /** The triples between each individual and the next. */
  hops: ReadRelation[][];
}
export type PathLimit = 'paths' | 'neighbors' | 'links' | 'timeout';
export interface PathsAnswer {
  paths: FoundPath[];
  individuals: ReadIndividual[];
  hubs: ReadIndividual[];
  hub_count: number;
  limits: PathLimit[];
}

export const emptyPathsOptions = (source: ReadIndividual | null = null): PathsOptions => ({
  source,
  target: null,
  depth: 3,
  direction: 'any',
  skipHubs: true,
  relations: { only: false, uris: [] },
});

export const relationTaken = ({ relations }: PathsOptions, uri: string) => relations.uris.includes(uri) === relations.only;

/** Whether the options make a search: two different ends, and a relationship to follow. */
export function canSearch(options: PathsOptions): boolean {
  return !!options.source && !!options.target && options.source.uri !== options.target.uri && !(options.relations.only && !options.relations.uris.length);
}

export function pathsBody(options: PathsOptions): Record<string, unknown> {
  const { only, uris } = options.relations;
  return {
    source_uri: options.source?.uri,
    target_uri: options.target?.uri,
    max_depth: options.depth,
    direction: options.direction,
    predicates: only ? uris : [],
    excluded_predicates: only ? [] : uris,
    hub_limit: options.skipHubs ? HUB_LIMIT : 0,
  };
}

export interface PathEdge {
  id: string;
  source: string;
  target: string;
  label: string;
  /** False when triples go both ways between the two individuals. */
  directed: boolean;
}

/** One edge per linked pair, whatever the triples between them: named after the first, with how
 *  many more there are (the list names them all; side by side, long labels would overlap). */
export function pathEdges(paths: FoundPath[]): PathEdge[] {
  const edges = new Map<string, PathEdge & { labels: Set<string> }>();
  for (const triple of paths.flatMap((path) => path.hops.flat())) {
    const id = [triple.source, triple.target].sort().join('|');
    const edge = edges.get(id) ?? { id, source: triple.source, target: triple.target, label: '', directed: true, labels: new Set<string>() };
    edge.labels.add(triple.label || triple.predicate);
    if (edge.source !== triple.source) edge.directed = false;
    edges.set(id, edge);
  }
  return [...edges.values()].map(({ labels, ...edge }) => ({ ...edge, label: labels.size > 1 ? `${[...labels][0]} +${labels.size - 1}` : [...labels][0] }));
}

/** Room between two cards along a path (their relation is named there), and between two paths. */
const ACROSS = { hop: 300, row: 96 };
const DOWN = { hop: 120, row: 210 };

/**
 * The source at one end, the target at the other, each path along its own row: from top to
 * bottom as the list reads, or from left to right when many paths would be too wide.
 */
export function pathLayout(paths: FoundPath[]): Record<string, Point> {
  if (!paths.length) return {};
  const longest = Math.max(...paths.map((path) => path.nodes.length - 1));
  const seen = new Map<string, { along: number; row: number; count: number }>();
  paths.forEach((path, row) =>
    path.nodes.forEach((id, index) => {
      const at = seen.get(id) ?? { along: 0, row: 0, count: 0 };
      seen.set(id, { along: at.along + index / (path.nodes.length - 1), row: at.row + row, count: at.count + 1 });
    }),
  );
  const place = (room: { hop: number; row: number }, at: (along: number, row: number) => Point) =>
    separateBoxes(Object.fromEntries([...seen].map(([id, { along, row, count }]) => [id, at((along / count) * longest * room.hop, (row / count) * room.row)])), CARD_BOX);
  const extent = (positions: Record<string, Point>) => {
    const points = Object.values(positions);
    const span = (values: number[]) => Math.max(...values) - Math.min(...values);
    return Math.max(span(points.map((point) => point.x)) + CARD_BOX.width, span(points.map((point) => point.y)) + CARD_BOX.height);
  };
  const down = place(DOWN, (along, row) => ({ x: row, y: along }));
  const across = place(ACROSS, (along, row) => ({ x: along, y: row }));
  return extent(down) <= extent(across) ? down : across;
}
