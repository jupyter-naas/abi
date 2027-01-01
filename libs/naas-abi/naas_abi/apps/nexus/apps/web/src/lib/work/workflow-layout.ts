/**
 * Where the workflow editor draws the graph. The stages stand four in a row, as a line that turns:
 * the first row from left to right, the second from right to left. So the stage after the last of a
 * row is below it, and a workflow of 15 stages takes four rows.
 *
 * A link goes straight to the next stage (beside it, or below at the end of a row). Each other link
 * runs between the rows, in a lane of its own, and at the sides to go past a row: never through a
 * stage. The links that go back to one stage share their lane and its arrow (a trunk): each has only
 * its own way to the lane.
 */
import type { WorkflowColumn, WorkflowEdge } from './types';
import type { WorkflowGraph } from './workflow-graph';

export const PER_ROW = 4;
export const NODE_WIDTH = 164;
export const NODE_HEIGHT = 92;
export const GAP = 72;
export const PITCH = NODE_WIDTH + GAP;
/** Between two lanes: a label fits. */
const LANE = 26;
/** Between a row and its first lane. */
const LANE_MARGIN = 23;
/** Between two rows with no lane. */
const ROW_GAP = 46;
const SIDE = 18;
const SIDE_LANE = 12;
/** Where the line to the stage below leaves a stage, as a part of its width; the lanes' ends keep off it. */
const TURN = 0.76;
const PORTS = { from: 0.14, to: 0.6 };
const PORTS_ALONE = { from: 0.18, to: 0.82 };
/** A line from above and one from below never stand on the same point. */
const SIDE_SHIFT = 5;

export interface Point {
  x: number;
  y: number;
}
export interface Box {
  left: number;
  right: number;
  top: number;
  bottom: number;
}
export type LabelPlace = 'on' | 'above' | 'beside';
export interface LinkLabel extends Point {
  place: LabelPlace;
}
export interface LinkLine {
  from: string;
  to: string;
  backward: boolean;
  /** The whole line, from its stage to the other. */
  points: Point[];
  /** What only this link draws: all of it, or its way to the lane it shares. */
  own: Point[];
  /** Where its words stand. */
  label: LinkLabel;
  /** The stage whose trunk it joins; null: it is alone. */
  trunk: string | null;
}
/** What the links that go back to one stage share: their lane, and the arrow into the stage. */
export interface Trunk {
  to: string;
  links: { from: string; to: string }[];
  /** Lines to draw one time; the last one ends at the stage. */
  lines: Point[][];
  label: LinkLabel;
}
export interface GraphLayout {
  stages: Map<string, Box>;
  links: LinkLine[];
  trunks: Trunk[];
  bounds: Box;
}

export const linkKey = (edge: { from: string; to: string }) => `${edge.from}->${edge.to}`;

/** The row and the place in it (from the left) of the stage at `index`. */
export function cellOf(index: number): { row: number; place: number } {
  const row = Math.floor(index / PER_ROW);
  const along = index % PER_ROW;
  return { row, place: row % 2 ? PER_ROW - 1 - along : along };
}

const indexOfCell = (row: number, place: number) => row * PER_ROW + (row % 2 ? PER_ROW - 1 - place : place);

type Edges = Pick<WorkflowEdge, 'from' | 'to'>;
type Side = 'top' | 'bottom';

/** A link that runs in lanes: where it leaves, the corridors it runs in (`c` is above row `c`), where it arrives. */
interface Route {
  edge: Edges;
  from: number;
  to: number;
  backward: boolean;
  group: string;
  exit: { side: Side; corridor: number };
  entry: { side: Side; corridor: number };
}

function routeOf(edge: Edges, from: number, to: number): Route {
  const source = cellOf(from).row;
  const target = cellOf(to).row;
  const backward = to < from;
  // Back: into the stage from below. On: into the stage from above.
  return backward
    ? {
        edge, from, to, backward,
        group: `back:${to}`,
        exit: source === target ? { side: 'bottom', corridor: source + 1 } : { side: 'top', corridor: source },
        entry: { side: 'bottom', corridor: target + 1 },
      }
    : {
        edge, from, to, backward,
        group: `on:${from}:${to}`,
        exit: source === target ? { side: 'top', corridor: source } : { side: 'bottom', corridor: source + 1 },
        entry: { side: 'top', corridor: target },
      };
}

