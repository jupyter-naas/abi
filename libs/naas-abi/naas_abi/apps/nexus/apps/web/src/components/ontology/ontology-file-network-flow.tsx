'use client';

import { memo, useEffect, useMemo, useRef, useState } from 'react';
import {
  BaseEdge,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
  type ReactFlowInstance,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import '@/components/graph/explorer/flow-canvas.css';
import { useTranslations } from 'next-intl';
import { BFO_BUCKET_BY_TYPE, bfoBucketTag } from '@/lib/bfo-buckets';
import { useText, type Text } from '@/i18n/message';
import type { GraphEdge, GraphNode } from '@/stores/knowledge-graph';
import { bfoZoneLayout, zoneParents, type Zone, type ZoneLayout } from '@/components/graph/bfo-zone-layout';
import { bucketKey, edgeSides } from '@/components/graph/bfo-edge-rules';
import { routeEdges } from '@/components/graph/orthogonal-grid-route';
import { useFlowCorners } from '@/components/graph/explorer/flow-corners';
import { FLOW_PADDING } from '@/components/graph/explorer/flow-framing';
import { routeLabel, type Box, type Point } from '@/components/graph/orthogonal-route';

const NODE_W = 168;
const NODE_H = 40;
const NODE_H_DETAIL = 56;

type ClassData = { label: string; color: string; border: string; selected: boolean; dimmed: boolean; detail: string };
type ZoneData = { title: string; border: string; fill: string };

const HANDLES: Array<[string, Position]> = [
  ['n', Position.Top],
  ['e', Position.Right],
  ['s', Position.Bottom],
  ['w', Position.Left],
];

const ClassNode = memo(function ClassNode({ data }: NodeProps<Node<ClassData>>) {
  return (
    <div
      className={['ontology-file-flow-node', data.detail && 'has-detail', data.selected && 'is-selected', data.dimmed && 'is-dimmed'].filter(Boolean).join(' ')}
      style={{ borderColor: data.selected ? undefined : data.border }}
      title={data.detail ? `${data.label}\n${data.detail}` : data.label}
    >
      {HANDLES.map(([id, position]) => (
        <span key={id}>
          <Handle id={`${id}-in`} type="target" position={position} className="ontology-file-flow-handle" />
          <Handle id={`${id}-out`} type="source" position={position} className="ontology-file-flow-handle" />
        </span>
      ))}
      <span className="ontology-file-flow-main">
        <span className="ontology-file-flow-swatch" style={{ background: data.color }} />
        <span className="ontology-file-flow-label">{data.label}</span>
      </span>
      {data.detail ? <span className="ontology-file-flow-facts">{data.detail}</span> : null}
    </div>
  );
});

const ZoneNode = memo(function ZoneNode({ data }: NodeProps<Node<ZoneData>>) {
  return (
    <div className="ontology-file-flow-zone" style={{ borderColor: data.border, background: data.fill }}>
      <span>{data.title}</span>
    </div>
  );
});

const BoundsNode = memo(function BoundsNode() {
  return <div className="ontology-file-flow-bounds" />;
});

type RouteData = { points: Point[]; labelX?: number; labelY?: number };

/** Orthogonal connector: the points already avoid the other restrictions. */
const RoutedEdge = memo(function RoutedEdge({ id, data, style, markerEnd, label }: EdgeProps<Edge<RouteData>>) {
  const points = data?.points;
  if (!points || points.length < 2) return null;
  const fallback = routeLabel(points);
  return (
    <BaseEdge
      id={id}
      path={points.map((point, index) => `${index === 0 ? 'M' : 'L'} ${point.x} ${point.y}`).join(' ')}
      style={style}
      markerEnd={markerEnd}
      interactionWidth={12}
      label={label}
      labelX={data.labelX ?? fallback.x}
      labelY={data.labelY ?? fallback.y}
      labelShowBg
      labelStyle={{ fill: 'var(--foreground-hex)', fontSize: 11 }}
      labelBgStyle={{ fill: 'var(--background-hex)', fillOpacity: 0.92 }}
      labelBgPadding={[4, 2]}
    />
  );
});

const nodeTypes = { ontologyClass: ClassNode, ontologyZone: ZoneNode, layoutBounds: BoundsNode };
const edgeTypes = { routed: RoutedEdge };

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];
}

function zoneTitle(key: string, text: (value: Text) => string): string {
  const bucket = BFO_BUCKET_BY_TYPE[key];
  return bucket ? bfoBucketTag(bucket, text) : key;
}

