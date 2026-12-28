'use client';

import { useEffect, useLayoutEffect, useRef, useCallback, useState, useMemo } from 'react';
import { createPortal } from 'react-dom';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { Network, DataSet, type Options, type Node, type Edge } from 'vis-network/standalone';
import 'vis-network/styles/vis-network.css';
import type { GraphNode, GraphEdge } from '@/stores/knowledge-graph';
import { ChevronRight } from 'lucide-react';
import { cn } from '@/lib/utils';
import { isRtlElement } from '@/i18n/bidi';
import { logoDataUri as fetchLogoDataUri } from '@/lib/logo-data-uri';
import { BFO_BUCKET_BY_TYPE, BFO_BUCKET_DEFS, bfoBucketTag } from '@/lib/bfo-buckets';
import { edgeSides } from './bfo-edge-rules';
import { bfoZoneLayout, drawBfoZones, zoneBounds, zoneParents, type ZoneLayout } from './bfo-zone-layout';
import { installOrthogonalEdges } from './orthogonal-network';
import { compactNetworkPositions } from './compact-network-layout';
import { fitBoundsViewport, fitReadableViewport, spacingViewport } from './network-viewport';
import {
  INSTANCE_NODE_FONT,
  INSTANCE_NODE_SIZE,
  instanceLabelVAdjust,
  instanceNodeCtxRenderer,
  instanceNodeLayoutBox,
  wrapInstanceLabel,
} from '@/lib/graph-network-view';

/** vis-network `shape: 'custom'` option; missing from the published Node types. */
type NetworkNode = Node & {
  ctxRenderer?: ReturnType<typeof instanceNodeCtxRenderer>;
};

const BFO_COLORS: Record<string, { background: string; border: string; highlight: string }> = Object.fromEntries(
  BFO_BUCKET_DEFS.map((d) => [d.type, { background: d.color, border: d.border, highlight: d.color }])
);

// BFO URI → color bucket (full URI and short ID forms)
const BFO_URI_TO_BUCKET: Record<string, keyof typeof BFO_COLORS> = {
  'http://purl.obolibrary.org/obo/BFO_0000001': 'Entity',
  'http://purl.obolibrary.org/obo/BFO_0000040': 'Material Entity',
  'http://purl.obolibrary.org/obo/BFO_0000015': 'Process',
  'http://purl.obolibrary.org/obo/BFO_0000008': 'Temporal Region',
  'http://purl.obolibrary.org/obo/BFO_0000029': 'Site',
  'http://purl.obolibrary.org/obo/BFO_0000031': 'GDC',
  'http://purl.obolibrary.org/obo/BFO_0000019': 'Quality',
  'http://purl.obolibrary.org/obo/BFO_0000017': 'Realizable',
  'BFO_0000001': 'Entity',
  'BFO_0000040': 'Material Entity',
  'BFO_0000015': 'Process',
  'BFO_0000008': 'Temporal Region',
  'BFO_0000029': 'Site',
  'BFO_0000031': 'GDC',
  'BFO_0000019': 'Quality',
  'BFO_0000017': 'Realizable',
  // Continuant fiat boundaries (abi:GeospatialPosition is a fiat point) answer WHERE.
  'http://purl.obolibrary.org/obo/BFO_0000140': 'Site',
  'BFO_0000140': 'Site',
  'http://purl.obolibrary.org/obo/BFO_0000142': 'Site',
  'BFO_0000142': 'Site',
  'http://purl.obolibrary.org/obo/BFO_0000146': 'Site',
  'BFO_0000146': 'Site',
  'http://purl.obolibrary.org/obo/BFO_0000147': 'Site',
  'BFO_0000147': 'Site',
};

// Lowercase label → color bucket (covers common BFO/CCO labels)
const LABEL_TO_BUCKET: Record<string, keyof typeof BFO_COLORS> = {
  'entity': 'Entity',
  'process': 'Process',
  'process boundary': 'Process',
  'temporal region': 'Temporal Region',
  'temporal interval': 'Temporal Region',
  'zero-dimensional temporal region': 'Temporal Region',
  'one-dimensional temporal region': 'Temporal Region',
  'material entity': 'Material Entity',
  'object': 'Material Entity',
  'object aggregate': 'Material Entity',
  'fiat object part': 'Material Entity',
  'site': 'Site',
  'immaterial entity': 'Site',
  'spatial region': 'Site',
  'continuant fiat boundary': 'Site',
  'generically dependent continuant': 'GDC',
  'quality': 'Quality',
  'specifically dependent continuant': 'Quality',
  'role': 'Realizable',
  'disposition': 'Realizable',
  'realizable entity': 'Realizable',
};

function resolveBFOColor(node: GraphNode, nodesById?: Map<string, GraphNode>, visited: Set<string> = new Set()) {
  // bfo_parent_iri: authoritative BFO ancestor from backend SPARQL — check first
  const bfoParentIri = node.properties?.bfo_parent_iri as string | undefined;
  if (bfoParentIri && bfoParentIri in BFO_URI_TO_BUCKET) return BFO_COLORS[BFO_URI_TO_BUCKET[bfoParentIri]];

  // Direct BFO_COLORS key match (e.g. KG nodes already tagged with bucket name)
  if (node.type in BFO_COLORS) return BFO_COLORS[node.type as keyof typeof BFO_COLORS];

  // Lowercase label match
  const lowerType = node.type?.toLowerCase?.() ?? '';
  if (lowerType in LABEL_TO_BUCKET) return BFO_COLORS[LABEL_TO_BUCKET[lowerType]];

  // Full/short BFO URI in node.type (KG nodes where type IS the BFO URI)
  if (node.type in BFO_URI_TO_BUCKET) return BFO_COLORS[BFO_URI_TO_BUCKET[node.type]];

  // parent_iri: direct parent — check BFO first, then walk the loaded graph recursively
  const parentIri = node.properties?.parent_iri as string | undefined;
  if (parentIri && parentIri in BFO_URI_TO_BUCKET) return BFO_COLORS[BFO_URI_TO_BUCKET[parentIri]];

  if (nodesById && parentIri && !visited.has(node.id)) {
    visited.add(node.id);
    const parentNode = nodesById.get(parentIri);
    if (parentNode) return resolveBFOColor(parentNode, nodesById, visited);
  }

  return null;
}

function hexToRgb(hex: string): { r: number; g: number; b: number } | null {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return null;
  const int = parseInt(m[1], 16);
  return { r: (int >> 16) & 255, g: (int >> 8) & 255, b: int & 255 };
}

/** Blend a hex color toward white by `amount` (0 = unchanged, 1 = white). */
function fadeHexTowardWhite(hex: string, amount: number): string {
  const rgb = hexToRgb(hex);
  if (!rgb) return hex;
  const mix = (c: number) => Math.round(c + (255 - c) * amount);
  return `#${[mix(rgb.r), mix(rgb.g), mix(rgb.b)]
    .map((v) => v.toString(16).padStart(2, '0'))
    .join('')}`;
}

function computeSpreadPositions(nodeIds: string[], spacing = 300): Map<string, { x: number; y: number }> {
  const result = new Map<string, { x: number; y: number }>();
  const goldenAngle = Math.PI * (3 - Math.sqrt(5));
  nodeIds.forEach((id, i) => {
    const r = spacing * Math.sqrt(i);
    const theta = i * goldenAngle;
    result.set(id, { x: r * Math.cos(theta), y: r * Math.sin(theta) });
  });
  return result;
}

/** Width of one character of an edge label at its 9px size, for sizing the layout before it is drawn. */
const EDGE_LABEL_CHAR_WIDTH = 5.3;

/** The label an edge is drawn with: none for subclass links. */
function edgeLabelText(edge: GraphEdge): string | undefined {
  if (edge.properties?.relation_kind === 'is_a') return undefined;
  return (edge.label || (edge.properties?.relation_label as string | undefined) || edge.type || '').trim() || undefined;
}

/** Roundness values for parallel edges between the same node pair (max 0.6). */
export function computeParallelEdgeRoundness(count: number): number[] {
  if (count <= 0) return [];
  if (count === 1) return [0];
  if (count === 2) return [0.28, -0.28];

  const pairCount = Math.floor(count / 2);
  const hasCenter = count % 2 === 1;
  const tierOffset = hasCenter ? 1 : 0;
  const baseRoundness = 0.18;
  const roundnessStep = 0.12;
  const maxRoundness = 0.6;

  const values: number[] = [];
  for (let tier = 1; tier <= pairCount; tier++) {
    const r = Math.min(maxRoundness, baseRoundness + (tier + tierOffset - 1) * roundnessStep);
    values.push(r, -r);
  }
  if (hasCenter) {
    values.splice(Math.floor(values.length / 2), 0, 0);
  }
  return values;
}

type EdgeSmoothConfig =
  | { enabled: false }
  | { enabled: true; type: 'curvedCW' | 'curvedCCW'; roundness: number };

function splitCanonicalPair(key: string): [string, string] {
  const sep = key.indexOf('\0');
  return [key.slice(0, sep), key.slice(sep + 1)];
}

/** Assign non-overlapping curved/straight routing per edge within each undirected node pair. */
export function computeParallelEdgeSmooth(edges: GraphEdge[]): Map<string, EdgeSmoothConfig> {
  const groups = new Map<string, GraphEdge[]>();
  for (const edge of edges) {
    const key =
      edge.source < edge.target
        ? `${edge.source}\0${edge.target}`
        : `${edge.target}\0${edge.source}`;
    const list = groups.get(key) ?? [];
    list.push(edge);
    groups.set(key, list);
  }

  const result = new Map<string, EdgeSmoothConfig>();
  for (const [key, group] of groups.entries()) {
    if (group.length <= 1) {
      if (group.length === 1) result.set(group[0].id, { enabled: false });
      continue;
    }

    const sorted = [...group].sort((a, b) => a.id.localeCompare(b.id));
    const roundnesses = computeParallelEdgeRoundness(sorted.length);
    const [canonicalA, canonicalB] = splitCanonicalPair(key);

    const forward = sorted.filter((e) => e.source === canonicalA && e.target === canonicalB);
    const reverse = sorted.filter((e) => e.source === canonicalB && e.target === canonicalA);

    if (forward.length > 0 && reverse.length > 0) {
      // Bidirectional (domain/range inverses): vis-network mirrors the curve when
      // from/to swap, so use the same type on both sides — CW/CCW would overlap.
      let roundIdx = 0;
      for (const edge of [...forward, ...reverse]) {
        const magnitude = Math.abs(roundnesses[roundIdx] ?? roundnesses.at(-1) ?? 0.1) || 0.1;
        result.set(edge.id, { enabled: true, type: 'curvedCW', roundness: magnitude });
        roundIdx++;
      }
      continue;
    }

    // Same direction between the pair: alternate CW / CCW for separation.
    sorted.forEach((edge, i) => {
      const magnitude = Math.abs(roundnesses[i] ?? 0);
      if (magnitude === 0) {
        result.set(edge.id, { enabled: false });
        return;
      }
      result.set(edge.id, {
        enabled: true,
        type: i % 2 === 0 ? 'curvedCW' : 'curvedCCW',
        roundness: magnitude,
      });
    });
  }
  return result;
}

const EDGE_COLORS: Record<string, string> = {
  // 'participates in': '#22c55e',
  // 'has participant': '#22c55e',
  // 'occurs in': '#f97316',
  // 'located in': '#f97316',
  // 'bearer of': '#ec4899',
  // 'inheres in': '#ec4899',
  // 'has role': '#eab308',
  // 'has disposition': '#f59e0b',
  // 'realizes': '#a855f7',
  // 'precedes': '#8b5cf6',
  // 'preceded by': '#8b5cf6',
  // 'concretizes': '#06b6d4',
  // 'is carrier of': '#06b6d4',
  // 'generically depends on': '#06b6d4',
};

const DEFAULT_NODE_BOX_WIDTH = 128;
const DEFAULT_NODE_MIN_HEIGHT = 64;
const DEFAULT_MAX_CHARS_PER_LINE = 16;
const DEFAULT_MAX_LABEL_LINES = 4;
const NODE_LABEL_LINE_HEIGHT = 14;
const NODE_LABEL_FONT_SIZE = 11;

