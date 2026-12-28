'use client';

/**
 * The workflow as a graph, from left to right: the columns are nodes; forward edges arc above
 * them, backward edges below. A click selects a column or an edge (the pane: the workflow);
 * the panel edits the selection. When the editor may change the workflow, a drag moves a
 * column, and a drag from a column's handle to another column connects them.
 *
 * The keys are the page's (`workflowEditorShortcuts`): the canvas carries the attribute that
 * lets them act, and brings the selection into view when it changes.
 */
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  Background,
  BackgroundVariant,
  BaseEdge,
  ConnectionMode,
  Controls,
  EdgeLabelRenderer,
  Handle,
  MarkerType,
  NodeChangeset,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
  type OnNodesChange,
} from '@xyflow/react';
import { useTranslations } from 'next-intl';
import { msg, translate, type Message } from '@/i18n/message';
import '@xyflow/react/dist/style.css';
import { cn } from '@/lib/utils';
import type { WorkflowColumn } from '@/lib/work/types';
import {
  ROLES,
  columnIndex,
  columnMarks,
  edgeFlags,
  edgeName,
  flagsColumn,
  isBackward,
  sameSelection,
  selectedColumn,
  type GraphSelection,
  type WorkflowGraph,
} from '@/lib/work/workflow-graph';
import { CANVAS_ATTRIBUTE } from '@/lib/work/workflow-keys';
import {
  NODE_WIDTH,
  PITCH,
  boxOf,
  dropIndex,
  edgeGeometry,
  initialViewport,
  nodeHeight,
  previewOrder,
  type EdgeGeometry,
} from '@/lib/work/workflow-layout';
import '@/components/graph/explorer/flow-canvas.css';
import './workflow-editor.css';

export interface WorkflowCanvasProps {
  graph: WorkflowGraph;
  /** What the panel shows: its column (or the agent's) or its edge is selected. */
  selection: GraphSelection;
  /** The element that the last refusal names. */
  flagged: GraphSelection | null;
  editable: boolean;
  onSelect: (selection: GraphSelection) => void;
  /** A double click on a column or an edge: edit it in the panel. */
  onEdit: (selection: GraphSelection) => void;
  onMove: (columnId: string, by: number) => void;
  onConnect: (from: string, to: string) => void;
}

type ColumnNodeData = { column: WorkflowColumn; marks: string[]; flagged: boolean };
type ColumnNode = Node<ColumnNodeData, 'column'>;
type FlowEdgeData = { geometry: EdgeGeometry; flags: string[]; flagged: boolean; byYou: boolean; select: () => void };
type FlowEdge = Edge<FlowEdgeData, 'flow'>;

const START_SHORT: Record<string, Message> = { on_entry: msg('work.canvas.starts.on_entry'), by_hand: msg('work.canvas.starts.by_hand'), on_landing_refusal: msg('work.canvas.starts.on_landing_refusal') };

export const edgeKey = (edge: { from: string; to: string }) => `${edge.from}->${edge.to}`;

function ColumnCard({ data, selected }: NodeProps<ColumnNode>) {
  const t = useTranslations('work.canvas');
  const { column, marks, flagged } = data;
  return (
    <div
      className={cn('work-flow-card', selected && 'work-flow-card-selected', flagged && 'work-flow-card-flagged')}
      data-column-id={column.id}
    >
      <Handle type="target" position={Position.Left} className="work-flow-handle" aria-label={t('connectTo', { label: column.label })} />
      <div className="work-flow-card-head">
        <span className="work-flow-card-label">{column.label || column.id}</span>
        <span className="work-flow-card-id">{column.id}</span>
      </div>
      <div className="work-flow-card-marks">
        {marks.map((mark) => (
          <span key={mark} className="work-flow-mark">
            {mark}
          </span>
        ))}
      </div>
      <ul className="work-flow-card-agents">
        {column.agents.length ? (
          column.agents.map((agent) => (
            <li key={agent.id} className="work-flow-agent">
              <span className="work-flow-agent-label">{agent.label || agent.id}</span>
              <span className="work-flow-agent-detail">
                {translate(ROLES.find((r) => r.role === agent.role)?.label ?? agent.role)} · {translate(START_SHORT[agent.start] ?? agent.start)}
              </span>
            </li>
          ))
        ) : (
          <li className="work-flow-agent work-flow-agent-none">{t('waitsForYou')}</li>
        )}
      </ul>
      <Handle type="source" position={Position.Right} className="work-flow-handle" aria-label={t('connectFrom', { label: column.label })} />
    </div>
  );
}