function linkHandles(from: { x: number; y: number }, to: { x: number; y: number }): [string, string] {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  if (Math.abs(dx) >= Math.abs(dy)) return dx >= 0 ? ['e', 'w'] : ['w', 'e'];
  return dy >= 0 ? ['s', 'n'] : ['n', 's'];
}

/** The selected class and every class a drawn restriction joins to it. */
export function relatedNodeIds(id: string, edges: GraphEdge[]): string[] {
  const ids = new Set<string>([id]);
  for (const edge of edges) {
    if (edge.source === id) ids.add(edge.target);
    if (edge.target === id) ids.add(edge.source);
  }
  return [...ids];
}

/** One ontology's classes and restrictions, laid out in the BFO buckets, on React Flow. */
export function OntologyFileNetworkFlow({
  nodes: graphNodes,
  edges: graphEdges,
  zones,
  selectedNodeId,
  focusRequestKey = 0,
  focusOnSelect = true,
  onSelect,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  zones: boolean;
  selectedNodeId: string | null;
  /** Bumped to center the selection again without changing it. */
  focusRequestKey?: number;
  /** The term page frames the selected class. The 7 buckets view keeps the whole graph and shifts it when the side panel opens. */
  focusOnSelect?: boolean;
  onSelect: (nodeId: string | null) => void;
}) {
  const t = useTranslations('shell.sidebar.ontology.entry.termNetwork');
  const text = useText();
  const corners = useFlowCorners();
  const nodeH = graphNodes.some((node) => typeof node.properties?.detail === 'string' && node.properties.detail) ? NODE_H_DETAIL : NODE_H;
  const placed = useMemo(() => {
    const buckets = new Map(graphNodes.map((node) => [node.id, bucketKey(node.type)]));
    const parents = zoneParents(graphNodes.map((node) => ({
      id: node.id,
      bucket: buckets.get(node.id)!,
      iri: typeof node.properties?.iri === 'string' ? node.properties.iri : undefined,
      equivalents: strings(node.properties?.equivalent_iris),
      ancestors: strings(node.properties?.ancestor_iris),
    })));
    const layout = bfoZoneLayout(
      graphNodes.map((node) => ({
        id: node.id,
        label: node.label,
        bucket: buckets.get(node.id)!,
        width: NODE_W,
        height: nodeH,
        parent: parents.get(node.id),
      })),
      graphEdges.map((edge) => ({ source: edge.source, target: edge.target, labelWidth: (edge.label || '').length * 5.3 })),
      { sidesFor: edgeSides((id) => buckets.get(id)) },
    );
    return layout;
  }, [graphNodes, graphEdges, nodeH]);

  const geometry = useMemo(() => {
    const buckets = new Map(graphNodes.map((node) => [node.id, bucketKey(node.type)]));
    const boxes = new Map<string, Box>();
    for (const [id, at] of placed.positions) {
      boxes.set(id, {
        left: at.x - NODE_W / 2,
        right: at.x + NODE_W / 2,
        top: at.y - nodeH / 2,
        bottom: at.y + nodeH / 2,
      });
    }
    const routes = routeEdges(
      boxes,
      graphEdges.map((edge) => ({ id: edge.id, source: edge.source, target: edge.target })),
      { sidesFor: edgeSides((id) => buckets.get(id)), room: placed.room },
    );
    const labels = spreadLabels(graphEdges.flatMap((edge) => {
      const points = routes.get(edge.id);
      if (!points || !edge.label) return [];
      return [{ id: edge.id, width: Math.ceil(edge.label.length * 6.4) + 8, height: 14, points }];
    }));
    return { routes, labels };
  }, [graphNodes, graphEdges, placed, nodeH]);

  const focused = useMemo(
    () => (selectedNodeId ? new Set(relatedNodeIds(selectedNodeId, graphEdges)) : null),
    [selectedNodeId, graphEdges],
  );

  const { nodes, edges } = useMemo(() => {
    const flowNodes: Node[] = [];
    const frame = layoutFrame(placed);
    const bounds = frame ? boundsWithLabels(frame, geometry.labels) : null;
    if (bounds) flowNodes.push({
      id: 'layout-bounds',
      type: 'layoutBounds',
      position: { x: bounds.x, y: bounds.y },
      width: bounds.width,
      height: bounds.height,
      style: { width: bounds.width, height: bounds.height, pointerEvents: 'none' },
      zIndex: -2,
      draggable: false,
      selectable: false,
      focusable: false,
      data: {},
    });
    if (zones) {
      for (const zone of placed.zones) {
        const bucket = BFO_BUCKET_BY_TYPE[zone.key];
        flowNodes.push(zoneNode(zone, bucket?.border || '#d4d4d8', bucket?.color || '#a1a1aa', text));
      }
    }
    for (const graphNode of graphNodes) {
      const at = placed.positions.get(graphNode.id);
      if (!at) continue;
      const bucket = BFO_BUCKET_BY_TYPE[graphNode.type];
      const selected = graphNode.id === selectedNodeId;
      const linked = focused?.has(graphNode.id) ?? false;
      flowNodes.push({
        id: graphNode.id,
        type: 'ontologyClass',
        position: { x: at.x - NODE_W / 2, y: at.y - nodeH / 2 },
        width: NODE_W,
        height: nodeH,
        draggable: false,
        selectable: false,
        zIndex: selected ? 3 : linked ? 2 : 0,
        data: {
          label: graphNode.label,
          color: bucket?.color || '#9ca3af',
          border: bucket?.border || '#6b7280',
          selected,
          dimmed: focused != null && !linked,
          detail: typeof graphNode.properties?.detail === 'string' ? graphNode.properties.detail : '',
        } satisfies ClassData,
      });
    }
    const flowEdges: Edge[] = graphEdges.flatMap((edge) => {
      const from = placed.positions.get(edge.source);
      const to = placed.positions.get(edge.target);
      if (!from || !to) return [];
      const points = geometry.routes.get(edge.id);
      const spot = geometry.labels.get(edge.id);
      const [sourceSide, targetSide] = linkHandles(from, to);
      const related = selectedNodeId != null && (edge.source === selectedNodeId || edge.target === selectedNodeId);
      const dimmed = selectedNodeId != null && !related;
      const stroke = related ? 'var(--workspace-accent, var(--color-primary))' : 'var(--muted-foreground-hex, #71717a)';
      return [{
        id: edge.id,
        source: edge.source,
        target: edge.target,
        sourceHandle: points ? undefined : `${sourceSide}-out`,
        targetHandle: points ? undefined : `${targetSide}-in`,
        type: points ? 'routed' : 'smoothstep',
        data: points ? { points, labelX: spot?.x, labelY: spot?.y } : undefined,
        animated: related,
        markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16, color: stroke },
        label: dimmed ? undefined : edge.label,
        zIndex: related ? 2 : 0,
        style: {
          stroke,
          strokeWidth: related ? 1.75 : 1.25,
          opacity: dimmed ? 0.28 : 1,
        },
        labelStyle: { fill: 'var(--foreground-hex)', fontSize: 11 },
        labelBgStyle: { fill: '#fff', fillOpacity: 0.92 },
        labelBgPadding: [4, 2] as [number, number],
      }];
    });
    return { nodes: flowNodes, edges: flowEdges };
  }, [graphNodes, graphEdges, placed, geometry, selectedNodeId, focused, zones, text]);

  const instance = useRef<ReactFlowInstance | null>(null);
  const canvas = useRef<HTMLDivElement>(null);
  const edgesRef = useRef(graphEdges);
  edgesRef.current = graphEdges;
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const flow = instance.current;
    if (!ready || !flow || !selectedNodeId || !focusOnSelect) return;
    const ids = relatedNodeIds(selectedNodeId, edgesRef.current);
    void flow.fitView({
      nodes: ids.map((id) => ({ id })),
      padding: FLOW_PADDING.selection,
      duration: 280,
      maxZoom: 1.2,
    });
  }, [ready, selectedNodeId, focusRequestKey, focusOnSelect]);
  useEffect(() => {
    const el = canvas.current;
    if (!el || focusOnSelect) return;
    let width = el.clientWidth;
    const observer = new ResizeObserver(() => {
      const next = el.clientWidth;
      if (Math.abs(next - width) < 2) return;
      width = next;
      const flow = instance.current;
      const bounds = flow?.getNode('layout-bounds');
      if (!flow) return;
      void flow.fitView(bounds ? { padding: FLOW_PADDING.buckets, nodes: [bounds], duration: 280 } : { padding: FLOW_PADDING.graph, duration: 280 });
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [focusOnSelect, ready]);

  return (
    <div ref={canvas} className="ontology-file-flow" dir="ltr" aria-label={t('flowLabel')}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onNodeClick={(_, node) => { if (node.type === 'ontologyClass') onSelect(node.id); }}
        onPaneClick={() => onSelect(null)}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable={false}
        onInit={(flow) => {
          instance.current = flow;
          setReady(true);
          if (!selectedNodeId) void flow.fitView({ padding: FLOW_PADDING.buckets, nodes: [{ id: 'layout-bounds' }] });
        }}
        panOnScroll={false}
        zoomOnScroll={false}
        preventScrolling={false}
        minZoom={0.08}
        maxZoom={1.6}
        proOptions={{ hideAttribution: true }}
      >
        <Controls showInteractive={false} position={corners.controls} />
        <MiniMap
          position={corners.minimap}
          pannable
          zoomable
          ariaLabel="Network minimap"
          nodeColor={(node) => node.type === 'ontologyClass' ? (node.data as ClassData).color : 'transparent'}
          nodeStrokeColor={(node) => node.type === 'ontologyClass' ? '#ffffff' : 'transparent'}
          maskColor="rgb(244 244 245 / 72%)"
        />
      </ReactFlow>
    </div>
  );
}

type PlacedLabel = { x: number; y: number; width: number; height: number };

/** Keep each label on its connector, sliding along the longest run until it clears the others. */
function spreadLabels(items: { id: string; width: number; height: number; points: Point[] }[]): Map<string, PlacedLabel> {
  const placed: (PlacedLabel & { id: string })[] = [];
  const hits = (x: number, y: number, width: number, height: number) => placed.some((label) =>
    Math.abs(label.x - x) < (label.width + width) / 2 + 6 && Math.abs(label.y - y) < (label.height + height) / 2 + 4);
  const ordered = [...items].sort((a, b) => routeLabel(a.points).y - routeLabel(b.points).y || routeLabel(a.points).x - routeLabel(b.points).x);
  for (const item of ordered) {
    const at = routeLabel(item.points);
    let best = 1;
    for (let i = 2; i < item.points.length; i += 1) {
      const previous = Math.hypot(item.points[best].x - item.points[best - 1].x, item.points[best].y - item.points[best - 1].y);
      const next = Math.hypot(item.points[i].x - item.points[i - 1].x, item.points[i].y - item.points[i - 1].y);
      if (next > previous) best = i;
    }
    const runA = item.points[best - 1], runB = item.points[best];
    const horizontal = Math.abs(runA.y - runB.y) < 1;
    const lo = horizontal ? Math.min(runA.x, runB.x) : Math.min(runA.y, runB.y);
    const hi = horizontal ? Math.max(runA.x, runB.x) : Math.max(runA.y, runB.y);
    let x = at.x, y = at.y;
    let found = !hits(x, y, item.width, item.height);
    for (let step = 1; step <= 24 && !found; step += 1) {
      for (const sign of [1, -1]) {
        const delta = sign * step * 12;
        const nx = horizontal ? Math.min(hi, Math.max(lo, at.x + delta)) : at.x;
        const ny = horizontal ? at.y : Math.min(hi, Math.max(lo, at.y + delta));
        if (!hits(nx, ny, item.width, item.height)) { x = nx; y = ny; found = true; break; }
      }
    }
    if (!found) {
      x = at.x;
      y = at.y;
      do { y += item.height + 6; } while (hits(x, y, item.width, item.height));
    }
    placed.push({ id: item.id, x, y, width: item.width, height: item.height });
  }
  return new Map(placed.map(({ id, ...spot }) => [id, spot]));
}

function boundsWithLabels(
  frame: { x: number; y: number; width: number; height: number },
  labels: Map<string, PlacedLabel>,
) {
  let left = frame.x, top = frame.y, right = frame.x + frame.width, bottom = frame.y + frame.height;
  for (const spot of labels.values()) {
    left = Math.min(left, spot.x - spot.width / 2 - 8);
    top = Math.min(top, spot.y - spot.height / 2 - 8);
    right = Math.max(right, spot.x + spot.width / 2 + 8);
    bottom = Math.max(bottom, spot.y + spot.height / 2 + 8);
  }
  return { x: left, y: top, width: right - left, height: bottom - top };
}

function layoutFrame(layout: ZoneLayout): { x: number; y: number; width: number; height: number } | null {
  if (!layout.bands.length) return null;
  return {
    x: 0,
    y: 0,
    width: Math.max(...layout.bands.map((band) => band.x + band.width)),
    height: Math.max(...layout.bands.map((band) => band.y + band.height)),
  };
}

function zoneNode(zone: Zone, border: string, color: string, text: (value: Text) => string): Node<ZoneData> {
  return {
    id: `zone:${zone.key}`,
    type: 'ontologyZone',
    position: { x: zone.x, y: zone.y },
    width: zone.width,
    height: zone.height,
    style: { width: zone.width, height: zone.height, pointerEvents: 'none' },
    zIndex: -1,
    draggable: false,
    selectable: false,
    focusable: false,
    data: { title: zoneTitle(zone.key, text), border, fill: `color-mix(in srgb, ${color} 16%, transparent)` },
  };
}