/**
 * Supersampling factor for node-card SVGs. The SVG is rasterized at this
 * multiple of its logical size so labels stay crisp on HiDPI screens and when
 * the canvas is zoomed in (vis-network upscales the cached bitmap otherwise).
 * The node's on-canvas size is kept unchanged via the `size` option, so this
 * only affects raster resolution, not layout.
 */
function nodeSupersampleFactor(): number {
  const dpr = typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1;
  return Math.min(4, Math.max(2, Math.ceil(dpr) + 1));
}

// Spacing constants for hierarchical layout
const LR_LEVEL_GAP   = 260; // px between depth levels  (main axis = x)
const LR_NODE_SLOT   = 110; // px per leaf slot in cross-axis (y)
const TD_LEVEL_GAP   = 180; // px between depth levels  (main axis = y)
const TD_NODE_SLOT   = 168; // px per leaf slot in cross-axis (x)

// Bucket grid layout constants (flat / no-edge case)
const GRID_BUCKET_ORDER = [
  'Material Entity', 'Process', 'Quality', 'Realizable',
  'Temporal Region', 'Site', 'GDC', 'Unknown',
];
const GRID_ZONE_COLS    = 3;    // bucket zones per row
const GRID_ZONE_W       = 1400; // px between bucket zone centres (x)
const GRID_ZONE_H       = 900;  // px between bucket zone centres (y)
const GRID_NODE_W       = 240;  // horizontal node spacing within a zone
const GRID_NODE_H       = 160;  // vertical node spacing within a zone
const GRID_NODES_PER_ROW = 5;   // nodes per row inside a zone

/**
 * Physics-based bucket layout: place every node near its bucket zone centre so
 * the force-directed engine compacts them into organic per-bucket clusters.
 * Zones are arranged in a 3-column grid; nodes start in a tight sunflower
 * spiral around the zone centre so avoidOverlap / repulsion can spread them.
 */
function computePhysicsBucketPositions(nodes: GraphNode[]): Map<string, { x: number; y: number }> {
  const nodesById = new Map(nodes.map((n) => [n.id, n]));
  const byBucket = new Map<string, string[]>();
  for (const node of nodes) {
    const bucket = resolveNodeBucketKey(node, nodesById);
    const list = byBucket.get(bucket) ?? [];
    list.push(node.id);
    byBucket.set(bucket, list);
  }

  const ZONE_W = 1100;
  const ZONE_H = 750;
  const ZONE_COLS = 3;
  const phi = Math.PI * (3 - Math.sqrt(5)); // golden angle

  const activeBuckets = [
    ...GRID_BUCKET_ORDER.filter((b) => byBucket.has(b)),
    ...Array.from(byBucket.keys()).filter((b) => !GRID_BUCKET_ORDER.includes(b)),
  ];

  const positions = new Map<string, { x: number; y: number }>();
  activeBuckets.forEach((bucket, zoneIdx) => {
    const ids = byBucket.get(bucket) ?? [];
    const zoneCol = zoneIdx % ZONE_COLS;
    const zoneRow = Math.floor(zoneIdx / ZONE_COLS);
    const cx = zoneCol * ZONE_W;
    const cy = zoneRow * ZONE_H;
    ids.forEach((id, i) => {
      const r = 14 * Math.sqrt(i + 1);
      const theta = i * phi;
      positions.set(id, { x: cx + r * Math.cos(theta), y: cy + r * Math.sin(theta) });
    });
  });

  if (positions.size > 0) {
    const xs = [...positions.values()].map((p) => p.x);
    const ys = [...positions.values()].map((p) => p.y);
    const midX = (Math.min(...xs) + Math.max(...xs)) / 2;
    const midY = (Math.min(...ys) + Math.max(...ys)) / 2;
    for (const [id, pos] of positions) positions.set(id, { x: pos.x - midX, y: pos.y - midY });
  }

  return positions;
}

/**
 * 2-D bucket grid layout used when no is_a edges exist.
 * Zones are arranged in a GRID_ZONE_COLS-column grid; nodes within each zone
 * are arranged in rows of GRID_NODES_PER_ROW, sorted alphabetically.
 */
function computeBucketGridPositions(
  nodes: GraphNode[],
  nodesById: Map<string, GraphNode>,
): Map<string, { x: number; y: number }> {
  const byBucket = new Map<string, string[]>();
  for (const node of nodes) {
    const bucket = resolveNodeBucketKey(node, nodesById);
    const list = byBucket.get(bucket) ?? [];
    list.push(node.id);
    byBucket.set(bucket, list);
  }

  for (const [, ids] of byBucket) {
    ids.sort((a, b) =>
      (nodesById.get(a)?.label ?? a).localeCompare(nodesById.get(b)?.label ?? b)
    );
  }

  const activeBuckets = [
    ...GRID_BUCKET_ORDER.filter((b) => byBucket.has(b)),
    ...Array.from(byBucket.keys()).filter((b) => !GRID_BUCKET_ORDER.includes(b)),
  ];

  const positions = new Map<string, { x: number; y: number }>();

  activeBuckets.forEach((bucket, zoneIdx) => {
    const ids = byBucket.get(bucket) ?? [];
    const zoneCol = zoneIdx % GRID_ZONE_COLS;
    const zoneRow = Math.floor(zoneIdx / GRID_ZONE_COLS);
    const zoneOriginX = zoneCol * GRID_ZONE_W;
    const zoneOriginY = zoneRow * GRID_ZONE_H;
    const cols = GRID_NODES_PER_ROW;
    const usedW = (Math.min(ids.length, cols) - 1) * GRID_NODE_W;
    const usedH = (Math.ceil(ids.length / cols) - 1) * GRID_NODE_H;

    ids.forEach((id, i) => {
      positions.set(id, {
        x: zoneOriginX - usedW / 2 + (i % cols) * GRID_NODE_W,
        y: zoneOriginY - usedH / 2 + Math.floor(i / cols) * GRID_NODE_H,
      });
    });
  });

  if (positions.size > 0) {
    const xs = Array.from(positions.values()).map((p) => p.x);
    const ys = Array.from(positions.values()).map((p) => p.y);
    const cx = (Math.min(...xs) + Math.max(...xs)) / 2;
    const cy = (Math.min(...ys) + Math.max(...ys)) / 2;
    for (const [id, pos] of positions) {
      positions.set(id, { x: pos.x - cx, y: pos.y - cy });
    }
  }

  return positions;
}

// Resolve a stable bucket key for a node (used to sort / group siblings)
export function resolveNodeBucketKey(
  node: GraphNode,
  nodesById: Map<string, GraphNode>,
  visited = new Set<string>(),
): string {
  const bfoIri = node.properties?.bfo_parent_iri as string | undefined;
  if (bfoIri && bfoIri in BFO_URI_TO_BUCKET) return BFO_URI_TO_BUCKET[bfoIri];
  if (node.type in BFO_COLORS) return node.type;
  const lower = node.type?.toLowerCase?.() ?? '';
  if (lower in LABEL_TO_BUCKET) return LABEL_TO_BUCKET[lower];
  if (node.type in BFO_URI_TO_BUCKET) return BFO_URI_TO_BUCKET[node.type];
  const parentIri = node.properties?.parent_iri as string | undefined;
  if (parentIri && parentIri in BFO_URI_TO_BUCKET) return BFO_URI_TO_BUCKET[parentIri];
  if (parentIri && !visited.has(node.id)) {
    visited.add(node.id);
    const parent = nodesById.get(parentIri);
    if (parent) return resolveNodeBucketKey(parent, nodesById, visited);
  }
  return 'Unknown';
}

/**
 * Subtree-based hierarchical layout (Reingold-Tilford style).
 *
 * Algorithm:
 *  1. Build parent→children tree from `is_a` edges (source=child, target=parent).
 *  2. Sort each node's children by BFO bucket so same-bucket siblings are adjacent.
 *  3. DFS: leaves consume one slot in the cross-axis; internal nodes are centred
 *     over their children's range.  A small extra gap is injected when the bucket
 *     changes within a sibling list, visually packing same-bucket nodes together.
 *  4. Centre the whole layout at cross-axis = 0.
 *
 * Collision-free by construction: every subtree occupies a contiguous, non-
 * overlapping range of the cross-axis cursor.
 */
function computeHierarchicalPositions(
  nodes: GraphNode[],
  edges: GraphEdge[],
  direction: 'LR' | 'TD',
  extraSpacing = 0,
): Map<string, { x: number; y: number }> {
  if (nodes.length === 0) return new Map();

  const nodesById  = new Map(nodes.map((n) => [n.id, n]));
  const nodeIds    = new Set(nodes.map((n) => n.id));
  const isaEdges   = edges.filter((e) => e.properties?.relation_kind === 'is_a');

  // Flat case: no is_a edges → sunflower spiral across the full canvas.
  if (isaEdges.length === 0) {
    return computeSpreadPositions(nodes.map((n) => n.id), 180 + extraSpacing);
  }

  // ── 1. Build tree ──────────────────────────────────────────────────────────
  const childrenOf = new Map<string, string[]>();
  const parentOf   = new Map<string, string>();

  for (const edge of isaEdges) {
    const child = edge.source, parent = edge.target;
    if (!nodeIds.has(child) || !nodeIds.has(parent)) continue;
    if (!childrenOf.has(parent)) childrenOf.set(parent, []);
    childrenOf.get(parent)!.push(child);
    if (!parentOf.has(child)) parentOf.set(child, parent);
  }

  // ── 2. Bucket key per node (pre-computed for sorting) ─────────────────────
  const bucketOf = new Map<string, string>();
  for (const node of nodes) bucketOf.set(node.id, resolveNodeBucketKey(node, nodesById));

  // Sort children: group by bucket, then alphabetically by label within bucket
  for (const [, children] of childrenOf) {
    children.sort((a, b) => {
      const ba = bucketOf.get(a) ?? 'Unknown';
      const bb = bucketOf.get(b) ?? 'Unknown';
      if (ba !== bb) return ba.localeCompare(bb);
      return (nodesById.get(a)?.label ?? a).localeCompare(nodesById.get(b)?.label ?? b);
    });
  }

  // ── 3. Roots — BFO entity first, then grouped by bucket, then alphabetically ─
  const roots = nodes
    .map((n) => n.id)
    .filter((id) => !parentOf.has(id))
    .sort((a, b) => {
      if (a.includes('BFO_0000001')) return -1;
      if (b.includes('BFO_0000001')) return 1;
      const ba = bucketOf.get(a) ?? 'Unknown';
      const bb = bucketOf.get(b) ?? 'Unknown';
      if (ba !== bb) return ba.localeCompare(bb);
      return (nodesById.get(a)?.label ?? a).localeCompare(nodesById.get(b)?.label ?? b);
    });

  // ── 4. DFS placement ───────────────────────────────────────────────────────
  const SLOT        = (direction === 'LR' ? LR_NODE_SLOT : TD_NODE_SLOT) + extraSpacing;
  const LEVEL       = (direction === 'LR' ? LR_LEVEL_GAP : TD_LEVEL_GAP) + extraSpacing;
  const BUCKET_XTRA = Math.round(SLOT * 0.55); // extra gap between bucket groups

  const positions = new Map<string, { x: number; y: number }>();
  let cursor = 0; // running cross-axis cursor (y for LR, x for TD)

  const setPos = (id: string, depth: number, cross: number) =>
    positions.set(id, direction === 'LR'
      ? { x: depth * LEVEL, y: cross }
      : { x: cross,         y: depth * LEVEL });

  const place = (id: string, depth: number): number => {
    const children = childrenOf.get(id) ?? [];

    if (children.length === 0) {
      // Leaf: occupy one slot
      const pos = cursor + SLOT / 2;
      cursor += SLOT;
      setPos(id, depth, pos);
      return pos;
    }

    // Internal node: place children left-to-right / top-to-bottom,
    // injecting extra gap when the bucket changes.
    let prevBucket = '';
    const centers: number[] = [];

    for (const child of children) {
      const b = bucketOf.get(child) ?? 'Unknown';
      if (prevBucket && prevBucket !== b) cursor += BUCKET_XTRA;
      prevBucket = b;
      centers.push(place(child, depth + 1));
    }

    // Centre the parent over its children's span
    const mid = (centers[0] + centers[centers.length - 1]) / 2;
    setPos(id, depth, mid);
    return mid;
  };

  for (let i = 0; i < roots.length; i++) {
    if (i > 0) cursor += SLOT; // gap between independent root subtrees
    place(roots[i], 0);
  }

  // Nodes unreachable from any root (shouldn't occur, but guard anyway)
  for (const node of nodes) {
    if (!positions.has(node.id)) {
      cursor += SLOT;
      setPos(node.id, 0, cursor + SLOT / 2);
      cursor += SLOT;
    }
  }

  // ── 5. Centre layout at cross-axis 0 ──────────────────────────────────────
  const crossVals = Array.from(positions.values()).map((p) => direction === 'LR' ? p.y : p.x);
  const mid = (Math.min(...crossVals) + Math.max(...crossVals)) / 2;
  for (const [id, pos] of positions) {
    positions.set(id, direction === 'LR'
      ? { x: pos.x, y: pos.y - mid }
      : { x: pos.x - mid, y: pos.y });
  }

  return positions;
}

