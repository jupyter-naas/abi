'use client';

/**
 * The workflow as a graph: the stages four in a row, as a line that turns (`layoutOf`). A link runs
 * between the rows and at the sides, never through a stage; the links back to one stage share one
 * dotted line, whose words say what is true of each. The selected link shows its whole line and its
 * own words. A click selects a stage or a link (the pane: the workflow). When the editor may change
 * the workflow, a drag moves a stage, and a drag from a stage's handle to another connects them.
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
import '@xyflow/react/dist/style.css';
import { cn } from '@/lib/utils';
import {
  columnIndex,
  columnMarks,
  edgeFlags,
  edgeName,
  edgeOf,
  flagsColumn,
  sameSelection,
  selectedColumn,
  selectionExists,
  type GraphSelection,
  type WorkflowGraph,
} from '@/lib/work/workflow-graph';
import { CANVAS_ATTRIBUTE } from '@/lib/work/workflow-keys';
import {
  NODE_HEIGHT,
  NODE_WIDTH,
  boxOf,
  dropIndex,
  initialViewport,
  layoutOf,
  linkKey,
  pathOf,
  previewOrder,
  type LinkLabel,
} from '@/lib/work/workflow-layout';
import { linkWords, sharedLinkWords, whoShort } from '@/lib/work/workflow-words';
import '@/components/graph/explorer/flow-canvas.css';
import './workflow-editor.css';

export interface WorkflowCanvasProps {
  graph: WorkflowGraph;
  /** What the sheet shows: its stage (or the agent's) or its link is selected. */
  selection: GraphSelection;
  /** The element that the last refusal names. */
  flagged: GraphSelection | null;
  editable: boolean;
  onSelect: (selection: GraphSelection) => void;
  /** A click on a stage or a link: it opens in the sheet, and the keys stay on the graph. */
  onOpen: (selection: GraphSelection) => void;
  onMove: (columnId: string, by: number) => void;
  onConnect: (from: string, to: string) => void;
}

type StageNodeData = { label: string; id: string; who: string; marks: string[]; flagged: boolean };
type StageNode = Node<StageNodeData, 'stage'>;
type LineData = {
  path: string;
  words: string;
  label: LinkLabel;
  back: boolean;
  flagged: boolean;
  /** A trunk: what its links share. */
  trunk: boolean;
  select: () => void;
};
type LineEdge = Edge<LineData, 'line'>;

/** The stage's card in the page: where the focus goes back to. */
export const stageCard = (id: string) => document.querySelector<HTMLElement>(`.react-flow__node[data-id="${CSS.escape(id)}"]`);

function StageCard({ data, selected }: NodeProps<StageNode>) {
  const t = useTranslations('work.canvas');
  const { label, id, who, marks, flagged } = data;
  const said = marks.join(' · ');
  return (
    <div className={cn('work-flow-card', selected && 'is-selected', flagged && 'is-flagged')} data-column-id={id}>
      <Handle type="target" position={Position.Left} className="work-flow-handle" aria-label={t('connectTo', { label })} />
      <span className="work-flow-card-label" dir="auto">
        {label}
      </span>
      {who && (
        <span className="work-flow-card-line" dir="auto">
          {who}
        </span>
      )}
      {said && (
        <span className="work-flow-card-line" title={said}>
          {said}
        </span>
      )}
      <Handle type="source" position={Position.Right} className="work-flow-handle" aria-label={t('connectFrom', { label })} />
    </div>
  );
}

const PLACED: Record<LinkLabel['place'], string> = {
  on: 'translate(-50%, -50%)',
  above: 'translate(-50%, calc(-100% - 5px))',
  beside: 'translate(7px, -50%)',
};