function FlowLine({ id, data, selected, markerEnd }: EdgeProps<FlowEdge>) {
  if (!data) return null;
  const { geometry, flags, flagged, byYou, select } = data;
  return (
    <>
      <BaseEdge
        id={id}
        path={geometry.path}
        markerEnd={markerEnd}
        interactionWidth={18}
        className={cn(
          'work-flow-edge',
          geometry.backward && 'work-flow-edge-back',
          byYou && 'work-flow-edge-you',
          selected && 'work-flow-edge-selected',
          flagged && 'work-flow-edge-flagged',
        )}
      />
      {flags.length > 0 && (
        <EdgeLabelRenderer>
          <button
            type="button"
            tabIndex={-1}
            onClick={select}
            className={cn(
              'nodrag nopan work-flow-edge-label',
              selected && 'work-flow-edge-label-selected',
              flagged && 'work-flow-edge-label-flagged',
            )}
            style={{ transform: `translate(-50%, -50%) translate(${geometry.labelX}px, ${geometry.labelY}px)` }}
          >
            {flags.join(' · ')}
          </button>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

const NODE_TYPES = { column: ColumnCard };
const EDGE_TYPES = { flow: FlowLine };

export function WorkflowCanvas(props: WorkflowCanvasProps) {
  return (
    <ReactFlowProvider>
      <Canvas {...props} />
    </ReactFlowProvider>
  );
}

function Canvas({ graph, selection, flagged, editable, onSelect, onEdit, onMove, onConnect }: WorkflowCanvasProps) {
  const t = useTranslations('work.canvas');
  const flow = useReactFlow<ColumnNode, FlowEdge>();
  const height = nodeHeight(graph);
  const wrapper = useRef<HTMLDivElement>(null);
  const hintId = useId();
  const dragging = useRef<string | null>(null);
  const [drop, setDrop] = useState<{ id: string; index: number } | null>(null);
  const [settled, setSettled] = useState(0);
  const columnSelected = selectedColumn(selection);

  const layout = (current: ColumnNode[]): ColumnNode[] => {
    const before = new Map(current.map((node) => [node.id, node]));
    return previewOrder(graph, drop).map((column, index) => {
      const previous = before.get(column.id);
      const agents =
        t('agentCount', { count: column.agents.length });
      return {
        ...previous,
        id: column.id,
        type: 'column' as const,
        position: dragging.current === column.id && previous ? previous.position : { x: index * PITCH, y: 0 },
        data: { column, marks: columnMarks(graph, column), flagged: flagsColumn(flagged, column.id) },
        selected: columnSelected === column.id,
        draggable: editable,
        connectable: editable,
        width: NODE_WIDTH,
        height,
        ariaLabel: t('column', { label: column.label, agents }),
      };
    });
  };
  const [nodes, setNodes] = useState<ColumnNode[]>(() => layout([]));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => setNodes(layout), [graph, drop, columnSelected, flagged, height, settled, editable]);

  const edges = useMemo<FlowEdge[]>(
    () =>
      graph.edges
        .filter((edge) => columnIndex(graph, edge.from) >= 0 && columnIndex(graph, edge.to) >= 0)
        .map((edge) => {
          const here = { kind: 'edge' as const, from: edge.from, to: edge.to };
          const flags = edgeFlags(edge);
          const backward = isBackward(graph, edge);
          const isSelected = sameSelection(selection, here);
          const isFlagged = sameSelection(flagged, here);
          return {
            id: edgeKey(edge),
            source: edge.from,
            target: edge.to,
            type: 'flow' as const,
            selected: isSelected,
            data: {
              geometry: edgeGeometry(graph, edge, height),
              flags,
              flagged: isFlagged,
              byYou: edge.by === 'you',
              select: () => onSelect(here),
            },
            markerEnd: {
              type: MarkerType.ArrowClosed,
              width: 14,
              height: 14,
              color: isFlagged
                ? 'var(--destructive-hex)'
                : isSelected
                  ? 'var(--workspace-accent, var(--color-primary))'
                  : backward
                    ? 'var(--work-flow-back)'
                    : 'var(--muted-foreground-hex)',
            },
            ariaLabel: t('edge', { name: edgeName(graph, edge), backward: String(backward), flags: flags.length ? `: ${flags.join(', ')}` : '' }),
          };
        }),
    [graph, height, selection, flagged, onSelect],
  );

  const onNodesChange: OnNodesChange<ColumnNode> = (changes) => {
    // Only sizes and drags (along the row): the page keeps the order and the selection.
    const kept = new NodeChangeset<ColumnNode>();
    for (const change of changes) {
      if (change.type === 'dimensions') kept.add(change);
      if (change.type === 'position' && change.position) kept.add({ ...change, position: { x: change.position.x, y: 0 } });
    }
    if (!kept.isEmpty()) setNodes((current) => kept.applyTo(current));
  };

  // A selection that changed (an arrow, a refusal, a column moved) comes into view.
  const target =
    selection.kind === 'edge'
      ? { kind: 'edge' as const, from: selection.from, to: selection.to }
      : columnSelected
        ? { kind: 'column' as const, id: columnSelected }
        : null;
  const targetKey = target ? (target.kind === 'edge' ? `e:${edgeKey(target)}` : `c:${target.id}`) : '';
  const order = graph.columns.map((column) => column.id).join(' ');
  useEffect(() => {
    const box = target ? boxOf(graph, target) : null;
    const shown = wrapper.current;
    if (!box || !shown?.clientWidth) return;
    const { x, y, zoom } = flow.getViewport();
    const inView =
      box.left * zoom + x >= 0 &&
      box.right * zoom + x <= shown.clientWidth &&
      box.top * zoom + y >= 0 &&
      box.bottom * zoom + y <= shown.clientHeight;
    if (!inView) void flow.setCenter((box.left + box.right) / 2, (box.top + box.bottom) / 2, { zoom, duration: 160 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targetKey, order]);

  return (
    <div
      ref={wrapper}
      className="work-flow-canvas"
      role="region"
      aria-label={t('graph')}
      aria-describedby={hintId}
      {...{ [CANVAS_ATTRIBUTE]: '' }}
      data-testid="workflow-canvas"
    >
      <p id={hintId} className="sr-only">
        {t('help', { editable: String(!!editable) })}
      </p>
      <ReactFlow<ColumnNode, FlowEdge>
        nodes={nodes}
        edges={edges}
        nodeTypes={NODE_TYPES}
        edgeTypes={EDGE_TYPES}
        onNodesChange={onNodesChange}
        onNodeClick={(_, node) => onSelect({ kind: 'column', id: node.id })}
        onNodeDoubleClick={(_, node) => onEdit({ kind: 'column', id: node.id })}
        onEdgeClick={(_, edge) => onSelect({ kind: 'edge', from: edge.source, to: edge.target })}
        onEdgeDoubleClick={(_, edge) => onEdit({ kind: 'edge', from: edge.source, to: edge.target })}
        onPaneClick={() => onSelect({ kind: 'workflow' })}
        onNodeDragStart={(_, node) => {
          dragging.current = node.id;
        }}
        onNodeDrag={(_, node) => {
          const index = dropIndex(graph, node.position.x);
          setDrop((current) => (current?.id === node.id && current.index === index ? current : { id: node.id, index }));
        }}
        onNodeDragStop={(_, node) => {
          const from = columnIndex(graph, node.id);
          const to = dropIndex(graph, node.position.x);
          dragging.current = null;
          setDrop(null);
          setSettled((n) => n + 1);
          if (to !== from) onMove(node.id, to - from);
        }}
        onConnect={({ source, target: to }) => {
          if (source && to) onConnect(source, to);
        }}
        nodesDraggable={editable}
        nodesConnectable={editable}
        connectionMode={ConnectionMode.Loose}
        connectionRadius={36}
        deleteKeyCode={null}
        selectionKeyCode={null}
        multiSelectionKeyCode={null}
        disableKeyboardA11y
        elevateNodesOnSelect={false}
        elevateEdgesOnSelect={false}
        zoomOnDoubleClick={false}
        panOnScroll
        onInit={(instance) => {
          const box = wrapper.current;
          if (box?.clientWidth) void instance.setViewport(initialViewport(graph, box.clientWidth, box.clientHeight));
        }}
        minZoom={0.3}
        maxZoom={1.6}
        proOptions={{ hideAttribution: true }}
      >
        <Background variant={BackgroundVariant.Dots} gap={20} size={1} />
        <Controls showInteractive={false} position="bottom-left" />
      </ReactFlow>
    </div>
  );
}
