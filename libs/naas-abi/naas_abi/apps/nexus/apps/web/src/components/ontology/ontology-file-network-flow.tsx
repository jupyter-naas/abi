'use client';

import { memo, useMemo } from 'react';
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
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { BFO_BUCKET_BY_TYPE } from '@/lib/bfo-buckets';
import type { GraphEdge, GraphNode } from '@/stores/knowledge-graph';
import { bfoZoneLayout, zoneParents, type Zone } from '@/components/graph/bfo-zone-layout';
import { bucketKey, edgeSides } from '@/components/graph/bfo-edge-rules';

const NODE_W = 168;
const NODE_H = 40;

type ClassData = { label: string; color: string; border: string; selected: boolean };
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
      className={['ontology-file-flow-node', data.selected && 'is-selected'].filter(Boolean).join(' ')}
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

/** One ontology's classes and restrictions, laid out in the BFO buckets, on React Flow. */
export function OntologyFileNetworkFlow({
  nodes: graphNodes,
  edges: graphEdges,
  zones,
  selectedNodeId,
  onSelect,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  zones: boolean;
  selectedNodeId: string | null;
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
      flowNodes.push({
        id: graphNode.id,
        type: 'ontologyClass',
        position: { x: at.x - NODE_W / 2, y: at.y - NODE_H / 2 },
        width: NODE_W,
        height: NODE_H,
        draggable: false,
        selectable: false,
        data: {
          label: graphNode.label,
          color: bucket?.color || '#9ca3af',
          border: bucket?.border || '#6b7280',
          selected: graphNode.id === selectedNodeId,
        } satisfies ClassData,
      });
    }
    const flowEdges: Edge[] = graphEdges.flatMap((edge) => {
      const from = placed.positions.get(edge.source);
      const to = placed.positions.get(edge.target);
      if (!from || !to || edge.source === edge.target) return [];
      const [sourceSide, targetSide] = linkHandles(from, to);
      return [{
        id: edge.id,
        source: edge.source,
        target: edge.target,
        sourceHandle: `${sourceSide}-out`,
        targetHandle: `${targetSide}-in`,
        type: 'smoothstep',
        label: edge.label,
      }];
    });
    return { nodes: flowNodes, edges: flowEdges };
  }, [graphNodes, graphEdges, placed, selectedNodeId, zones]);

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
        onInit={(instance) => { void instance.fitView({ padding: 0.12 }); }}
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
