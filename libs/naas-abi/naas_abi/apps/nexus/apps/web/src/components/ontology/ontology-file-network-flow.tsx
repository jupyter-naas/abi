'use client';

import { memo, useEffect, useMemo, useRef, useState } from 'react';
import {
  Background,
  Controls,
  Handle,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
  type ReactFlowInstance,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { BFO_BUCKET_BY_TYPE } from '@/lib/bfo-buckets';
import type { GraphEdge, GraphNode } from '@/stores/knowledge-graph';
import { bfoZoneLayout, zoneParents, type Zone } from '@/components/graph/bfo-zone-layout';
import { bucketKey, edgeSides } from '@/components/graph/bfo-edge-rules';

const NODE_W = 168;
const NODE_H = 40;

type ClassData = { label: string; color: string; border: string; selected: boolean; dimmed: boolean };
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
      className={['ontology-file-flow-node', data.selected && 'is-selected', data.dimmed && 'is-dimmed'].filter(Boolean).join(' ')}
      style={{ borderColor: data.selected ? undefined : data.border }}
      title={data.label}
    >
      {HANDLES.map(([id, position]) => (
        <span key={id}>
          <Handle id={`${id}-in`} type="target" position={position} className="ontology-file-flow-handle" />
          <Handle id={`${id}-out`} type="source" position={position} className="ontology-file-flow-handle" />
        </span>
      ))}
      <span className="ontology-file-flow-swatch" style={{ background: data.color }} />
      <span className="ontology-file-flow-label">{data.label}</span>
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

const nodeTypes = { ontologyClass: ClassNode, ontologyZone: ZoneNode };

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];
}

function zoneTitle(key: string): string {
  const bucket = BFO_BUCKET_BY_TYPE[key];
  if (!bucket) return key;
  return bucket.label === bucket.type ? bucket.type : `${bucket.label} · ${bucket.type}`;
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
  onSelect,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  zones: boolean;
  selectedNodeId: string | null;
  /** Bumped to center the selection again without changing it. */
  focusRequestKey?: number;
  onSelect: (nodeId: string | null) => void;
}) {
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
        height: NODE_H,
        parent: parents.get(node.id),
      })),
      graphEdges.map((edge) => ({ source: edge.source, target: edge.target, labelWidth: (edge.label || '').length * 5.3 })),
      { sidesFor: edgeSides((id) => buckets.get(id)) },
    );
    return layout;
  }, [graphNodes, graphEdges]);

  const focused = useMemo(
    () => (selectedNodeId ? new Set(relatedNodeIds(selectedNodeId, graphEdges)) : null),
    [selectedNodeId, graphEdges],
  );

  const { nodes, edges } = useMemo(() => {
    const flowNodes: Node[] = [];
    if (zones) {
      for (const zone of placed.zones) {
        const bucket = BFO_BUCKET_BY_TYPE[zone.key];
        flowNodes.push(zoneNode(zone, bucket?.border || '#d4d4d8', bucket?.color || '#a1a1aa'));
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
        position: { x: at.x - NODE_W / 2, y: at.y - NODE_H / 2 },
        width: NODE_W,
        height: NODE_H,
        draggable: false,
        selectable: false,
        zIndex: selected ? 3 : linked ? 2 : 0,
        data: {
          label: graphNode.label,
          color: bucket?.color || '#9ca3af',
          border: bucket?.border || '#6b7280',
          selected,
          dimmed: focused != null && !linked,
        } satisfies ClassData,
      });
    }
    const flowEdges: Edge[] = graphEdges.flatMap((edge) => {
      const from = placed.positions.get(edge.source);
      const to = placed.positions.get(edge.target);
      if (!from || !to || edge.source === edge.target) return [];
      const [sourceSide, targetSide] = linkHandles(from, to);
      const related = selectedNodeId != null && (edge.source === selectedNodeId || edge.target === selectedNodeId);
      const dimmed = selectedNodeId != null && !related;
      return [{
        id: edge.id,
        source: edge.source,
        target: edge.target,
        sourceHandle: `${sourceSide}-out`,
        targetHandle: `${targetSide}-in`,
        type: 'smoothstep',
        label: dimmed ? undefined : edge.label,
        zIndex: related ? 2 : 0,
        style: {
          stroke: related ? 'var(--workspace-accent, var(--color-primary))' : undefined,
          strokeWidth: related ? 1.75 : 1,
          opacity: dimmed ? 0.12 : 1,
        },
        labelStyle: { fill: 'var(--foreground-hex)', fontSize: 11 },
        labelBgStyle: { fill: '#fff', fillOpacity: 0.92 },
        labelBgPadding: [4, 2] as [number, number],
      }];
    });
    return { nodes: flowNodes, edges: flowEdges };
  }, [graphNodes, graphEdges, placed, selectedNodeId, focused, zones]);

  const instance = useRef<ReactFlowInstance | null>(null);
  const edgesRef = useRef(graphEdges);
  edgesRef.current = graphEdges;
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const flow = instance.current;
    if (!ready || !flow || !selectedNodeId) return;
    const ids = relatedNodeIds(selectedNodeId, edgesRef.current);
    void flow.fitView({
      nodes: ids.map((id) => ({ id })),
      padding: 0.28,
      duration: 280,
      maxZoom: 1.2,
    });
  }, [ready, selectedNodeId, focusRequestKey]);

  return (
    <div className="ontology-file-flow" aria-label="Ontology network">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodeClick={(_, node) => { if (node.type === 'ontologyClass') onSelect(node.id); }}
        onPaneClick={() => onSelect(null)}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable={false}
        onInit={(flow) => {
          instance.current = flow;
          setReady(true);
          if (!selectedNodeId) void flow.fitView({ padding: 0.12 });
        }}
        panOnScroll
        zoomOnScroll
        minZoom={0.08}
        maxZoom={1.6}
        proOptions={{ hideAttribution: true }}
      >
        <Background gap={18} size={1} />
        <Controls showInteractive={false} />
        <MiniMap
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

function zoneNode(zone: Zone, border: string, color: string): Node<ZoneData> {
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
    data: { title: zoneTitle(zone.key), border, fill: `${color}14` },
  };
}