const middleOf = (index: number) => cellOf(index).place * PITCH + NODE_WIDTH / 2;

/** The whole graph, placed. */
export function layoutOf(graph: Pick<WorkflowGraph, 'columns'> & { edges: readonly Edges[] }): GraphLayout {
  const index = new Map(graph.columns.map((column, at) => [column.id, at]));
  const edges = graph.edges.filter((edge) => index.has(edge.from) && index.has(edge.to) && edge.from !== edge.to);
  const rows = Math.max(1, Math.ceil(graph.columns.length / PER_ROW));
  const direct = edges.filter((edge) => index.get(edge.to)! === index.get(edge.from)! + 1);
  const routes = edges.filter((edge) => !direct.includes(edge)).map((edge) => routeOf(edge, index.get(edge.from)!, index.get(edge.to)!));

  // -- the lanes: one for each group in each corridor it runs in, the shortest nearest the stages
  const reach = new Map<string, number>();
  for (const route of routes) reach.set(route.group, Math.max(reach.get(route.group) ?? 0, Math.abs(route.to - route.from)));
  const lanes: string[][] = Array.from({ length: rows + 1 }, () => []);
  for (const route of routes) {
    for (const { corridor } of [route.exit, route.entry]) if (!lanes[corridor].includes(route.group)) lanes[corridor].push(route.group);
  }
  lanes.forEach((groups, corridor) =>
    groups.sort((a, b) => (corridor === 0 ? -1 : 1) * (reach.get(a)! - reach.get(b)!) || a.localeCompare(b)),
  );
  const corridorHeight = (corridor: number) => {
    const count = lanes[corridor].length;
    if (count > 0) return 2 * LANE_MARGIN + (count - 1) * LANE;
    return corridor === 0 || corridor === rows ? 0 : ROW_GAP;
  };
  const rowTop: number[] = [];
  const corridorTop: number[] = [];
  let y = -corridorHeight(0);
  for (let row = 0; row <= rows; row++) {
    corridorTop[row] = y;
    y += corridorHeight(row);
    rowTop[row] = y;
    y += NODE_HEIGHT;
  }
  const laneY = (corridor: number, group: string) => corridorTop[corridor] + LANE_MARGIN + lanes[corridor].indexOf(group) * LANE;

  const stages = new Map<string, Box>();
  graph.columns.forEach((column, at) => {
    const { row, place } = cellOf(at);
    stages.set(column.id, { left: place * PITCH, right: place * PITCH + NODE_WIDTH, top: rowTop[row], bottom: rowTop[row] + NODE_HEIGHT });
  });

  // -- the sides: a lane for each group that goes past a row
  const width = Math.min(graph.columns.length, PER_ROW) * PITCH - GAP;
  const sides = { left: [] as string[], right: [] as string[] };
  const sideOf = (route: Route): 'left' | 'right' => (middleOf(route.to) < width / 2 ? 'left' : 'right');
  for (const route of routes) {
    if (route.exit.corridor !== route.entry.corridor && !sides[sideOf(route)].includes(route.group)) sides[sideOf(route)].push(route.group);
  }
  const sideX = (route: Route) => {
    const side = sideOf(route);
    const offset = SIDE + sides[side].indexOf(route.group) * SIDE_LANE;
    return side === 'left' ? -offset : width + offset;
  };

  // -- the ends: where each line leaves or enters a stage, spread over its width toward where it goes
  const turnsAt = (at: number, side: Side) =>
    direct.some((edge) => {
      const from = index.get(edge.from)!;
      const down = cellOf(from).row !== cellOf(from + 1).row;
      return down && ((side === 'bottom' && from === at) || (side === 'top' && from + 1 === at));
    });
  const ends = new Map<string, Map<string, number>>();
  const note = (at: number, side: Side, name: string, toward: number) => {
    const key = `${at}:${side}`;
    const here = ends.get(key) ?? new Map<string, number>();
    here.set(name, toward);
    ends.set(key, here);
  };
  const outName = (route: Route) => `out:${route.to}`;
  const inName = (route: Route) => `in:${route.group}`;
  for (const route of routes) {
    const past = route.exit.corridor !== route.entry.corridor;
    note(route.from, route.exit.side, outName(route), past ? sideX(route) : middleOf(route.to));
    note(route.to, route.entry.side, inName(route), past ? sideX(route) : middleOf(route.from));
  }
  const endX = (at: number, side: Side, name: string) => {
    const here = [...ends.get(`${at}:${side}`)!].sort(([a, x], [b, z]) => x - z || a.localeCompare(b));
    const range = turnsAt(at, side) ? PORTS : PORTS_ALONE;
    const part = range.from + ((range.to - range.from) * (here.findIndex(([other]) => other === name) + 1)) / (here.length + 1);
    return cellOf(at).place * PITCH + Math.round(part * NODE_WIDTH) + (side === 'top' ? SIDE_SHIFT : 0);
  };
  const edgeY = (at: number, side: Side) => rowTop[cellOf(at).row] + (side === 'bottom' ? NODE_HEIGHT : 0);

  const links = new Map<string, LinkLine>();
  for (const edge of direct) {
    const at = index.get(edge.from)!;
    const a = stages.get(edge.from)!;
    const b = stages.get(edge.to)!;
    let points: Point[];
    let label: LinkLabel;
    if (cellOf(at).row === cellOf(at + 1).row) {
      const middle = a.top + NODE_HEIGHT / 2;
      const right = b.left > a.left;
      points = [{ x: right ? a.right : a.left, y: middle }, { x: right ? b.left : b.right, y: middle }];
      label = { x: (points[0].x + points[1].x) / 2, y: middle, place: 'above' };
    } else {
      const x = a.left + Math.round(NODE_WIDTH * TURN);
      points = [{ x, y: a.bottom }, { x, y: b.top }];
      label = { x, y: a.bottom + 13, place: 'beside' };
    }
    links.set(linkKey(edge), { from: edge.from, to: edge.to, backward: false, points, own: points, label, trunk: null });
  }

  const groups = new Map<string, Route[]>();
  for (const route of routes) groups.set(route.group, [...(groups.get(route.group) ?? []), route]);
  const trunks: Trunk[] = [];
  for (const [group, members] of groups) {
    const shared = members.length > 1;
    const to = members[0].edge.to;
    const inX = endX(members[0].to, members[0].entry.side, inName(members[0]));
    const last = laneY(members[0].entry.corridor, group);
    const end = { x: inX, y: edgeY(members[0].to, members[0].entry.side) };
    const ways = members.map((route) => {
      const x = endX(route.from, route.exit.side, outName(route));
      const first = laneY(route.exit.corridor, group);
      const past = route.exit.corridor !== route.entry.corridor;
      const middle = past ? [{ x: sideX(route), y: first }, { x: sideX(route), y: last }] : [];
      return [{ x, y: edgeY(route.from, route.exit.side) }, { x, y: first }, ...middle, { x: inX, y: last }, end];
    });
    // Its lane, where the lines come together: the words stand in the middle of it.
    const along = ways.map((points) => points[points.length - 3].x);
    const labelAt = (xs: number[]): LinkLabel => ({ x: (Math.min(inX, ...xs) + Math.max(inX, ...xs)) / 2, y: last, place: 'on' });
    members.forEach((route, n) => {
      links.set(linkKey(route.edge), {
        from: route.edge.from,
        to,
        backward: route.backward,
        points: ways[n],
        own: shared ? ways[n].slice(0, 2) : ways[n],
        label: labelAt([along[n]]),
        trunk: shared ? to : null,
      });
    });
    if (shared) {
      trunks.push({
        to,
        links: members.map(({ edge }) => ({ from: edge.from, to: edge.to })),
        lines: [...joined(ways.map((points) => points.slice(1, -1))), [{ x: inX, y: last }, end]],
        label: labelAt(along),
      });
    }
  }

  const ordered = edges.map((edge) => links.get(linkKey(edge))!);
  const all = ordered.flatMap((line) => line.points);
  const bounds = {
    left: Math.min(0, ...all.map((p) => p.x)),
    right: Math.max(width, ...all.map((p) => p.x)),
    top: corridorTop[0],
    bottom: rowTop[rows - 1] + NODE_HEIGHT + corridorHeight(rows),
  };
  return { stages, links: ordered, trunks, bounds };
}

