import type { DictionaryNode, DictionaryTerm } from './ontology-dictionary-tree';

export type ClassHierarchyFlowNode = {
  id: string;
  name: string;
  term?: DictionaryTerm;
  /** Parent declared outside this file: shown but not opened. */
  external: boolean;
  x: number;
  y: number;
};

export type ClassHierarchyFlowEdge = { id: string; source: string; target: string };

const NODE_WIDTH = 168;
const COLUMN_GAP = 28;
const ROW_HEIGHT = 72;

function subtreeColumns(node: DictionaryNode): number {
  if (!node.children.length) return 1;
  return node.children.reduce((sum, child) => sum + subtreeColumns(child), 0);
}

/** A top-down class tree as React Flow nodes and edges (one unit = one leaf column). */
export function buildClassHierarchyFlow(roots: DictionaryNode[]): {
  nodes: ClassHierarchyFlowNode[];
  edges: ClassHierarchyFlowEdge[];
} {
  const nodes: ClassHierarchyFlowNode[] = [];
  const edges: ClassHierarchyFlowEdge[] = [];

  function walk(node: DictionaryNode, depth: number, leftColumn: number): number {
    const columns = subtreeColumns(node);
    const center = leftColumn + columns / 2;
    const openable = node.term && (!node.term.referenced || !!node.term.sources?.length);
    nodes.push({
      id: node.id,
      name: node.name,
      term: openable ? node.term : undefined,
      external: !openable,
      x: center * (NODE_WIDTH + COLUMN_GAP),
      y: depth * ROW_HEIGHT,
    });
    let column = leftColumn;
    for (const child of node.children) {
      const span = subtreeColumns(child);
      walk(child, depth + 1, column);
      edges.push({ id: `${node.id}->${child.id}`, source: node.id, target: child.id });
      column += span;
    }
    return leftColumn + columns;
  }

  let column = 0;
  for (const root of roots) {
    const span = subtreeColumns(root);
    walk(root, 0, column);
    column += span + 0.5;
  }

  return { nodes, edges };
}