function hardBreakToken(token: string, maxCharsPerLine: number): string[] {
  if (token.length <= maxCharsPerLine) return [token];
  const chunks: string[] = [];
  let rest = token;
  while (rest.length > maxCharsPerLine) {
    chunks.push(rest.slice(0, maxCharsPerLine));
    rest = rest.slice(maxCharsPerLine);
  }
  if (rest) chunks.push(rest);
  return chunks;
}

function wrapWordLabel(
  label: string,
  maxCharsPerLine: number,
  maxLines: number,
): string[] {
  const words = label.split(' ');
  const lines: string[] = [];
  let current = '';

  for (const word of words) {
    const candidate = current ? `${current} ${word}` : word;
    if (candidate.length <= maxCharsPerLine) {
      current = candidate;
      continue;
    }

    if (current) lines.push(current);
    if (lines.length >= maxLines) break;

    if (word.length <= maxCharsPerLine) {
      current = word;
      continue;
    }

    const chunks = hardBreakToken(word, maxCharsPerLine);
    for (let i = 0; i < chunks.length && lines.length < maxLines; i++) {
      if (i === chunks.length - 1 && lines.length < maxLines) {
        current = chunks[i];
      } else {
        lines.push(chunks[i]);
      }
    }
    current = lines.length >= maxLines ? '' : current;
    if (lines.length >= maxLines) break;
  }

  if (lines.length < maxLines && current) lines.push(current);
  return lines.slice(0, maxLines);
}

/** Break URI/path labels at slashes so segments stay readable inside nodes. */
function wrapPathLabel(
  path: string,
  maxCharsPerLine: number,
  maxLines: number,
): string[] {
  const trimmed = path.trim();
  const segments: string[] = [];
  if (trimmed.startsWith('/')) {
    for (const part of trimmed.split('/').filter(Boolean)) {
      segments.push(segments.length === 0 ? `/${part}` : part);
    }
  } else {
    segments.push(...trimmed.split('/').filter(Boolean));
  }

  const lines: string[] = [];
  let current = '';

  const flush = () => {
    if (current) lines.push(current);
    current = '';
  };

  for (const segment of segments) {
    if (lines.length >= maxLines) break;

    const joiner = current && !current.endsWith('/') ? '/' : '';
    const candidate = current ? `${current}${joiner}${segment}` : segment;

    if (candidate.length <= maxCharsPerLine) {
      current = candidate;
      continue;
    }

    flush();
    if (lines.length >= maxLines) break;

    if (segment.length <= maxCharsPerLine) {
      current = segment;
      continue;
    }

    const chunks = hardBreakToken(segment, maxCharsPerLine);
    for (let i = 0; i < chunks.length && lines.length < maxLines; i++) {
      if (i === chunks.length - 1) current = chunks[i];
      else lines.push(chunks[i]);
    }
  }

  flush();
  return lines.slice(0, maxLines);
}

function wrapNodeLabelLines(
  label: string,
  maxCharsPerLine = DEFAULT_MAX_CHARS_PER_LINE,
  maxLines = DEFAULT_MAX_LABEL_LINES,
): string[] {
  const normalized = (label ?? '').trim().replace(/\s+/g, ' ');
  if (!normalized) return [];
  if (normalized.length <= maxCharsPerLine) return [normalized];

  const isPathLike = normalized.includes('/');
  const lines = isPathLike
    ? wrapPathLabel(normalized, maxCharsPerLine, maxLines)
    : wrapWordLabel(normalized, maxCharsPerLine, maxLines);

  if (lines.length > 0) return lines;

  return hardBreakToken(normalized, maxCharsPerLine).slice(0, maxLines);
}

function computeNodeCardDimensions(
  lines: string[],
  hasLogo: boolean,
): { width: number; height: number } {
  const lineCount = Math.max(1, lines.length);
  const longestLine = Math.max(...lines.map((l) => l.length), 8);
  const approxCharWidth = 6.2;
  const width = Math.min(
    220,
    Math.max(DEFAULT_NODE_BOX_WIDTH, Math.ceil(longestLine * approxCharWidth) + 24),
  );
  const pad = 10;
  const logoBlock = hasLogo ? 32 + 14 : 0;
  const textBlock = lineCount * NODE_LABEL_LINE_HEIGHT + 10;
  const height = Math.max(DEFAULT_NODE_MIN_HEIGHT, pad + logoBlock + textBlock + pad);
  return { width, height };
}

function escapeXml(text: string): string {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&apos;');
}