/** Lines that run over each other, as pieces with no piece twice. */
function joined(lines: Point[][]): Point[][] {
  const pieces = new Map<string, [number, number][]>();
  for (const line of lines) {
    for (let n = 1; n < line.length; n++) {
      const [a, b] = [line[n - 1], line[n]];
      const flat = a.y === b.y;
      const key = flat ? `y${a.y}` : `x${a.x}`;
      const span: [number, number] = flat ? [Math.min(a.x, b.x), Math.max(a.x, b.x)] : [Math.min(a.y, b.y), Math.max(a.y, b.y)];
      if (span[0] !== span[1]) pieces.set(key, [...(pieces.get(key) ?? []), span]);
    }
  }
  return [...pieces].flatMap(([key, spans]) => {
    const at = Number(key.slice(1));
    const merged: [number, number][] = [];
    for (const span of spans.sort((a, b) => a[0] - b[0])) {
      const before = merged[merged.length - 1];
      if (before && span[0] <= before[1]) before[1] = Math.max(before[1], span[1]);
      else merged.push([...span]);
    }
    return merged.map(([from, to]) => (key[0] === 'y' ? [{ x: from, y: at }, { x: to, y: at }] : [{ x: at, y: from }, { x: at, y: to }]));
  });
}

/** An SVG path of straight lines. */
export const pathOf = (points: readonly Point[]): string => points.map(({ x, y }, n) => `${n ? 'L' : 'M'} ${x} ${y}`).join(' ');