function Line({ id, data, selected, markerEnd }: EdgeProps<LineEdge>) {
  if (!data) return null;
  const { path, words, label, back, flagged, select } = data;
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        interactionWidth={18}
        className={cn('work-flow-edge', back && 'work-flow-edge-back', selected && 'is-selected', flagged && 'is-flagged')}
      />
      {words && (
        <EdgeLabelRenderer>
          <button
            type="button"
            tabIndex={-1}
            onClick={select}
            className={cn('nodrag nopan work-flow-edge-label', selected && 'is-selected', flagged && 'is-flagged')}
            data-place={label.place}
            style={{ transform: `${PLACED[label.place]} translate(${label.x}px, ${label.y}px)` }}
          >
            {words}
          </button>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

const NODE_TYPES = { stage: StageCard };
const EDGE_TYPES = { line: Line };

export function WorkflowCanvas(props: WorkflowCanvasProps) {
  return (
    <ReactFlowProvider>
      <Canvas {...props} />
    </ReactFlowProvider>
  );
}

function Canvas({ graph, selection, flagged, editable, onSelect, onOpen, onMove, onConnect }: WorkflowCanvasProps) {
  const t = useTranslations('work.canvas');
  const flow = useReactFlow<StageNode, LineEdge>();
  const wrapper = useRef<HTMLDivElement>(null);
  const hintId = useId();
  const dragging = useRef<string | null>(null);
  const [drop, setDrop] = useState<{ id: string; index: number } | null>(null);
  const [settled, setSettled] = useState(0);
  const columnSelected = selectedColumn(selection);
  // While a stage is dragged, the others and the links show the order that a drop here gives.
  const shown = useMemo<WorkflowGraph>(() => ({ ...graph, columns: previewOrder(graph, drop) }), [graph, drop]);
  const still = useMemo(() => layoutOf(graph), [graph]);
  const layout = useMemo(() => (shown.columns === graph.columns ? still : layoutOf(shown)), [graph, shown, still]);

  const place = (current: StageNode[]): StageNode[] => {
    const before = new Map(current.map((node) => [node.id, node]));
    return shown.columns.map((column) => {
      const previous = before.get(column.id);
      const box = layout.stages.get(column.id)!;
      const label = column.label || column.id;
      return {
        ...previous,
        id: column.id,
        type: 'stage' as const,
        position: dragging.current === column.id && previous ? previous.position : { x: box.left, y: box.top },
        data: { label, id: column.id, who: whoShort(column), marks: columnMarks(graph, column), flagged: flagsColumn(flagged, column.id) },
        selected: columnSelected === column.id,
        draggable: editable,
        connectable: editable,
        width: NODE_WIDTH,
        height: NODE_HEIGHT,
        ariaLabel: t('stage', { label, agents: t('agentCount', { count: column.agents.length }) }),
      };
    });
  };
  const [nodes, setNodes] = useState<StageNode[]>(() => place([]));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => setNodes(place), [layout, columnSelected, flagged, settled, editable]);

  const edges = useMemo<LineEdge[]>(() => {
    const marker = (state: 'flagged' | 'selected' | 'quiet') => ({
      type: MarkerType.ArrowClosed,
      width: 14,
      height: 14,
      color: { flagged: 'var(--state-fail)', selected: 'var(--workspace-accent, var(--color-primary))', quiet: 'var(--muted-foreground-hex)' }[state],
    });
    const trunks = layout.trunks.map(({ to, links, lines, label }): LineEdge => {
      const chosen = links.findIndex((link) => sameSelection(selection, { kind: 'edge', ...link }));
      // The words of the selected link stand in place of the shared ones.
      const shows = links.some((link) => sameSelection(flagged, { kind: 'edge', ...link })) || chosen >= 0;
      return {
        id: `trunk->${to}`,
        source: links[0].from,
        target: to,
        type: 'line',
        focusable: false,
        data: {
          path: lines.map(pathOf).join(' '),
          words: shows ? '' : sharedLinkWords(shown, links.map((link) => edgeOf(shown, link.from, link.to)!)),
          label,
          back: true,
          flagged: false,
          trunk: true,
          // What they share is no link of its own: a click goes through them.
          select: () => onOpen({ kind: 'edge', ...links[(chosen + 1) % links.length] }),
        },
        markerEnd: marker('quiet'),
      };
    });
    const lines = layout.links.map((link): LineEdge => {
      const edge = edgeOf(shown, link.from, link.to)!;
      const here = { kind: 'edge' as const, from: link.from, to: link.to };
      const isSelected = sameSelection(selection, here);
      const isFlagged = sameSelection(flagged, here);
      const whole = isSelected || isFlagged || !link.trunk;
      const flags = edgeFlags(edge);
      const words = link.label.place === 'on' ? (link.backward || flags.length || isSelected ? linkWords(shown, edge) : '') : flags.join('\n');
      return {
        id: linkKey(edge),
        source: edge.from,
        target: edge.to,
        type: 'line',
        selected: isSelected,
        data: {
          path: pathOf(whole ? link.points : link.own),
          words: whole ? words : '',
          label: link.label,
          back: link.backward,
          flagged: isFlagged,
          trunk: false,
          select: () => onOpen(here),
        },
        markerEnd: whole ? marker(isFlagged ? 'flagged' : isSelected ? 'selected' : 'quiet') : undefined,
        ariaLabel: t('link', { name: edgeName(graph, edge), flags: flags.length ? `: ${flags.join(', ')}` : '' }),
      };
    });
    // The selected and the refused one are drawn last: their whole line shows over the others.
    const front = (edge: LineEdge) => Number(Boolean(edge.selected)) + 2 * Number(Boolean(edge.data?.flagged));
    return [...trunks, ...lines.sort((a, b) => front(a) - front(b))];
  }, [layout, shown, graph, selection, flagged, onOpen, t]);

  const onNodesChange: OnNodesChange<StageNode> = (changes) => {
    // Only sizes and drags: the page keeps the order and the selection.
    const kept = new NodeChangeset<StageNode>();
    for (const change of changes) if (change.type === 'dimensions' || change.type === 'position') kept.add(change);
    if (!kept.isEmpty()) setNodes((current) => kept.applyTo(current));
  };

  // A selection that changed (an arrow, a refusal, a stage moved) comes into view.
  const target =
    selection.kind === 'edge'
      ? { kind: 'edge' as const, from: selection.from, to: selection.to }
      : columnSelected
        ? { kind: 'column' as const, id: columnSelected }
        : null;
  const targetKey = target ? (target.kind === 'edge' ? `e:${linkKey(target)}` : `c:${target.id}`) : '';
  const order = graph.columns.map((column) => column.id).join(' ');
  useEffect(() => {
    const box = target ? boxOf(layout, target) : null;
    const seen = wrapper.current;
    if (!box || !seen?.clientWidth) return;
    const { x, y, zoom } = flow.getViewport();
    const inView =
      box.left * zoom + x >= 0 &&
      box.right * zoom + x <= seen.clientWidth &&
      box.top * zoom + y >= 0 &&
      box.bottom * zoom + y <= seen.clientHeight;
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
      // The keys act on the stage or the link that Tab reaches. A press of the mouse opens it, or drags it.
      onFocus={(event) => {
        const on = (event.target as Element).closest<HTMLElement>('.react-flow__node, .react-flow__edge');
        if (!on || !event.target.matches(':focus-visible')) return;
        const edge = graph.edges.find((each) => linkKey(each) === on.dataset.id);
        const next: GraphSelection = edge ? { kind: 'edge', from: edge.from, to: edge.to } : { kind: 'column', id: on.dataset.id ?? '' };
        const stage = selection.kind === 'edge' ? selection.from : selectedColumn(selection);
        // The focus that comes back from the sheet to its stage keeps the agent or the link that is selected.
        if (selectionExists(graph, next) && !sameSelection(next, selection) && !(next.kind === 'column' && stage === next.id)) onSelect(next);
      }}
    >
      <p id={hintId} className="sr-only">
        {t('help', { editable: String(!!editable) })}
      </p>
      <ReactFlow<StageNode, LineEdge>
        nodes={nodes}
        edges={edges}
        nodeTypes={NODE_TYPES}
        edgeTypes={EDGE_TYPES}
        onNodesChange={onNodesChange}
        onNodeClick={(_, node) => onOpen({ kind: 'column', id: node.id })}
        onEdgeClick={(_, edge) => edge.data?.select()}
        onPaneClick={() => onSelect({ kind: 'workflow' })}
        onNodeDragStart={(_, node) => {
          dragging.current = node.id;
        }}
        onNodeDrag={(_, node) => {
          const index = dropIndex(still, node.position.x, node.position.y);
          setDrop((current) => (current?.id === node.id && current.index === index ? current : { id: node.id, index }));
        }}
        onNodeDragStop={(_, node) => {
          const from = columnIndex(graph, node.id);
          const to = dropIndex(still, node.position.x, node.position.y);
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
          if (box?.clientWidth) void instance.setViewport(initialViewport(layout, box.clientWidth, box.clientHeight));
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
