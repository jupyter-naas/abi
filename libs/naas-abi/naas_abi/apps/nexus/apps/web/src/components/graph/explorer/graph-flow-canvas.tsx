'use client';

/**
 * A canvas for positioned graphs (#2023): Explore's force and radial layouts and the
 * Clusters view draw through it, on React Flow (already the ontology network's engine).
 * Nodes are cards (an individual) or discs (a cluster, sized by its individuals); edges are
 * straight, labelled when asked. Selecting dims what is not linked to the selection; with
 * `frameSelection` it hides it and frames the selection with its neighbours.
 */
import { memo, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import {
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
  type ReactFlowInstance,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import './flow-canvas.css';
import { getApiUrl } from '@/lib/config';
import { useFlowCorners } from './flow-corners';
import { FLOW_PADDING } from './flow-framing';
import type { Point } from '@/lib/graph-exploration';

export type CanvasNode = {
  id: string;
  label: string;
  detail?: string;
  /** A logo or a portrait, drawn in place of the colour swatch. */
  image?: string;
  color: string;
  border: string;
  /** A disc of this diameter (a cluster) instead of a card. */
  size?: number;
  pinned?: boolean;
  expanded?: boolean;
  /** Its border says it is not a certainty (Timeline): `maybe` dashed, `undated` dotted. */
  outline?: 'maybe' | 'undated';
};
export interface CanvasEdge {
  id: string;
  source: string;
  target: string;
  label?: string;
  /** Stroke width in pixels. */
  width?: number;
  directed?: boolean;
}

type CardData = CanvasNode & { selected: boolean; dimmed: boolean; focus: boolean };

const CENTER = { left: '50%', top: '50%', opacity: 0, width: 1, height: 1, minWidth: 0, minHeight: 0, border: 0 };

/** An API path the graph holds (`/api/...`) is read from the API; a web URL as it is. */
export function imageSource(src: string): string {
  return src.startsWith('/') ? `${getApiUrl().replace(/\/$/, '')}${src}` : src;
}

/** The individual's picture; the colour swatch when it cannot be read. */
function NodeImage({ src, color }: { src: string; color: string }) {
  const [failed, setFailed] = useState(false);
  if (failed) return <span className="graph-canvas-swatch" style={{ background: color }} />;
  // eslint-disable-next-line @next/next/no-img-element -- a picture from the graph, any host: no next/image loader
  return <img className="graph-canvas-image" src={imageSource(src)} alt="" loading="lazy" onError={() => setFailed(true)} />;
}

const CardNode = memo(function CardNode({ data }: NodeProps<Node<CardData>>) {
  const t = useTranslations('graph.flowCanvas');
  return (
    <div
      className={['graph-canvas-card', data.selected && 'is-selected', data.dimmed && 'is-dimmed', data.focus && 'is-focus'].filter(Boolean).join(' ')}
      style={{ borderColor: data.selected ? undefined : data.border }}
      data-outline={data.outline}
      title={data.detail ? `${data.label}\n${data.detail}` : data.label}
    >
      <Handle type="target" position={Position.Top} style={CENTER} isConnectable={false} />
      <Handle type="source" position={Position.Top} style={CENTER} isConnectable={false} />
      <span className="graph-canvas-card-main">
        {data.image ? <NodeImage src={data.image} color={data.color} /> : <span className="graph-canvas-swatch" style={{ background: data.color }} />}
        <span className="graph-canvas-label">{data.label}</span>
        {data.pinned ? <span className="graph-canvas-flag" title={t('pinned')}>●</span> : null}
        {data.expanded ? <span className="graph-canvas-flag" title={t('neighboursLoaded')}>+</span> : null}
      </span>
      {data.detail ? <span className="graph-canvas-detail">{data.detail}</span> : null}
    </div>
  );
});

const DiscNode = memo(function DiscNode({ data }: NodeProps<Node<CardData>>) {
  const size = data.size ?? 60;
  return (
    <div
      className={['graph-canvas-disc', data.selected && 'is-selected', data.dimmed && 'is-dimmed'].filter(Boolean).join(' ')}
      style={{ width: size, height: size, background: `color-mix(in srgb, ${data.color} 15%, var(--background-hex, #fff))`, borderColor: data.border }}
      title={data.detail ? `${data.label}\n${data.detail}` : data.label}
    >
      <Handle type="target" position={Position.Top} style={CENTER} isConnectable={false} />
      <Handle type="source" position={Position.Top} style={CENTER} isConnectable={false} />
      {data.image ? <NodeImage src={data.image} color={data.color} /> : null}
      <span className="graph-canvas-disc-label">{data.label}</span>
      {data.detail ? <span className="graph-canvas-disc-detail">{data.detail}</span> : null}
    </div>
  );
});

const nodeTypes = { card: CardNode, disc: DiscNode };
const NO_WAY: string[] = [];
const CARD_W = 180;
/** A small graph is framed at its real size, not blown up to fill the canvas. */
const FIT_MAX_ZOOM = 1;

export function GraphFlowCanvas({
  nodes,
  edges,
  positions,
  selectedId,
  focusId = null,
  showEdgeLabels,
  fitKey,
  frameSelection = false,
  way = NO_WAY,
  onSelect,
  onOpen,
  ariaLabel,
  ctrlWheelZoom = false,
  minimap = true,
}: {
  /** The small map in a corner: left out where the graph always fits (Paths). */
  minimap?: boolean;
  /** The wheel scrolls the page; Ctrl + wheel (or a pinch) zooms the canvas. */
  ctrlWheelZoom?: boolean;
  nodes: CanvasNode[];
  edges: CanvasEdge[];
  positions: Record<string, Point>;
  selectedId: string | null;
  focusId?: string | null;
  showEdgeLabels: boolean;
  /** Fits the view again when it changes (a new layout, a new seed). */
  fitKey: string;
  /** A selected node is framed with its neighbours only, not left far in the whole graph. */
  frameSelection?: boolean;
  /** Individuals that stay in sight with the selected one: the way that leads to it. */
  way?: string[];
  onSelect: (id: string | null) => void;
  /** Double click: expand an individual, drill into a cluster. */
  onOpen?: (id: string) => void;
  ariaLabel: string;
}) {
  const corners = useFlowCorners();
  const flow = useRef<ReactFlowInstance<Node<CardData>, Edge> | null>(null);
  const linked = useMemo(() => {
    if (!selectedId) return null;
    const ids = new Set([selectedId, ...way]);
    for (const edge of edges) {
      if (edge.source === selectedId) ids.add(edge.target);
      if (edge.target === selectedId) ids.add(edge.source);
    }
    return ids;
  }, [edges, selectedId, way]);
  const flowNodes = useMemo<Node<CardData>[]>(
    () =>
      nodes.map((node) => {
        const at = positions[node.id] ?? { x: 0, y: 0 };
        const disc = node.size !== undefined;
        const half = disc ? (node.size ?? 60) / 2 : CARD_W / 2;
        return {
          id: node.id,
          type: disc ? 'disc' : 'card',
          position: { x: at.x - half, y: at.y - (disc ? half : 20) },
          data: { ...node, selected: node.id === selectedId, dimmed: !!linked && !linked.has(node.id), focus: node.id === focusId },
          hidden: frameSelection && !!linked && !linked.has(node.id),
          draggable: true,
          selectable: false,
        };
      }),
    [nodes, positions, selectedId, linked, focusId, frameSelection],
  );
  const flowEdges = useMemo<Edge[]>(
    () =>
      edges.map((edge) => {
        const active = !!selectedId && (edge.source === selectedId || edge.target === selectedId || (way.includes(edge.source) && way.includes(edge.target)));
        const dimmed = !!selectedId && !active;
        return {
          id: edge.id,
          source: edge.source,
          target: edge.target,
          type: 'straight',
          label: showEdgeLabels || active ? edge.label : undefined,
          labelStyle: { fill: 'var(--foreground-hex)', fontSize: 10 },
          labelBgStyle: { fill: 'var(--background-hex)', fillOpacity: 0.9 },
          labelShowBg: true,
          markerEnd: edge.directed === false ? undefined : { type: MarkerType.ArrowClosed, width: 14, height: 14, color: active ? 'var(--workspace-accent, var(--color-primary))' : 'var(--muted-foreground-hex)' },
          style: {
            strokeWidth: edge.width ?? 1.2,
            stroke: active ? 'var(--workspace-accent, var(--color-primary))' : 'var(--muted-foreground-hex)',
            opacity: dimmed ? 0.15 : active ? 1 : 0.55,
          },
          hidden: frameSelection && dimmed,
          selectable: false,
          focusable: false,
        };
      }),
    [edges, selectedId, way, showEdgeLabels, frameSelection],
  );

  useEffect(() => {
    const id = window.setTimeout(() => void flow.current?.fitView({ padding: FLOW_PADDING.graph, duration: 250, maxZoom: FIT_MAX_ZOOM }), 30);
    return () => window.clearTimeout(id);
  }, [fitKey]);
  // Framed again when its neighbours arrive (an expansion adds them after the click).
  const linkedKey = linked ? [...linked].sort().join('|') : '';
  useEffect(() => {
    if (!frameSelection || !linkedKey) return;
    const id = window.setTimeout(
      () => void flow.current?.fitView({ nodes: linkedKey.split('|').map((node) => ({ id: node })), padding: FLOW_PADDING.selection, duration: 300, maxZoom: FIT_MAX_ZOOM }),
      60,
    );
    return () => window.clearTimeout(id);
  }, [frameSelection, linkedKey]);

  return (
    <div className="graph-flow-canvas" dir="ltr" aria-label={ariaLabel}>
      <ReactFlow
        nodes={flowNodes}
        edges={flowEdges}
        nodeTypes={nodeTypes}
        onInit={(instance) => {
          flow.current = instance;
          void instance.fitView({ padding: FLOW_PADDING.graph, maxZoom: FIT_MAX_ZOOM });
        }}
        onNodeClick={(_, node) => onSelect(node.id === selectedId ? null : node.id)}
        onNodeDoubleClick={onOpen ? (_, node) => onOpen(node.id) : undefined}
        onPaneClick={() => onSelect(null)}
        nodesConnectable={false}
        elementsSelectable={false}
        minZoom={0.05}
        maxZoom={2.5}
        proOptions={{ hideAttribution: true }}
        zoomOnDoubleClick={false}
        zoomOnScroll={!ctrlWheelZoom}
        preventScrolling={!ctrlWheelZoom}
        zoomActivationKeyCode={ctrlWheelZoom ? 'Control' : undefined}
      >
        <Controls showInteractive={false} position={corners.controls} />
        {minimap ? <MiniMap position={corners.minimap} pannable zoomable nodeColor={(node) => String((node.data as CardData | undefined)?.color ?? '#9ca3af')} /> : null}
      </ReactFlow>
    </div>
  );
}
