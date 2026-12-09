/**
 * Where the workflow editor draws things. The columns sit from left to right in their order,
 * all as tall as the one with the most agents. Forward edges arc above them, backward edges
 * below, higher the farther they go, so the arcs nest and do not cross.
 */
import type { WorkflowColumn, WorkflowEdge } from './types';
import { columnIndex, isBackward, type WorkflowGraph } from './workflow-graph';

export const NODE_WIDTH = 212;
export const GAP = 92;
export const PITCH = NODE_WIDTH + GAP;
const HEADER = 92;
const AGENT_ROW = 30;
const ANCHOR = 18;
const SPREAD = 13;
const RISE = 34;
const RISE_PER_COLUMN = 30;

export function nodeHeight(graph: WorkflowGraph): number {
  return HEADER + AGENT_ROW * Math.max(1, ...graph.columns.map((column) => column.agents.length));
}

export interface EdgeGeometry {
  path: string;
  labelX: number;
  labelY: number;
  backward: boolean;
}

/** The edge's path, from the top (forward) or the bottom (backward) of its column to the other's, and its label's place. */
export function edgeGeometry(graph: WorkflowGraph, edge: Pick<WorkflowEdge, 'from' | 'to'>, height: number): EdgeGeometry {
  const at = (id: string) => columnIndex(graph, id);
  const backward = isBackward(graph, edge);
  const span = Math.abs(at(edge.to) - at(edge.from));
  // Each end takes a slot by span: the shortest edge nearest the middle of its column.
  const sameSide = graph.edges.filter((other) => isBackward(graph, other) === backward);
  const slot = (column: string, end: 'from' | 'to') => {
    const far = end === 'from' ? 'to' : 'from';
    return sameSide
      .filter((other) => other[end] === column)
      .sort(
        (a, b) =>
          Math.abs(at(a.to) - at(a.from)) - Math.abs(at(b.to) - at(b.from)) || at(a[far]) - at(b[far]),
      )
      .findIndex((other) => other.from === edge.from && other.to === edge.to);
  };
  const middle = (index: number) => index * PITCH + NODE_WIDTH / 2;
  const offset = (k: number) => Math.min(ANCHOR + Math.max(0, k) * SPREAD, NODE_WIDTH / 2 - 10);
  // Going right, an edge leaves right of its column's middle and arrives left of the other's; going left, the reverse.
  const direction = at(edge.to) > at(edge.from) ? 1 : -1;
  const sx = middle(at(edge.from)) + direction * offset(slot(edge.from, 'from'));
  const tx = middle(at(edge.to)) - direction * offset(slot(edge.to, 'to'));
  const rise = RISE + RISE_PER_COLUMN * (span - 1);
  // A cubic Bézier peaks at three quarters of its control points' height.
  const y = backward ? height : 0;
  const control = backward ? height + rise / 0.75 : -rise / 0.75;
  return {
    path: `M ${sx} ${y} C ${sx} ${control}, ${tx} ${control}, ${tx} ${y}`,
    labelX: (sx + tx) / 2,
    labelY: backward ? height + rise : -rise,
    backward,
  };
}

/** The box that the canvas draws, the edges' arcs in it. */
export function graphBounds(graph: WorkflowGraph): { x: number; y: number; width: number; height: number } {
  const at = (id: string) => columnIndex(graph, id);
  const reach = (backward: boolean) =>
    Math.max(
      0,
      ...graph.edges
        .filter((edge) => isBackward(graph, edge) === backward)
        .map((edge) => RISE + RISE_PER_COLUMN * (Math.abs(at(edge.to) - at(edge.from)) - 1)),
    );
  const above = reach(false) + 16;
  const below = reach(true) + 16;
  return { x: 0, y: -above, width: Math.max(NODE_WIDTH, graph.columns.length * PITCH - GAP), height: above + nodeHeight(graph) + below };
}

const READABLE = 0.75;
const MARGIN = 40;

/**
 * The first view of a canvas `width` by `height`: all of the graph when it fits at a size
 * that is easy to read, in the middle; else at that size, from its first column.
 */
export function initialViewport(graph: WorkflowGraph, width: number, height: number): { x: number; y: number; zoom: number } {
  const bounds = graphBounds(graph);
  const fit = Math.min(1, (width - 2 * MARGIN) / bounds.width, (height - 2 * MARGIN) / bounds.height);
  const zoom = Math.max(READABLE, fit);
  const x = bounds.width * zoom <= width - 2 * MARGIN ? (width - bounds.width * zoom) / 2 : MARGIN;
  const y = Math.max(MARGIN, (height - bounds.height * zoom) / 2) - bounds.y * zoom;
  return { x, y, zoom };
}

/** Where a column dragged to `x` lands. */
export function dropIndex(graph: WorkflowGraph, x: number): number {
  return Math.max(0, Math.min(graph.columns.length - 1, Math.round(x / PITCH)));
}

/** The columns in the order they have with the dragged one dropped at `index`. */
export function previewOrder(graph: WorkflowGraph, drop: { id: string; index: number } | null): WorkflowColumn[] {
  if (!drop) return graph.columns;
  const dragged = graph.columns.find((column) => column.id === drop.id);
  if (!dragged) return graph.columns;
  const others = graph.columns.filter((column) => column.id !== drop.id);
  return [...others.slice(0, drop.index), dragged, ...others.slice(drop.index)];
}

/** The box of a column or an edge's label, in the canvas's units: what the canvas brings into view. */
export function boxOf(
  graph: WorkflowGraph,
  target: { kind: 'column'; id: string } | { kind: 'edge'; from: string; to: string },
): { left: number; right: number; top: number; bottom: number } | null {
  const height = nodeHeight(graph);
  if (target.kind === 'edge') {
    if (columnIndex(graph, target.from) < 0 || columnIndex(graph, target.to) < 0) return null;
    const { labelX, labelY } = edgeGeometry(graph, target, height);
    return { left: labelX - 40, right: labelX + 40, top: labelY - 14, bottom: labelY + 14 };
  }
  const index = columnIndex(graph, target.id);
  if (index < 0) return null;
  return { left: index * PITCH, right: index * PITCH + NODE_WIDTH, top: 0, bottom: height };
}