const READABLE = 0.75;
const MARGIN = 32;

/**
 * The first view of a canvas `width` by `height`: all of the graph when it fits at a size that is
 * easy to read, in the middle; else at that size, from its first stage.
 */
export function initialViewport({ bounds }: GraphLayout, width: number, height: number): { x: number; y: number; zoom: number } {
  const wide = bounds.right - bounds.left;
  const tall = bounds.bottom - bounds.top;
  const zoom = Math.max(READABLE, Math.min(1, (width - 2 * MARGIN) / wide, (height - 2 * MARGIN) / tall));
  const x = wide * zoom <= width - 2 * MARGIN ? (width - wide * zoom) / 2 : MARGIN;
  // From the top, as a page: a small graph does not hang in the middle of a tall one.
  return { x: x - bounds.left * zoom, y: MARGIN - bounds.top * zoom, zoom };
}

/** The place in the order where a stage lands when its box is dropped at `x`, `y`: the nearest one. */
export function dropIndex(layout: GraphLayout, x: number, y: number): number {
  const count = layout.stages.size;
  const tops = [...layout.stages.values()].map((box) => box.top);
  const rows = Math.ceil(count / PER_ROW);
  let row = 0;
  for (let each = 1; each < rows; each++) {
    if (Math.abs(tops[each * PER_ROW] - y) < Math.abs(tops[row * PER_ROW] - y)) row = each;
  }
  const place = Math.max(0, Math.min(PER_ROW - 1, Math.round(x / PITCH)));
  return Math.min(count - 1, indexOfCell(row, place));
}

/** The stages in the order they have with the dragged one dropped at `index`. */
export function previewOrder(graph: WorkflowGraph, drop: { id: string; index: number } | null): WorkflowColumn[] {
  if (!drop) return graph.columns;
  const dragged = graph.columns.find((column) => column.id === drop.id);
  if (!dragged) return graph.columns;
  const others = graph.columns.filter((column) => column.id !== drop.id);
  return [...others.slice(0, drop.index), dragged, ...others.slice(drop.index)];
}

/** The box of a stage, or of a link's words: what the canvas brings into view. */
export function boxOf(
  layout: GraphLayout,
  target: { kind: 'column'; id: string } | { kind: 'edge'; from: string; to: string },
): Box | null {
  if (target.kind === 'column') return layout.stages.get(target.id) ?? null;
  const label = layout.links.find((link) => link.from === target.from && link.to === target.to)?.label;
  return label ? { left: label.x - 70, right: label.x + 70, top: label.y - 14, bottom: label.y + 14 } : null;
}

