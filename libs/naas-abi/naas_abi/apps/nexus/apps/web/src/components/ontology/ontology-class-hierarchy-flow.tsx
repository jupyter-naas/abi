'use client';

import { memo, useCallback, useMemo } from 'react';
import {
  Background,
  Controls,
  Handle,
  Position,
  ReactFlow,
  type Node,
  type NodeProps,
  type Edge,
  type ReactFlowInstance,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { buildDictionaryTree, type DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { buildClassHierarchyFlow } from '@/lib/ontology-class-hierarchy-flow';
import { OntologyTopicIcon } from './ontology-topic-icon';

type ClassNodeData = {
  label: string;
  external: boolean;
  term?: DictionaryTerm;
  onOpen?: (term: DictionaryTerm) => void;
};

const ClassHierarchyNode = memo(function ClassHierarchyNode({ data }: NodeProps<Node<ClassNodeData>>) {
  const body = <>
    <OntologyTopicIcon subject={data.term || { name: data.label }} className="ontology-class-flow-icon" />
    <span className="ontology-class-flow-label">{data.label}</span>
    {data.external && <span className="ontology-class-flow-tag">import</span>}
  </>;
  return <div className={['ontology-class-flow-node', data.external && 'is-external'].filter(Boolean).join(' ')}>
    <Handle type="target" position={Position.Top} className="ontology-class-flow-handle" />
    {data.term && data.onOpen
      ? <button type="button" className="ontology-class-flow-button" title={data.term.id}
        onClick={() => data.onOpen!(data.term!)}>{body}</button>
      : <div className="ontology-class-flow-button is-static" title={data.external ? 'Declared in an imported ontology' : undefined}>{body}</div>}
    <Handle type="source" position={Position.Bottom} className="ontology-class-flow-handle" />
  </div>;
});

const nodeTypes = { classHierarchy: ClassHierarchyNode };

/** Declared classes of one ontology, as a top-down React Flow tree. */
export function OntologyClassHierarchyFlow({ terms, onOpen }: { terms: DictionaryTerm[]; onOpen: (term: DictionaryTerm) => void }) {
  const classes = useMemo(() => terms.filter((term) => term.type === 'entity'), [terms]);
  const tree = useMemo(() => buildDictionaryTree(classes), [classes]);
  const graph = useMemo(() => buildClassHierarchyFlow(tree), [tree]);

  const { nodes, edges } = useMemo(() => {
    const flowNodes: Node<ClassNodeData>[] = graph.nodes.map((node) => ({
      id: node.id,
      type: 'classHierarchy',
      position: { x: node.x, y: node.y },
      data: { label: node.name, external: node.external, term: node.term, onOpen },
      draggable: false,
      selectable: true,
    }));
    const flowEdges: Edge[] = graph.edges.map((edge) => ({
      id: edge.id,
      source: edge.source,
      target: edge.target,
      type: 'smoothstep',
      animated: false,
    }));
    return { nodes: flowNodes, edges: flowEdges };
  }, [graph, onOpen]);

  const onInit = useCallback((instance: ReactFlowInstance<Node<ClassNodeData>, Edge>) => {
    requestAnimationFrame(() => instance.fitView({ padding: 0.2 }));
  }, []);

  if (!classes.length) return <p className="ontology-dashboard-empty">This ontology declares no classes.</p>;
  if (!nodes.length) return <p className="ontology-dashboard-empty">No class hierarchy to show.</p>;

  return <div className="ontology-class-flow" aria-label="Class hierarchy">
    <ReactFlow
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      onInit={onInit}
      nodesDraggable={false}
      nodesConnectable={false}
      elementsSelectable={false}
      panOnScroll
      zoomOnScroll
      minZoom={0.35}
      maxZoom={1.5}
      proOptions={{ hideAttribution: true }}
    >
      <Background gap={16} size={1} />
      <Controls showInteractive={false} />
    </ReactFlow>
  </div>;
}