function nodeCardSvgDataUri(args: {
  width: number;
  height: number;
  background: string;
  border: string;
  lines: string[];
  logoDataUri?: string;
  circular?: boolean;
  textColor?: string;
  supersample?: number;
}): string {
  const { width, height, background, border, lines, logoDataUri, circular = false, textColor = '#ffffff', supersample = 1 } = args;
  const labelLines = lines.length > 0 ? lines : [''];

  // Layout
  const pad = 10;
  const logoSize = 32;
  const hasLogo = Boolean(logoDataUri);

  // A circular node uses a square canvas large enough to contain the widest
  // label line; content is vertically centred so it sits inside the disc.
  const w = circular ? Math.max(width, height) : width;
  const h = circular ? Math.max(width, height) : height;

  const textBlockHeight = labelLines.length * NODE_LABEL_LINE_HEIGHT;
  const logoBlock = hasLogo ? logoSize + 16 : 0;

  let logoY: number;
  let textStartY: number;
  if (circular) {
    const contentHeight = logoBlock + textBlockHeight;
    const startY = Math.round((h - contentHeight) / 2);
    logoY = startY;
    textStartY = startY + logoBlock + NODE_LABEL_FONT_SIZE;
  } else {
    logoY = pad;
    textStartY = hasLogo
      ? logoY + logoSize + 16
      : Math.round((h - textBlockHeight) / 2) + NODE_LABEL_FONT_SIZE;
  }

  const logoX = Math.round((w - logoSize) / 2);
  const centerX = Math.round(w / 2);
  const tspans = labelLines
    .map((line, index) => {
      const dy = index === 0 ? 0 : NODE_LABEL_LINE_HEIGHT;
      return `<tspan x="${centerX}" dy="${dy}">${escapeXml(line)}</tspan>`;
    })
    .join('');

  const backdrop = circular
    ? `<circle cx="${centerX}" cy="${Math.round(h / 2)}" r="${Math.round(w / 2) - 1}" fill="${background}" stroke="${border}" stroke-width="2"/>`
    : `<rect x="1" y="1" width="${w - 2}" height="${h - 2}" rx="0" ry="0" fill="${background}" stroke="${border}" stroke-width="2"/>`;

  // Rasterize at `supersample`× the logical size (viewBox stays at the logical
  // coordinate space) so the bitmap vis-network caches is high-resolution.
  const ss = Math.max(1, supersample);
  const svg = `<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="${w * ss}" height="${h * ss}" viewBox="0 0 ${w} ${h}">
  ${backdrop}
  ${
    hasLogo
      ? `<image href="${escapeXml(logoDataUri!)}" x="${logoX}" y="${logoY}" width="${logoSize}" height="${logoSize}" preserveAspectRatio="xMidYMid meet" />`
      : ''
  }
  <text x="${centerX}" y="${textStartY}" text-anchor="middle"
        font-family="Inter, system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif"
        font-size="${NODE_LABEL_FONT_SIZE}" font-weight="600" fill="${textColor}">
    ${tspans}
  </text>
</svg>`;

  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

interface VisNetworkProps {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedNodeId: string | null;
  /** Pan to a selected node at the current zoom, and keep that zoom when clearing it. */
  preserveZoomOnSelection?: boolean;
  /** Centre selected nodes at a readable zoom, including fixed overview layouts. */
  focusOnSelection?: boolean;
  /** Increment to refocus the same node after manual panning or zooming. */
  focusRequestKey?: number;
  /** Retain zoom when an inspector changes the canvas width. */
  preserveZoomOnResize?: boolean;
  /** Edge ids to highlight on the canvas (supports multi-hop chain selection). */
  selectedEdgeIds?: string[];
  onNodeSelect: (nodeId: string | null) => void;
  onNodeDoubleClick?: (nodeId: string) => void;
  /** Double-click the canvas to centre and zoom into that point. Node actions take priority. */
  zoomOnDoubleClick?: boolean;
  /** Use supplied node coordinates without the initial physics simulation. */
  fixedLayout?: boolean;
  /** Draw system navigation levels in the workspace accent, without ontology arrows. */
  systemOverview?: boolean;
  /** Compact, readable boxes for a source process overview. */
  processOverview?: boolean;
  /** Square-corner connectors; opt in only on ontology canvases. */
  orthogonalEdges?: boolean;
  /** Card-edge gap for a compact, stationary network. Hierarchy and supplied layouts keep their positions. */
  nodeSpacing?: number;
  /** Re-layout for spacing changes while keeping the current zoom and point of interest. */
  spacingKey?: string;
  /** Lower bound for automatic framing only; manual Fit and zoom remain unrestricted. */
  minimumAutoFitScale?: number;
  onEdgeSelect: (edgeId: string | null) => void;
  stabilizeKey?: number;
  layoutDirection?: 'LR' | 'TD';
  /**
   * Stable id for the current graph “mode” (e.g. ontology relation toggles).
   * When this changes before the canvas updates, the previous zoom/pan is stored
   * and reapplied when returning to that mode.
   */
  viewStateKey?: string;
  /**
   * When true (and not in hierarchical layout), physics stays continuously
   * enabled instead of freezing after stabilization. Set by the parent when
   * filters that benefit from a live force-directed layout are active
   * (e.g. Restrictions / Object Properties).
   */
  physicsEnabled?: boolean;
  /**
   * When true, nodes are pre-positioned near their BFO bucket zone centre and
   * physics compacts them into organic per-bucket clusters. Use when Relations
   * are hidden so the canvas groups by ontology category instead of spreading
   * nodes uniformly.
   */
  useBucketLayout?: boolean;
  /**
   * Place nodes in BFO zones, as in the BFO 7 Buckets diagram: occurrents in a
   * band on top, continuants below, one zone per bucket. Fixed, no physics.
   */
  bfoZones?: boolean;
  /** Which BFO zones are drawn: the Occurrents / Continuants bands and the 7 bucket zones. Both by default. */
  bfoZonesVisible?: { topLevel: boolean; buckets: boolean };
  /** When true, nodes are drawn as circles instead of rectangular cards. */
  circularNodes?: boolean;
  /**
   * Instance graphs put the label above a native `dot` / `square`.
   * Ontology class cards keep the default (`inside`) SVG label.
   */
  labelPlacement?: 'inside' | 'top';
  /**
   * Changes when the surrounding panel layout changes (e.g. preview split
   * orientation). Triggers a fit so the graph recenters in the new viewport.
   */
  viewportLayoutKey?: string | number;
  /** When true, omit the default min canvas height so the graph fits a split preview pane. */
  fillContainer?: boolean;
  /** Return the tooltip element shown on node hover. Defaults to no tooltip when omitted. */
  getNodeTitle?: (node: GraphNode) => HTMLElement | string | undefined;
  /** When false, the canvas is a static pin: no zoom, pan, drag, or navigation buttons. */
  interactive?: boolean;
  /**
   * A whole-graph view with its detail beside it: selecting a node never zooms
   * on its neighbourhood, and the side panel opening or closing refits the
   * whole graph to the canvas left. `focusRequestKey` still centres the node.
   */
  overview?: boolean;
}

/** Build a styled HTMLElement tooltip from an array of [key, value] row pairs. */
export function buildHoverTitle(rows: [string, string][]): HTMLElement {
  const container = document.createElement('div');
  container.style.cssText = 'font-size:12px;line-height:1.7;width:280px;white-space:normal;overflow-wrap:break-word;word-break:break-word;padding:2px 0';
  for (const [key, value] of rows) {
    const div = document.createElement('div');
    const b = document.createElement('b');
    b.textContent = `${key}:`;
    div.appendChild(b);
    div.appendChild(document.createTextNode(` ${value}`));
    container.appendChild(div);
  }
  return container;
}

export function VisNetwork({
  nodes,
  edges,
  selectedNodeId,
  preserveZoomOnSelection = false,
  focusOnSelection = false,
  focusRequestKey = 0,
  preserveZoomOnResize = false,
  selectedEdgeIds = [],
  onNodeSelect,
  onNodeDoubleClick,
  zoomOnDoubleClick = false,
  fixedLayout: suppliedFixedLayout = false,
  systemOverview = false,
  processOverview = false,
  orthogonalEdges = false,
  nodeSpacing,
  spacingKey,
  minimumAutoFitScale = 0,
  onEdgeSelect,
  stabilizeKey,
  layoutDirection,
  viewStateKey,
  physicsEnabled = false,
  useBucketLayout = false,
  bfoZones = false,
  bfoZonesVisible,
  circularNodes = false,
  labelPlacement = 'inside',
  viewportLayoutKey,
  fillContainer = false,
  getNodeTitle,
  interactive = true,
  overview = false,
}: VisNetworkProps) {
  const t = useTranslations('graph.visNetwork');
  const text = useText();
  const fixedLayout = suppliedFixedLayout || bfoZones || (nodeSpacing !== undefined && !layoutDirection && !physicsEnabled);
  const containerRef = useRef<HTMLDivElement>(null);
  const zoneLayoutRef = useRef<ZoneLayout | null>(null);
  const networkRef = useRef<Network | null>(null);
  const orthogonalRendererRef = useRef<ReturnType<typeof installOrthogonalEdges> | null>(null);
  const resizeBehaviorRef = useRef({ preserveZoomOnResize, selectedNodeId, focusOnSelection, overview });
  resizeBehaviorRef.current = { preserveZoomOnResize, selectedNodeId, focusOnSelection, overview };
  const lastContainerSizeRef = useRef({ w: 0, h: 0 });
  const minimumAutoFitScaleRef = useRef(minimumAutoFitScale);
  minimumAutoFitScaleRef.current = minimumAutoFitScale;
  const previousSpacingKeyRef = useRef(spacingKey);
  const nodesDataRef = useRef<DataSet<Node>>(new DataSet());
  const edgesDataRef = useRef<DataSet<Edge>>(new DataSet());
  const onNodeSelectRef = useRef(onNodeSelect);
  const onNodeDoubleClickRef = useRef(onNodeDoubleClick);
  const zoomOnDoubleClickRef = useRef(zoomOnDoubleClick);
  const onEdgeSelectRef = useRef(onEdgeSelect);
  const getNodeTitleRef = useRef(getNodeTitle);
  useEffect(() => { getNodeTitleRef.current = getNodeTitle; }, [getNodeTitle]);
  const prevSelectedNodeIdRef = useRef<string | null>(null);
  const [logoDataByUrl, setLogoDataByUrl] = useState<Record<string, string>>({});

  const savedFilterViewsRef = useRef(
    new Map<string, { scale: number; position: { x: number; y: number } }>()
  );
  const prevFilterViewKeyRef = useRef<string | undefined>(undefined);
  const currentFilterViewKeyRef = useRef<string>('__default');
  /** True after filter key changed: next graph update should restore or fit for the new key. */
  const pendingFilterViewportApplyRef = useRef(false);

  const focusSelectedNode = useCallback(() => {
    const net = networkRef.current;
    const { focusOnSelection: shouldFocus, selectedNodeId: id, overview: whole } = resizeBehaviorRef.current;
    if (whole || !shouldFocus || !id || !net || !nodesDataRef.current.get(id)) return false;
    net.focus(id, {
      scale: Math.max(net.getScale(), 1.35),
      offset: { x: 0, y: 0 }, locked: false,
      animation: { duration: 300, easingFunction: 'easeInOutQuad' },
    });
    return true;
  }, []);

  const fitToCanvas = useCallback((duration = 300) => {
    const net = networkRef.current;
    if (!net) return;
    const bounds = zoneLayoutRef.current && zoneBounds(zoneLayoutRef.current);
    const el = containerRef.current;
    if (bounds && el) {
      fitBoundsViewport(net, bounds, { width: el.clientWidth, height: el.clientHeight }, minimumAutoFitScaleRef.current, duration);
      return;
    }
    fitReadableViewport(net, minimumAutoFitScaleRef.current, duration);
  }, []);

  /** Re-fit the graph to the current canvas size (after layout / split changes). */
  const scheduleFitToCanvas = useCallback((opts?: { fitDurationMs?: number }) => {
    const fitDurationMs = opts?.fitDurationMs ?? 300;
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        const net = networkRef.current;
        const el = containerRef.current;
        if (!net || !el || nodesDataRef.current.length === 0) return;
        if (el.clientWidth < 8 || el.clientHeight < 8) return;
        net.setSize(`${el.clientWidth}px`, `${el.clientHeight}px`);
        fitToCanvas(fitDurationMs);
      });
    });
  }, [fitToCanvas]);

  /** Restore saved zoom/pan for `currentFilterViewKeyRef`, or fit if unseen. */
  const applySavedViewportOrFit = useCallback((opts?: { fitDurationMs?: number }) => {
    const net = networkRef.current;
    if (!net || nodesDataRef.current.length === 0) return;
    if (focusSelectedNode()) return;
    const key = currentFilterViewKeyRef.current;
    const saved = savedFilterViewsRef.current.get(key);
    const fitDurationMs = opts?.fitDurationMs ?? 300;
    if (saved) {
      try {
        net.moveTo({
          scale: saved.scale,
          position: saved.position,
          animation: { duration: 0, easingFunction: 'linear' },
        });
        return;
      } catch {
        // fallthrough to fit
      }
    }
    fitToCanvas(fitDurationMs);
  }, [focusSelectedNode, fitToCanvas]);

  useLayoutEffect(() => {
    const key = viewStateKey ?? '__default';
    const net = networkRef.current;
    const prevKey = prevFilterViewKeyRef.current;
    if (net && prevKey !== undefined && prevKey !== key) {
      try {
        savedFilterViewsRef.current.set(prevKey, {
          scale: net.getScale(),
          position: net.getViewPosition(),
        });
      } catch {
        // Ignore read errors during teardown / empty graph.
      }
      pendingFilterViewportApplyRef.current = true;
    }
    prevFilterViewKeyRef.current = key;
    currentFilterViewKeyRef.current = key;
  }, [viewStateKey]);

  useEffect(() => {
    onNodeSelectRef.current = onNodeSelect;
    onNodeDoubleClickRef.current = onNodeDoubleClick;
    zoomOnDoubleClickRef.current = zoomOnDoubleClick;
    onEdgeSelectRef.current = onEdgeSelect;
  }, [onNodeSelect, onNodeDoubleClick, onEdgeSelect, zoomOnDoubleClick]);

  const nodesByIri = useMemo(() => {
    const map = new Map<string, GraphNode>();
    for (const n of nodes) map.set(n.id, n);
    return map;
  }, [nodes]);

  // When any node/edge carries a `selected` flag, unselected ones are rendered
  // transparent so the selection stands out. With nothing selected, show all
  // at full opacity.
  const anyNodeSelected = useMemo(
    () => nodes.some((n) => n.properties?.selected === true),
    [nodes],
  );
  const anyEdgeSelected = useMemo(
    () => edges.some((e) => e.properties?.selected === true),
    [edges],
  );

  const parallelEdgeSmooth = useMemo(() => computeParallelEdgeSmooth(edges), [edges]);

  const hierarchicalPositions = useMemo(
    () => (layoutDirection ? computeHierarchicalPositions(nodes, edges, layoutDirection, Math.max(0, (nodeSpacing ?? 40) - 40)) : null),
    [layoutDirection, nodes, edges, nodeSpacing],
  );

  const getNodeLogoUrl = useCallback((node: GraphNode): string | undefined => {
    const properties = node.properties ?? {};
    const candidates: unknown[] = [
      properties.logo_url,
      properties.logoUrl,
      properties['logo url'],
      properties['http://ontology.naas.ai/nexus/logo_url'],
      properties['https://ontology.naas.ai/nexus/logo_url'],
      (node as GraphNode & { logo_url?: unknown }).logo_url,
      (node as GraphNode & { logoUrl?: unknown }).logoUrl,
    ];

    const found = candidates.find((value) => {
      if (typeof value !== 'string') return false;
      const normalized = value.trim();
      if (!normalized) return false;
      if (normalized.toLowerCase() === 'unknown') return false;
      return true;
    });
    return typeof found === 'string' ? found.trim() : undefined;
  }, []);

  const nodeLayoutBox = useCallback((node: GraphNode) => (labelPlacement === 'top'
    ? instanceNodeLayoutBox(node.label, node.properties.is_primary === true)
    : computeNodeCardDimensions(wrapNodeLabelLines(node.label), Boolean(getNodeLogoUrl(node)))), [getNodeLogoUrl, labelPlacement]);

  const compactPositions = useMemo(() => {
    if (nodeSpacing === undefined || suppliedFixedLayout || bfoZones || layoutDirection || physicsEnabled) return null;
    return compactNetworkPositions(nodes.map(node => ({
      id: node.id, label: node.label, group: node.type, primary: node.properties.is_primary === true,
      ...nodeLayoutBox(node),
    })), edges, nodeSpacing);
  }, [nodes, edges, nodeSpacing, suppliedFixedLayout, bfoZones, layoutDirection, physicsEnabled, nodeLayoutBox]);

  // In the BFO zones, the buckets a connector joins fix the sides of the cards it uses (bfo-edge-rules.ts).
  const zoneSides = useMemo(() => {
    if (!bfoZones) return null;
    const byId = new Map(nodes.map(node => [node.id, node]));
    const buckets = new Map(nodes.map(node => [node.id, resolveNodeBucketKey(node, byId)]));
    return { buckets, sidesFor: edgeSides(id => buckets.get(id)) };
  }, [bfoZones, nodes]);
  const zoneLayout = useMemo(() => {
    if (!zoneSides) return null;
    const { buckets, sidesFor } = zoneSides;
    const strings = (value: unknown) => Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];
    // Subclasses sit right of their parent class in its zone, whether or not subclass edges are drawn.
    const parents = zoneParents(nodes.map(node => ({
      id: node.id, bucket: buckets.get(node.id)!, iri: typeof node.properties?.iri === 'string' ? node.properties.iri : undefined,
      equivalents: strings(node.properties?.equivalent_iris), ancestors: strings(node.properties?.ancestor_iris),
    })));
    return bfoZoneLayout(nodes.map(node => {
      const box = nodeLayoutBox(node);
      return { id: node.id, label: node.label, bucket: buckets.get(node.id)!, width: box.width, height: box.height, parent: parents.get(node.id) };
    }), edges.map(edge => {
      // Gaps between cards are sized to hold the labels drawn in them.
      const text = edgeLabelText(edge);
      return { source: edge.source, target: edge.target, labelWidth: text ? text.length * EDGE_LABEL_CHAR_WIDTH : undefined };
    }), { sidesFor });
  }, [zoneSides, nodes, edges, nodeLayoutBox]);
  zoneLayoutRef.current = zoneLayout;

  // Fetch and cache logo images as data URIs so they can be embedded in SVG.
  useEffect(() => {
    const urls = Array.from(
      new Set(
        nodes
          .map((n) => getNodeLogoUrl(n))
          .filter((u): u is string => Boolean(u))
      )
    );

    const missing = urls.filter((u) => !logoDataByUrl[u]);
    if (missing.length === 0) return;

    let cancelled = false;
    (async () => {
      const updates: Record<string, string> = {};
      await Promise.all(
        missing.map(async (url) => {
          try {
            const dataUri = await fetchLogoDataUri(url);
            if (dataUri) updates[url] = dataUri;
          } catch {
            // Ignore broken/missing logos; nodes will render without them.
          }
        })
      );
      if (cancelled) return;
      if (Object.keys(updates).length > 0) {
        setLogoDataByUrl((prev) => ({ ...prev, ...updates }));
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [getNodeLogoUrl, logoDataByUrl, nodes]);

  const toVisNode = useCallback((node: GraphNode): NetworkNode => {
    const colors = resolveBFOColor(node, nodesByIri) ?? BFO_COLORS['Entity'];
    if (processOverview || systemOverview) {
      const style = containerRef.current ? getComputedStyle(containerRef.current) : null;
      const accent = style?.getPropertyValue('--workspace-accent').trim() || '';
      const color = systemOverview ? (hexToRgb(accent) ? accent : colors.border) : node.color || colors.border;
      const primary = node.properties.is_primary === true;
      const dark = document.documentElement.classList.contains('dark');
      const surface = style?.getPropertyValue('--background-hex').trim() || (dark ? '#18181b' : '#ffffff');
      const background = systemOverview ? primary ? color : dark || node.properties.system_level === 'subsystem' ? surface : fadeHexTowardWhite(color, 0.94)
        : dark ? surface : String(node.properties.overview_fill || fadeHexTowardWhite(color, 0.92));
      const textColor = systemOverview && primary ? '#ffffff' : style?.getPropertyValue('--foreground-hex').trim() || '#18181b';
      return {
        id: node.id, label: node.label, title: getNodeTitleRef.current?.(node),
        shape: 'box', x: node.x, y: node.y, margin: { top: 8, right: 10, bottom: 8, left: 10 },
        widthConstraint: systemOverview ? { minimum: primary ? 160 : 120, maximum: primary ? 200 : 180 } : { maximum: primary ? 190 : 150 },
        font: { size: primary ? 14 : systemOverview ? 13 : 12, face: 'Inter, system-ui, sans-serif', color: textColor },
        color: { background, border: color, highlight: { background, border: color }, hover: { background, border: color } },
        borderWidth: primary ? 1.5 : 1, borderWidthSelected: 2,
        shapeProperties: { borderRadius: 0 }, shadow: false,
      };
    }
    if (labelPlacement === 'top') {
      const primary = node.properties?.is_primary === true;
      const size = primary ? INSTANCE_NODE_SIZE + 4 : INSTANCE_NODE_SIZE;
      const labelLines = wrapInstanceLabel(node.label);
      const dimmed = anyNodeSelected && node.properties?.selected !== true;
      const background = dimmed ? fadeHexTowardWhite(colors.background, 0.82) : colors.background;
      const border = dimmed ? fadeHexTowardWhite(colors.border, 0.7) : colors.border;
      const dark = document.documentElement.classList.contains('dark');
      const textColor = dimmed ? '#94a3b8' : (dark ? '#f4f4f5' : '#18181b');
      const strokeColor = dark ? '#18181b' : '#ffffff';
      const hierPos = hierarchicalPositions?.get(node.id) ?? zoneLayout?.positions.get(node.id) ?? compactPositions?.get(node.id);
      return {
        id: node.id,
        label: labelLines.join('\n'),
        title: getNodeTitleRef.current?.(node),
        shape: 'custom',
        ctxRenderer: instanceNodeCtxRenderer({ circular: circularNodes, textColor, strokeColor }),
        size,
        borderWidth: primary ? 2.5 : 2,
        borderWidthSelected: 3,
        font: {
          size: INSTANCE_NODE_FONT,
          face: 'Inter, system-ui, sans-serif',
          color: textColor,
          vadjust: instanceLabelVAdjust(size, labelLines.length),
        },
        color: {
          background,
          border,
          highlight: { background: colors.highlight, border: colors.border },
          hover: { background: colors.highlight, border: colors.border },
        },
        shadow: { enabled: true, color: 'rgba(0,0,0,0.18)', size: 4, x: 1, y: 1 },
        x: hierPos?.x ?? node.x,
        y: hierPos?.y ?? node.y,
      };
    }
    const logoUrl = getNodeLogoUrl(node);
    const labelLines = wrapNodeLabelLines(node.label);
    const logoDataUri = logoUrl ? logoDataByUrl[logoUrl] : undefined;
    const { width, height } = computeNodeCardDimensions(labelLines, Boolean(logoDataUri));
    const dimmed = anyNodeSelected && node.properties?.selected !== true;
    // De-emphasize unselected nodes by fading their colors toward white rather
    // than lowering opacity. A transparent node would reveal the edge segment
    // drawn beneath it (the line runs to the node center while only the arrow is
    // clipped to the border), making edges appear to float on top of the node.
    // Keeping the node fully opaque preserves the occlusion of that segment.
    const background = dimmed ? fadeHexTowardWhite(colors.background, 0.82) : colors.background;
    const border = dimmed ? fadeHexTowardWhite(colors.border, 0.7) : colors.border;
    const textColor = dimmed ? '#94a3b8' : '#ffffff';
    const image = nodeCardSvgDataUri({
      width,
      height,
      background,
      border,
      lines: labelLines,
      logoDataUri,
      circular: circularNodes,
      textColor,
      supersample: nodeSupersampleFactor(),
    });

    // The SVG is rasterized supersampled (larger intrinsic size), so we drive
    // the on-canvas dimensions explicitly via `size` (with useImageSize off)
    // instead of inheriting the now-oversized natural image size. vis-network
    // sets the image's smaller axis to `2 * size` and scales the larger axis by
    // the aspect ratio, so `size = min(w, h) / 2` reproduces the original
    // logical width × height regardless of the supersample factor.
    const displaySize = Math.min(width, height) / 2;

    const hierPos = hierarchicalPositions?.get(node.id) ?? zoneLayout?.positions.get(node.id) ?? compactPositions?.get(node.id);
    return {
      id: node.id,
      label: '',
      title: getNodeTitleRef.current?.(node),
      shape: 'image',
      image,
      opacity: 1,
      size: displaySize,
      shapeProperties: { useImageSize: false, interpolation: true, coordinateOrigin: 'center' },
      x: hierPos?.x ?? node.x,
      y: hierPos?.y ?? node.y,
    };
  }, [getNodeLogoUrl, logoDataByUrl, nodesByIri, hierarchicalPositions, zoneLayout, compactPositions, anyNodeSelected, circularNodes, labelPlacement, systemOverview, processOverview]);

  const toVisEdge = useCallback((edge: GraphEdge): Edge => {
    if (edge.properties?.layout_only) {
      return { id: edge.id, from: edge.source, to: edge.target, hidden: true, physics: false };
    }
    if (processOverview) {
      const color = String(edge.properties?.color || '#94a3b8');
      return {
        id: edge.id, from: edge.source, to: edge.target, label: edge.label, hidden: orthogonalEdges,
        title: t('ledgerConnection'), width: 1, dashes: [5, 5],
        color: { color, highlight: color, hover: color, opacity: 0.55 },
        arrows: { to: { enabled: true, scaleFactor: 0.35 } },
        font: { size: 9, face: 'Inter, system-ui, sans-serif', color: '#8FA0B3', align: 'top', vadjust: -4, strokeWidth: 0 },
        smooth: { enabled: true, type: 'cubicBezier', forceDirection: 'none', roundness: 0.35 },
      };
    }
    const isHierarchical = edge.properties?.relation_kind === 'is_a';
    const grouping = systemOverview && edge.properties?.relation_kind === 'system_group';
    const baseColor = grouping ? '#cbd5e1' : isHierarchical ? '#000000' : (EDGE_COLORS[edge.type] || '#94a3b8');
    const isSelected = edge.properties?.selected === true;
    const dimmed = anyEdgeSelected && !isSelected;
    const color = dimmed ? 'rgba(148,163,184,0.25)' : baseColor;
    const foreground = getComputedStyle(document.documentElement).getPropertyValue('--foreground-hex').trim() || '#18181b';
    const fontColor = dimmed ? 'rgba(100,116,139,0.35)' : foreground;
    const labelText = grouping ? undefined : edgeLabelText(edge);
    const labelBackground = document.documentElement.classList.contains('dark')
      ? '#18181b'
      : '#ffffff';
    const smoothCfg = parallelEdgeSmooth.get(edge.id) ?? { enabled: false as const };
    const baseWidth = edge.weight || (grouping ? 1 : isHierarchical ? 1 : 2);
    return {
      id: edge.id,
      from: edge.source,
      to: edge.target,
      label: labelText,
      title: grouping ? undefined : edge.type,
      hidden: orthogonalEdges,
      color: {
        color,
        highlight: baseColor,
        hover: baseColor,
        opacity: dimmed ? 0.35 : 1,
      },
      arrows: { to: { enabled: !grouping, scaleFactor: isSelected ? 1 : 0.8 } },
      font: labelText
        ? {
            size: 11,
            color: fontColor,
            face: 'Inter, sans-serif',
            // Default 'horizontal' — align 'middle' hides labels on parallel/bidirectional edges (vis-network #2278).
            background: labelBackground,
            strokeWidth: 0,
          }
        : {
            size: 11,
            color: fontColor,
            face: 'Inter, sans-serif',
            strokeWidth: 0,
          },
      smooth: smoothCfg.enabled
        ? { enabled: true, type: smoothCfg.type, roundness: smoothCfg.roundness }
        : { enabled: false, type: 'continuous', roundness: 0 },
      width: isSelected ? Math.max(baseWidth, 3) : baseWidth,
      hoverWidth: Math.max(baseWidth + 1, 3),
      selectionWidth: Math.max(baseWidth + 1, 3),
      dashes: isHierarchical,
    };
  }, [anyEdgeSelected, parallelEdgeSmooth, systemOverview, processOverview, orthogonalEdges, t]);

  const routedEdges = useMemo(() => orthogonalEdges ? edges.map(edge => ({
    id: edge.id, source: edge.source, target: edge.target, style: toVisEdge(edge),
  })) : [], [orthogonalEdges, edges, toVisEdge]);
  const zoneFrame = useMemo(() => {
    const bounds = zoneLayout && zoneBounds(zoneLayout);
    return bounds ? { left: bounds.x, top: bounds.y, right: bounds.x + bounds.width, bottom: bounds.y + bounds.height } : null;
  }, [zoneLayout]);
  const routingState = () => ({
    edges: routedEdges, selected: selectedEdgeIds, direction: layoutDirection, focus: selectedNodeId,
    sidesFor: zoneSides?.sidesFor, room: zoneLayout?.room, frame: zoneFrame,
  });
  const routingStateRef = useRef(routingState());
  routingStateRef.current = routingState();

  // Network options - simple config, let vis-network handle zoom.
  // autoResize is disabled because its synchronous resize handling triggers the
  // benign "ResizeObserver loop completed with undelivered notifications" error;
  // we observe the container ourselves and redraw inside requestAnimationFrame.
  const options: Options = {
    autoResize: false,
    height: '100%',
    width: '100%',
    nodes: {
      shape: 'image',
      borderWidth: 2,
      shadow: { enabled: true, color: 'rgba(0,0,0,0.2)', size: 5, x: 2, y: 2 },
    },
    edges: {
      width: 2,
      selectionWidth: 3,
      shadow: { enabled: true, color: 'rgba(0,0,0,0.1)', size: 3, x: 1, y: 1 },
    },
    physics: {
      enabled: true,
      solver: 'forceAtlas2Based',
      forceAtlas2Based: useBucketLayout ? {
        gravitationalConstant: -80,
        centralGravity: 0.0005,
        springLength: 200,
        springConstant: 0.04,
        damping: 0.5,
        avoidOverlap: 1,
      } : {
        gravitationalConstant: -120,
        centralGravity: 0.005,
        springLength: nodeSpacing === undefined ? 250 : DEFAULT_NODE_BOX_WIDTH + nodeSpacing,
        springConstant: 0.04,
        damping: 0.5,
        avoidOverlap: 1,
      },
      stabilization: { enabled: true, iterations: useBucketLayout ? 400 : 200, updateInterval: 25 },
      minVelocity: 0.75,
    },
    interaction: {
      hover: interactive,
      tooltipDelay: 200,
      multiselect: interactive,
      selectConnectedEdges: false,
      hoverConnectedEdges: false,
      navigationButtons: interactive,
      keyboard: { enabled: interactive, bindToWindow: false },
      // The wheel scrolls the page: the canvas pans by dragging and zooms with its controls
      // (the navigation buttons zoom whatever zoomView says).
      zoomView: false,
      dragView: interactive,
      dragNodes: interactive,
    },
    layout: {
      improvedLayout: false,
    },
  };

  // Initialize network once
  useEffect(() => {
    if (!containerRef.current) return;

    networkRef.current = new Network(
      containerRef.current,
      { nodes: nodesDataRef.current, edges: edgesDataRef.current },
      options
    );

    networkRef.current.on('click', (params) => {
      const routedEdge = orthogonalRendererRef.current?.hitTest(params.pointer.canvas);
      if (params.nodes.length > 0) {
        onNodeSelectRef.current(params.nodes[0] as string);
      } else if (routedEdge) {
        onEdgeSelectRef.current(routedEdge);
      } else if (params.edges.length > 0) {
        onEdgeSelectRef.current(params.edges[0] as string);
      } else {
        onNodeSelectRef.current(null);
        onEdgeSelectRef.current(null);
      }
    });

    networkRef.current.on('doubleClick', (params) => {
      if (params.nodes.length) {
        onNodeDoubleClickRef.current?.(params.nodes[0] as string);
        return;
      }
      const net = networkRef.current;
      const position = params.pointer?.canvas;
      if (!zoomOnDoubleClickRef.current || !net || !position) return;
      const scale = net.getScale();
      net.moveTo({
        position,
        // Make the first zoom readable from an overview, then double each step.
        // Keep the native wheel ceiling without zooming an existing view out.
        scale: Math.max(scale, Math.min(10, Math.max(1, scale * 2))),
        animation: { duration: 250, easingFunction: 'easeInOutQuad' },
      });
    });

    // A click on + or − zooms one clear step, as React Flow's controls do; vis-network
    // alone only zooms while the button is held, 2 % a frame.
    const zoomStep = (factor: number) => () => {
      const net = networkRef.current;
      if (!net) return;
      net.moveTo({ scale: Math.min(10, Math.max(0.02, net.getScale() * factor)), animation: { duration: 160, easingFunction: 'easeInOutQuad' } });
    };
    const zoomIn = zoomStep(1.25), zoomOut = zoomStep(0.8);
    const zoomInButton = containerRef.current.querySelector('.vis-zoomIn');
    const zoomOutButton = containerRef.current.querySelector('.vis-zoomOut');
    zoomInButton?.addEventListener('click', zoomIn);
    zoomOutButton?.addEventListener('click', zoomOut);

    // Observe the container and redraw inside requestAnimationFrame. Deferring
    // the resize work out of the ResizeObserver callback avoids the synchronous
    // "ResizeObserver loop completed with undelivered notifications" error.
    let rafId = 0;
    const resizeObserver = new ResizeObserver(() => {
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        const net = networkRef.current;
        const el = containerRef.current;
        if (!net || !el) return;
        const w = el.clientWidth;
        const h = el.clientHeight;
        const behavior = resizeBehaviorRef.current;
        const viewport = behavior.preserveZoomOnResize ? { scale: net.getScale(), position: net.getViewPosition() } : null;
        net.setSize(`${w}px`, `${h}px`);
        net.redraw();
        const { w: lw, h: lh } = lastContainerSizeRef.current;
        if (lw > 0 && lh > 0 && (Math.abs(w - lw) > 24 || Math.abs(h - lh) > 24)) {
          // An overview reframes the whole graph when the side panel opens or closes.
          if (behavior.overview) fitToCanvas(280);
          else if (viewport && !focusSelectedNode()) {
            const selectedPosition = behavior.selectedNodeId && nodesDataRef.current.get(behavior.selectedNodeId)
              ? net.getPositions([behavior.selectedNodeId])[behavior.selectedNodeId] : undefined;
            net.moveTo({ ...viewport, position: selectedPosition || viewport.position, animation: false });
          } else if (!viewport) fitToCanvas(300);
        }
        lastContainerSizeRef.current = { w, h };
      });
    });
    resizeObserver.observe(containerRef.current);

    return () => {
      if (rafId) cancelAnimationFrame(rafId);
      zoomInButton?.removeEventListener('click', zoomIn);
      zoomOutButton?.removeEventListener('click', zoomOut);
      resizeObserver.disconnect();
      orthogonalRendererRef.current?.destroy();
      orthogonalRendererRef.current = null;
      if (networkRef.current) {
        networkRef.current.destroy();
        networkRef.current = null;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Track if initial stabilization is done
  const isStabilizedRef = useRef(false);
  const nodePositionsRef = useRef<Map<string, { x: number; y: number }>>(new Map());
  /** Last `layoutDirection` from the nodes effect — used to detect leaving hierarchical layout. */
  const prevLayoutDirectionRef = useRef<'LR' | 'TD' | undefined>(undefined);
  /** Latest edges prop — readable in the nodes effect without adding edges to deps. */
  const edgesRef = useRef(edges);
  edgesRef.current = edges;
  /** True once the canvas has been laid out with is_a edges (level 1 placed). */
  const layoutHasIsaEdgesRef = useRef(false);
  /**
   * Mirror of the `physicsEnabled` prop, readable from inside async vis-network
   * event callbacks (`stabilizationIterationsDone`) where the closure-captured
   * prop value would be stale.
   */
  const physicsEnabledRef = useRef(physicsEnabled);
  useEffect(() => {
    physicsEnabledRef.current = physicsEnabled;
  }, [physicsEnabled]);

  // Toggle live physics on/off when the prop changes. Hierarchical layout always
  // runs with physics off (positions are baked in), so this is a no-op there.
  useEffect(() => {
    const net = networkRef.current;
    if (!net) return;
    if (layoutDirection || fixedLayout) return;
    if (physicsEnabled) {
      net.setOptions({ physics: { enabled: true } });
      return;
    }
    // Disabling: capture positions so they survive future updates / context switches.
    const positions = net.getPositions();
    Object.entries(positions).forEach(([id, pos]) => {
      nodePositionsRef.current.set(id, pos as { x: number; y: number });
    });
    net.setOptions({ physics: { enabled: false } });
  }, [physicsEnabled, layoutDirection, fixedLayout]);

  // Update nodes
  useEffect(() => {
    const prevLayoutDir = prevLayoutDirectionRef.current;
    const exitedHierarchicalLayout = prevLayoutDir !== undefined && layoutDirection === undefined;
    const spacingChanged = spacingKey !== previousSpacingKeyRef.current;

    const seenIds = new Set<string>();
    const uniqueNodes = nodes.filter((node) => {
      if (seenIds.has(node.id)) return false;
      seenIds.add(node.id);
      return true;
    });

    try {
    // Capture before replacing coordinates. A spacing change must not trigger another
    // fit-to-all, which would cancel the visible spacing change and shrink the labels.
    const spacingNetwork = networkRef.current;
    if (spacingChanged && spacingNetwork && nodesDataRef.current.length > 0) {
      const viewport = spacingViewport(
        { scale: spacingNetwork.getScale(), position: spacingNetwork.getViewPosition() },
        spacingNetwork.getPositions(), uniqueNodes.map(toVisNode),
      );
      savedFilterViewsRef.current.set(currentFilterViewKeyRef.current, viewport);
      pendingFilterViewportApplyRef.current = true;
    }
    // Detect a complete node-set replacement (graph switch): no overlap between
    // incoming nodes and the current dataset. Reset to fresh-load state so the
    // next layout path gives a proper initial arrangement instead of an
    // incremental update that clusters all new nodes together.
    if (isStabilizedRef.current && uniqueNodes.length > 0) {
      const existingSet = new Set(nodesDataRef.current.getIds() as string[]);
      const hasOverlap = existingSet.size > 0 && uniqueNodes.some((n) => existingSet.has(n.id));
      if (!hasOverlap) {
        isStabilizedRef.current = false;
        layoutHasIsaEdgesRef.current = false;
        nodePositionsRef.current.clear();
      }
    }

    if (fixedLayout) {
      const net = networkRef.current;
      net?.setOptions({ physics: { enabled: false } });
      nodesDataRef.current.clear();
      nodesDataRef.current.add(uniqueNodes.map(toVisNode));
      isStabilizedRef.current = true;
      const frame = requestAnimationFrame(() => {
        pendingFilterViewportApplyRef.current = false;
        applySavedViewportOrFit({ fitDurationMs: 300 });
      });
      return () => cancelAnimationFrame(frame);
    }

    if (layoutDirection) {
      const net = networkRef.current;
      if (net) net.setOptions({ physics: { enabled: false } });

      const incomingHasIsa = edgesRef.current.some(
        (e) => e.properties?.relation_kind === 'is_a'
      );
      const firstIsaIntroduction = incomingHasIsa && !layoutHasIsaEdgesRef.current;
      const isaRemoved = !incomingHasIsa && layoutHasIsaEdgesRef.current;
      const directionChanged =
        prevLayoutDirectionRef.current !== undefined &&
        prevLayoutDirectionRef.current !== layoutDirection;

      if (!isStabilizedRef.current || directionChanged || firstIsaIntroduction || isaRemoved || spacingChanged) {
        // Full re-layout: initial flower load, LR↔TD switch, first/last parent level.
        layoutHasIsaEdgesRef.current = incomingHasIsa;
        nodesDataRef.current.clear();
        nodesDataRef.current.add(uniqueNodes.map(toVisNode));
        if (net && uniqueNodes.length > 0) {
          if (pendingFilterViewportApplyRef.current) {
            pendingFilterViewportApplyRef.current = false;
            applySavedViewportOrFit({ fitDurationMs: 500 });
          } else {
            fitToCanvas(500);
          }
        }
        isStabilizedRef.current = true;
        return;
      }

      // Incremental update for subsequent parent levels: base nodes and previously
      // placed parents keep their current canvas positions. New parent nodes are
      // placed relative to their children's actual positions on the canvas.
      layoutHasIsaEdgesRef.current = incomingHasIsa;
      if (net) {
        const existingIds = new Set(nodesDataRef.current.getIds() as string[]);
        const incomingIds = new Set(uniqueNodes.map((n) => n.id));

        const removedIds = [...existingIds].filter((id) => !incomingIds.has(id));
        if (removedIds.length > 0) nodesDataRef.current.remove(removedIds);

        const currentPositions = net.getPositions() as Record<string, { x: number; y: number }>;

        // Build parent → children map from is_a edges (source = child, target = parent).
        const childrenOf = new Map<string, string[]>();
        for (const edge of edgesRef.current) {
          if (edge.properties?.relation_kind !== 'is_a') continue;
          const list = childrenOf.get(edge.target) ?? [];
          list.push(edge.source);
          childrenOf.set(edge.target, list);
        }

        const LEVEL_GAP = (layoutDirection === 'LR' ? LR_LEVEL_GAP : TD_LEVEL_GAP) + Math.max(0, (nodeSpacing ?? 40) - 40);

        const toUpdate: Node[] = [];
        const toAdd: Node[] = [];

        for (const node of uniqueNodes) {
          const base = toVisNode(node);
          if (existingIds.has(node.id)) {
            const pos = currentPositions[node.id];
            toUpdate.push({ ...base, x: pos?.x, y: pos?.y });
          } else {
            // New parent: place relative to its children's current canvas positions.
            const knownChildren = (childrenOf.get(node.id) ?? []).filter(
              (id) => currentPositions[id]
            );
            if (knownChildren.length > 0) {
              const avgX = knownChildren.reduce((s, id) => s + currentPositions[id].x, 0) / knownChildren.length;
              const avgY = knownChildren.reduce((s, id) => s + currentPositions[id].y, 0) / knownChildren.length;
              const minX = Math.min(...knownChildren.map((id) => currentPositions[id].x));
              const minY = Math.min(...knownChildren.map((id) => currentPositions[id].y));
              toAdd.push({
                ...base,
                x: layoutDirection === 'LR' ? minX - LEVEL_GAP : avgX,
                y: layoutDirection === 'LR' ? avgY : minY - LEVEL_GAP,
              });
            } else {
              // Fallback: place outside the current bounding box.
              const xs = Object.values(currentPositions).map((p) => p.x);
              const ys = Object.values(currentPositions).map((p) => p.y);
              toAdd.push({
                ...base,
                x: layoutDirection === 'LR' ? (xs.length ? Math.min(...xs) - LEVEL_GAP : 0) : (xs.length ? xs.reduce((s, v) => s + v, 0) / xs.length : 0),
                y: layoutDirection === 'LR' ? (ys.length ? ys.reduce((s, v) => s + v, 0) / ys.length : 0) : (ys.length ? Math.min(...ys) - LEVEL_GAP : 0),
              });
            }
          }
        }

        if (toUpdate.length > 0) nodesDataRef.current.update(toUpdate);
        if (toAdd.length > 0) {
          nodesDataRef.current.add(toAdd);
          fitToCanvas(400);
        }
        if (pendingFilterViewportApplyRef.current) {
          pendingFilterViewportApplyRef.current = false;
          applySavedViewportOrFit({ fitDurationMs: 300 });
        }
      }
      return;
    }

    // Hierarchy layout turned off: reset state and force a fresh force-directed pass.
    if (exitedHierarchicalLayout && networkRef.current) {
      isStabilizedRef.current = false;
      layoutHasIsaEdgesRef.current = false;
      nodePositionsRef.current.clear();
      networkRef.current.setOptions({ physics: { enabled: true } });
    }

    if (isStabilizedRef.current && networkRef.current) {
      // Save the latest positions for all currently displayed nodes.
      const livePositions = networkRef.current.getPositions();
      Object.entries(livePositions).forEach(([id, pos]) => {
        nodePositionsRef.current.set(id, pos as { x: number; y: number });
      });

      // Compute bounding box so new nodes (parents) appear above the existing layout.
      const yValues = Array.from(nodePositionsRef.current.values()).map((p) => p.y);
      const xValues = Array.from(nodePositionsRef.current.values()).map((p) => p.x);
      const minY = yValues.length > 0 ? Math.min(...yValues) : 0;
      const avgX = xValues.length > 0 ? xValues.reduce((s, v) => s + v, 0) / xValues.length : 0;
      const xSpread = xValues.length > 0 ? Math.max(...xValues) - Math.min(...xValues) : 600;

      const existingIds = new Set(nodesDataRef.current.getIds() as string[]);
      const incomingIds = new Set(uniqueNodes.map((n) => n.id));

      // Remove nodes that are no longer in the visible set.
      const removedIds = [...existingIds].filter((id) => !incomingIds.has(id));
      if (removedIds.length > 0) nodesDataRef.current.remove(removedIds);

      // Update existing nodes (preserving their current position) and add new ones.
      const toUpdate: Node[] = [];
      const toAdd: Node[] = [];
      let newIdx = 0;
      for (const node of uniqueNodes) {
        const base = toVisNode(node);
        const saved = nodePositionsRef.current.get(node.id);
        if (existingIds.has(node.id)) {
          // Keep current position — overwrite with saved coords to prevent vis-network drift.
          toUpdate.push({ ...base, x: saved?.x, y: saved?.y });
        } else if (saved) {
          // Node was filtered out (e.g. during class selection) — restore its last known position.
          toAdd.push({ ...base, x: saved.x, y: saved.y });
        } else {
          // Truly new node (e.g. a loaded parent): place it above existing nodes.
          const col = newIdx % 5;
          const row = Math.floor(newIdx / 5);
          const newX = avgX + (col - 2) * (xSpread / 4 + 150);
          const newY = minY - 350 - row * 180;
          toAdd.push({ ...base, x: newX, y: newY });
          newIdx++;
        }
      }
      if (toUpdate.length > 0) nodesDataRef.current.update(toUpdate);
      if (toAdd.length > 0) nodesDataRef.current.add(toAdd);
      if (pendingFilterViewportApplyRef.current && networkRef.current) {
        pendingFilterViewportApplyRef.current = false;
        requestAnimationFrame(() => applySavedViewportOrFit({ fitDurationMs: 300 }));
      }
      return;
    }

    // Initial load — full clear + add, then let physics stabilize.
    // For bucket layout: pre-position nodes near their bucket zone centre so
    // physics clusters them organically per bucket. Otherwise use a sunflower
    // spiral so physics starts from a distributed layout.
    let initPositions: Map<string, { x: number; y: number }>;
    if (useBucketLayout) {
      initPositions = computePhysicsBucketPositions(uniqueNodes);
    } else {
      const unsavedIds = uniqueNodes
        .filter((n) => !nodePositionsRef.current.has(n.id))
        .map((n) => n.id);
      initPositions = computeSpreadPositions(unsavedIds, nodeSpacing === undefined ? 300 : DEFAULT_NODE_BOX_WIDTH + nodeSpacing);
    }

    const visNodes = uniqueNodes.map((node) => {
      const baseNode = toVisNode(node);
      if (!useBucketLayout) {
        const savedPos = nodePositionsRef.current.get(node.id);
        if (savedPos) return { ...baseNode, x: savedPos.x, y: savedPos.y };
      }
      const initPos = initPositions.get(node.id);
      if (initPos) return { ...baseNode, x: initPos.x, y: initPos.y };
      return baseNode;
    });

    nodesDataRef.current.clear();
    nodesDataRef.current.add(visNodes);

    if (networkRef.current && visNodes.length > 0) {
      networkRef.current.once('stabilizationIterationsDone', () => {
        if (networkRef.current) {
          const positions = networkRef.current.getPositions();
          Object.entries(positions).forEach(([id, pos]) => {
            nodePositionsRef.current.set(id, pos as { x: number; y: number });
          });
          isStabilizedRef.current = true;
          if (!physicsEnabledRef.current) {
            networkRef.current.setOptions({ physics: { enabled: false } });
          }
          if (pendingFilterViewportApplyRef.current) {
            pendingFilterViewportApplyRef.current = false;
            applySavedViewportOrFit({ fitDurationMs: 500 });
          } else if (!focusSelectedNode()) {
            fitToCanvas(500);
          }
        }
      });
      if (exitedHierarchicalLayout) {
        networkRef.current.stabilize(200);
      }
    }
    } finally {
      prevLayoutDirectionRef.current = layoutDirection;
      previousSpacingKeyRef.current = spacingKey;
    }
  }, [nodes, toVisNode, layoutDirection, applySavedViewportOrFit, useBucketLayout, fixedLayout, focusSelectedNode, nodeSpacing, spacingKey, fitToCanvas]);

  /**
   * If no code path consumes `pendingFilterViewportApplyRef` this frame (e.g. edges-only refresh),
   * still restore viewport after the graph settles.
   */
  useEffect(() => {
    if (!pendingFilterViewportApplyRef.current) return;
    const timer = window.setTimeout(() => {
      if (
        !pendingFilterViewportApplyRef.current ||
        !networkRef.current ||
        nodesDataRef.current.length === 0
      ) {
        return;
      }
      pendingFilterViewportApplyRef.current = false;
      applySavedViewportOrFit({ fitDurationMs: 300 });
    }, 420);
    return () => clearTimeout(timer);
  }, [
    viewStateKey,
    nodes.length,
    edges.length,
    layoutDirection,
    applySavedViewportOrFit,
  ]);

  // Update edges
  useEffect(() => {
    const seenIds = new Set<string>();
    const uniqueEdges = edges.filter((edge) => {
      if (seenIds.has(edge.id)) return false;
      seenIds.add(edge.id);
      return true;
    });
    edgesDataRef.current.clear();
    edgesDataRef.current.add(uniqueEdges.map(toVisEdge));
  }, [edges, toVisEdge]);

  // BFO zones are painted under the nodes and edges, in canvas coordinates.
  const zoneBuckets = useMemo(() => Object.fromEntries(Object.entries(BFO_BUCKET_BY_TYPE).map(([type, bucket]) =>
    [type, { title: bfoBucketTag(bucket, text), color: bucket.color, border: bucket.border }])), [text]);
  const showZoneBands = bfoZonesVisible?.topLevel ?? true;
  const showZoneBuckets = bfoZonesVisible?.buckets ?? true;
  useEffect(() => {
    const net = networkRef.current;
    if (!net || !zoneLayout) return;
    const draw = (ctx: CanvasRenderingContext2D) => drawBfoZones(ctx, zoneLayout, zoneBuckets, {
      dark: document.documentElement.classList.contains('dark'),
      bands: showZoneBands,
      zones: showZoneBuckets,
    });
    net.on('beforeDrawing', draw);
    net.redraw();
    return () => {
      // The network may already be destroyed (unmount, Strict Mode remount): leave it alone then.
      if (networkRef.current !== net) return;
      net.off('beforeDrawing', draw);
      net.redraw();
    };
  }, [zoneLayout, showZoneBands, showZoneBuckets, zoneBuckets]);

  useEffect(() => {
    const net = networkRef.current, container = containerRef.current;
    if (!orthogonalEdges || !net || !container) return;
    orthogonalRendererRef.current = installOrthogonalEdges(net, container, () => routingStateRef.current);
    return () => {
      orthogonalRendererRef.current?.destroy();
      orthogonalRendererRef.current = null;
    };
  }, [orthogonalEdges]);
  useEffect(() => { if (orthogonalEdges) networkRef.current?.redraw(); }, [orthogonalEdges, routedEdges, selectedEdgeIds, zoneSides, zoneLayout]);

  // Bring selected nodes to the foreground. vis-network has no z-index and
  // draws nodes in DataSet insertion order (later = on top), drawing nodes over
  // edges. So we move ticked nodes to the end of the set — preserving their
  // current positions — whenever the selection changes, keeping an active
  // (opaque) node above its edges and the faded nodes around it.
  useEffect(() => {
    const ds = nodesDataRef.current;
    const net = networkRef.current;
    if (!net || ds.length === 0) return;
    const selectedIds = nodes
      .filter((n) => n.properties?.selected === true)
      .map((n) => n.id)
      .filter((id) => ds.get(id));
    if (selectedIds.length === 0) return;
    // Skip if the selected nodes are already the trailing (top-most) entries.
    const order = ds.getIds() as string[];
    const selSet = new Set(selectedIds);
    const tail = order.slice(order.length - selectedIds.length);
    if (tail.every((id) => selSet.has(id))) return;
    const positions = net.getPositions(selectedIds);
    const moved = selectedIds.map((id) => {
      const existing = ds.get(id) as Node;
      const pos = positions[id];
      return { ...existing, x: pos?.x ?? existing.x, y: pos?.y ?? existing.y };
    });
    ds.remove(selectedIds);
    ds.add(moved);
  }, [nodes]);

  // Recentre when the preview panel splits, stacks, or otherwise changes layout.
  // If a node is selected, focus on it instead of fitting the whole canvas.
  useEffect(() => {
    if (viewportLayoutKey === undefined) return;
    const id = selectedNodeId;
    if (id && !overview) {
      const timer = setTimeout(() => {
        const net = networkRef.current;
        if (!net || !nodesDataRef.current.get(id)) return;
        net.focus(id, {
          scale: Math.max(net.getScale(), 1.0),
          animation: { duration: 300, easingFunction: 'easeInOutQuad' },
        });
      }, 200);
      return () => clearTimeout(timer);
    }
    scheduleFitToCanvas();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewportLayoutKey, scheduleFitToCanvas]);

  // Re-run physics when stabilizeKey changes (bucket filter, relations, parents toggled).
  // Skip when in hierarchical layout — positions are already fixed.
  useEffect(() => {
    if (stabilizeKey === undefined || stabilizeKey === 0) return;
    if (!networkRef.current || layoutDirection || fixedLayout) return;
    isStabilizedRef.current = false;
    networkRef.current.setOptions({ physics: { enabled: true } });
    networkRef.current.once('stabilizationIterationsDone', () => {
      if (!networkRef.current) return;
      const positions = networkRef.current.getPositions();
      Object.entries(positions).forEach(([id, pos]) => {
        nodePositionsRef.current.set(id, pos as { x: number; y: number });
      });
      isStabilizedRef.current = true;
      if (!physicsEnabledRef.current) {
        networkRef.current.setOptions({ physics: { enabled: false } });
      }
    });
    networkRef.current.stabilize(200);
  }, [stabilizeKey, layoutDirection, fixedLayout]);

  // Compact the graph when a node is selected by reducing spring length by 15%.
  useEffect(() => {
    const net = networkRef.current;
    if (!net || layoutDirection || fixedLayout) return;
    const baseSpringLength = useBucketLayout ? 200 : nodeSpacing === undefined ? 250 : DEFAULT_NODE_BOX_WIDTH + nodeSpacing;
    net.setOptions({
      physics: {
        forceAtlas2Based: { springLength: selectedNodeId ? baseSpringLength * 0.85 : baseSpringLength },
      },
    });
  }, [selectedNodeId, useBucketLayout, layoutDirection, fixedLayout, nodeSpacing]);

  // Centre after the inspector has resized the canvas. Opted-in views also zoom
  // to a readable size; closing the inspector can still retain the viewport.
  useEffect(() => {
    if (!networkRef.current) return;

    const hadSelected = prevSelectedNodeIdRef.current !== null;
    prevSelectedNodeIdRef.current = selectedNodeId;

    // Preserve the legacy overview interaction unless centring was requested. An
    // overview only marks the node: the panel's resize refits the whole graph.
    if (overview || (fixedLayout && !focusOnSelection)) {
      if (selectedNodeId && nodesDataRef.current.get(selectedNodeId)) networkRef.current.selectNodes([selectedNodeId]);
      else networkRef.current.unselectAll();
      return;
    }

    let cancelled = false;

    if (!selectedNodeId) {
      if (preserveZoomOnSelection) { networkRef.current.unselectAll(); return; }
      // Inspector closing: re-fit the graph into the now-wider canvas.
      if (!hadSelected) return;
      requestAnimationFrame(() => {
        if (cancelled) return;
        requestAnimationFrame(() => {
          if (cancelled || !networkRef.current || nodesDataRef.current.length === 0) return;
          fitToCanvas(300);
        });
      });
      return () => { cancelled = true; };
    }

    if (!nodesDataRef.current.get(selectedNodeId)) return;
    networkRef.current.selectNodes([selectedNodeId]);

    // Wait for the canvas to finish resizing (inspector open shrinks it) before centering.
    requestAnimationFrame(() => {
      if (cancelled) return;
      requestAnimationFrame(() => {
        if (cancelled || !networkRef.current) return;
        if (focusSelectedNode()) return;
        const currentScale = networkRef.current.getScale();
        const targetScale = preserveZoomOnSelection ? currentScale : Math.max(currentScale, 1.35);
        networkRef.current.focus(selectedNodeId, {
          scale: targetScale,
          animation: { duration: 300, easingFunction: 'easeInOutQuad' },
        });
      });
    });

    return () => { cancelled = true; };
  }, [selectedNodeId, fixedLayout, preserveZoomOnSelection, focusOnSelection, focusRequestKey, focusSelectedNode, fitToCanvas, overview]);

  // "Focus node" on an overview: centre the node when asked, never on selection alone.
  useEffect(() => {
    const net = networkRef.current;
    const id = resizeBehaviorRef.current.selectedNodeId;
    if (!overview || !focusRequestKey || !net || !id || !nodesDataRef.current.get(id)) return;
    net.focus(id, { scale: Math.max(net.getScale(), 1), animation: { duration: 280, easingFunction: 'easeInOutQuad' } });
  }, [overview, focusRequestKey]);

  // The selected node and its neighbours stay; the rest fades, as on the ontology Network view.
  useEffect(() => {
    const ds = nodesDataRef.current;
    if (!ds.length) return;
    const linked = new Set<string>();
    if (selectedNodeId && ds.get(selectedNodeId)) {
      linked.add(selectedNodeId);
      for (const edge of edges) {
        if (edge.properties?.layout_only) continue;
        if (edge.source === selectedNodeId) linked.add(edge.target);
        if (edge.target === selectedNodeId) linked.add(edge.source);
      }
    }
    ds.update((ds.getIds() as string[]).map(id => ({ id, opacity: linked.size && !linked.has(id) ? 0.28 : 1 })));
    orthogonalRendererRef.current?.animate(Boolean(linked.size));
  }, [selectedNodeId, nodes, edges, orthogonalEdges]);

  // Highlight selected edges on the canvas.
  useEffect(() => {
    if (!networkRef.current) return;
    if (selectedEdgeIds.length === 0) return;
    const valid = selectedEdgeIds.filter((id) => edgesDataRef.current.get(id));
    if (valid.length === 0) return;
    networkRef.current.selectEdges(valid);
  }, [selectedEdgeIds]);

  return (
    <>
      <style jsx global>{`
        /* Canvas focus keeps keyboard navigation without framing the whole graph. */
        .vis-network:focus, .vis-network.vis-active {
          outline: none;
          box-shadow: none;
        }
        /* Style vis-network navigation buttons to match platform */
        .vis-navigation {
          position: absolute !important;
          bottom: 16px !important;
          right: 16px !important;
          left: auto !important;
          top: auto !important;
        }
        .vis-button {
          width: 32px !important;
          height: 32px !important;
          background-color: hsl(var(--card)) !important;
          border: 1px solid hsl(var(--border)) !important;
          border-radius: 0 !important;
          box-shadow: 0 1px 3px 0 rgb(0 0 0 / 0.1) !important;
          background-size: 16px 16px !important;
          background-position: center !important;
          margin: 2px !important;
          cursor: pointer !important;
        }
        .vis-button:hover {
          background-color: hsl(var(--accent)) !important;
        }
        .vis-button.vis-up, .vis-button.vis-down, 
        .vis-button.vis-left, .vis-button.vis-right {
          display: none !important; /* Hide pan buttons, keep zoom */
        }
        .vis-button.vis-zoomIn {
          background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cline x1='12' y1='5' x2='12' y2='19'%3E%3C/line%3E%3Cline x1='5' y1='12' x2='19' y2='12'%3E%3C/line%3E%3C/svg%3E") !important;
        }
        .vis-button.vis-zoomOut {
          background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cline x1='5' y1='12' x2='19' y2='12'%3E%3C/line%3E%3C/svg%3E") !important;
        }
        .vis-button.vis-zoomExtends {
          background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpolyline points='15 3 21 3 21 9'%3E%3C/polyline%3E%3Cpolyline points='9 21 3 21 3 15'%3E%3C/polyline%3E%3Cline x1='21' y1='3' x2='14' y2='10'%3E%3C/line%3E%3Cline x1='3' y1='21' x2='10' y2='14'%3E%3C/line%3E%3C/svg%3E") !important;
        }
      `}</style>
      {/* The canvas is drawn left to right in every language (#2241, D3). */}
      <div
        ref={containerRef}
        dir="ltr"
        className={cn('h-full w-full', fillContainer && 'min-h-0')}
        style={{ background: 'var(--background-hex)', ...(fillContainer ? {} : { minHeight: '400px' }) }}
      />
    </>
  );
}

export function BFOBucketFilters({
  activeBuckets,
  effectiveActiveBuckets,
  onToggle,
  nodesPerBucket,
  hiddenNodeIds,
  onNodeToggle,
}: {
  activeBuckets: Set<string>;
  effectiveActiveBuckets?: Set<string>;
  onToggle: (bucketType: string) => void;
  nodesPerBucket?: Map<string, Array<{ id: string; label: string }>>;
  hiddenNodeIds?: Set<string>;
  onNodeToggle?: (nodeId: string) => void;
}) {
  const [tooltip, setTooltip] = useState<{
    label: string;
    type: string;
    description: string;
    /** From the viewport's end edge: the tip sits before the item, toward the start of the line. */
    position: { top: number; end: number };
  } | null>(null);
  const [expandedBuckets, setExpandedBuckets] = useState<Set<string>>(new Set());
  const t = useTranslations('graph.visNetwork');
  const text = useText();

  const displayActive = effectiveActiveBuckets ?? activeBuckets;

  return (
    <div className="absolute top-4 end-4 z-10 max-h-[calc(100vh-8rem)] w-44 overflow-y-auto rounded-lg border bg-card/95 p-3 shadow-lg backdrop-blur-sm">
      <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
        {t('bfoBuckets')}
      </h4>
      <div className="flex flex-col gap-0.5">
        {BFO_BUCKET_DEFS.map((bucket) => {
          const colors = BFO_COLORS[bucket.type as keyof typeof BFO_COLORS];
          const anySelected = displayActive.size > 0;
          const isActive = displayActive.has(bucket.type);
          const bucketNodes = nodesPerBucket?.get(bucket.type) ?? [];
          const isExpanded = expandedBuckets.has(bucket.type);

          return (
            <div
              key={bucket.type}
              className={cn('rounded-md transition-all', anySelected && !isActive ? 'opacity-30' : 'opacity-100')}
            >
              <div className="flex items-center">
                <button
                  onClick={() => onToggle(bucket.type)}
                  onMouseEnter={(e) => {
                    const rect = e.currentTarget.getBoundingClientRect();
                    const itemStart = isRtlElement(e.currentTarget) ? rect.right : document.documentElement.clientWidth - rect.left;
                    setTooltip({
                      label: text(bucket.label),
                      type: text(bucket.name),
                      description: text(bucket.description),
                      position: { top: rect.top, end: itemStart + 8 },
                    });
                  }}
                  onMouseLeave={() => setTooltip(null)}
                  className="flex flex-1 items-center gap-2 rounded-md px-2 py-1 text-start text-xs hover:bg-muted"
                >
                  <div
                    className="h-3 w-3 flex-shrink-0 rounded-full"
                    style={{ backgroundColor: colors.background }}
                  />
                  <strong className="flex-1">{text(bucket.label)}</strong>
                  {bucketNodes.length > 0 && (
                    <span className="text-[10px] text-muted-foreground">{bucketNodes.length}</span>
                  )}
                </button>
                {bucketNodes.length > 0 && (
                  <button
                    onClick={() =>
                      setExpandedBuckets((prev) => {
                        const next = new Set(prev);
                        if (next.has(bucket.type)) next.delete(bucket.type);
                        else next.add(bucket.type);
                        return next;
                      })
                    }
                    className="px-1 py-1 text-muted-foreground hover:text-foreground"
                  >
                    <ChevronRight size={10} className={cn('transition-transform', isExpanded && 'rotate-90')} />
                  </button>
                )}
              </div>
              {isExpanded && bucketNodes.length > 0 && (
                <div className="ms-3 mt-0.5 space-y-0.5 border-s border-border ps-2">
                  {bucketNodes.map((node) => {
                    const isHidden = hiddenNodeIds?.has(node.id) ?? false;
                    return (
                      <label
                        key={node.id}
                        className="flex cursor-pointer items-center gap-1.5 rounded px-1 py-0.5 hover:bg-muted"
                      >
                        <input
                          type="checkbox"
                          checked={!isHidden}
                          onChange={() => onNodeToggle?.(node.id)}
                          className="h-3 w-3 cursor-pointer"
                        />
                        <span dir="auto" className="max-w-[100px] truncate text-[11px] own-direction">{node.label}</span>
                      </label>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
      </div>
      {tooltip && typeof document !== 'undefined' && createPortal(
        <div
          className="fixed z-[100] whitespace-nowrap rounded-md border border-border bg-popover px-3 py-2 text-sm shadow-lg animate-in fade-in-0 zoom-in-95 duration-100"
          style={{ top: tooltip.position.top, insetInlineEnd: tooltip.position.end }}
        >
          <p className="font-medium">{tooltip.label} <span className="font-normal text-muted-foreground">({tooltip.type})</span></p>
          <p dir="auto" className="text-xs text-muted-foreground own-direction">{tooltip.description}</p>
        </div>,
        document.body
      )}
    </div>
  );
}

// Static legend for pages that don't need interactive bucket filtering
export function BFOLegend() {
  const t = useTranslations('graph.visNetwork');
  const text = useText();
  return (
    <div className="absolute top-4 end-4 z-10 rounded-lg border bg-card/95 p-3 shadow-lg backdrop-blur-sm">
      <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
        {t('bfoBuckets')}
      </h4>
      <div className="grid grid-cols-2 gap-2">
        {BFO_BUCKET_DEFS.map((bucket) => {
          const colors = BFO_COLORS[bucket.type as keyof typeof BFO_COLORS];
          return (
            <div key={bucket.type} className="flex items-center gap-2">
              <div className="h-3 w-3 rounded-full" style={{ backgroundColor: colors.background }} />
              <span className="text-xs"><strong>{text(bucket.label)}</strong></span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
