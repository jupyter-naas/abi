'use client';

/**
 * The Network block on a term page: the term and its restrictions, drawn like
 * the ontology BFO view (React Flow, focus, detail on the right).
 */
import { useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { useRouter, useSearchParams } from 'next/navigation';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { BFO_LAYOUT_RELATIONS, buildTermGraph, filterTermGraph } from '@/lib/ontology-term-graph';
import { inspectorTerm } from '@/lib/ontology-node-inspector';
import { termNetworkRoute, termRoute } from '@/lib/ontology-navigation';
import { OntologyNodeInspector } from './ontology-node-inspector';
import './ontology-context.css';
import './ontology-page.css';

const OntologyFileNetworkFlow = dynamic(
  () => import('./ontology-file-network-flow').then((mod) => mod.OntologyFileNetworkFlow),
  { ssr: false, loading: () => <p className="ontology-context-note">Loading network…</p> },
);

export function OntologyTermNetworkBlock({
  term,
  terms,
  basePath,
}: {
  term: DictionaryTerm;
  terms: DictionaryTerm[];
  basePath?: string;
}) {
  const router = useRouter();
  const params = useSearchParams();
  const graph = useMemo(() => filterTermGraph(buildTermGraph(term, terms), BFO_LAYOUT_RELATIONS), [term, terms]);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [zones, setZones] = useState(false);
  const [focusRequestKey, setFocusRequestKey] = useState(0);
  if (term.type !== 'entity' && term.type !== 'relationship') return null;

  const selectedNode = graph.nodes.find((node) => node.id === selectedNodeId) ?? null;
  const inspected = selectedNode ? inspectorTerm(selectedNode, terms) : undefined;
  const query = basePath ? 'view=classes' : params?.toString() || '';
  const openTerm = (target: DictionaryTerm) => {
    const next = termRoute(query, target);
    next.set('browser', 'dictionary');
    router.push(`${basePath || ''}?${next}`, { scroll: false });
  };

  return (
    <section className="ontology-context-network" aria-label={`Network for ${term.name}`}>
      <div className="ontology-context-network-head">
        <h2>Network <span>{graph.nodes.length} {graph.nodes.length === 1 ? 'class' : 'classes'} · {graph.edges.length} {graph.edges.length === 1 ? 'restriction' : 'restrictions'}</span></h2>
        {graph.edges.length > 0 && (
          <button type="button" className="ontology-quick-filter" aria-pressed={zones} onClick={() => setZones((on) => !on)}>Zone</button>
        )}
      </div>
      {graph.edges.length ? (
        <div className="ontology-context-network-stage">
          <div className="ontology-context-network-canvas">
            <OntologyFileNetworkFlow
              key={`${term.type}:${term.id}`}
              nodes={graph.nodes}
              edges={graph.edges}
              zones={zones}
              selectedNodeId={selectedNodeId}
              focusRequestKey={focusRequestKey}
              onSelect={setSelectedNodeId}
            />
          </div>
          {selectedNode && (
            <OntologyNodeInspector
              node={selectedNode}
              nodes={graph.nodes}
              edges={graph.edges}
              terms={terms}
              onClose={() => setSelectedNodeId(null)}
              onSelect={setSelectedNodeId}
              onOpenFullPage={openTerm}
              onFocus={() => setFocusRequestKey((key) => key + 1)}
              onExplore={inspected ? () => {
                const next = termNetworkRoute(query, inspected);
                router.push(`${basePath || ''}?${next}`, { scroll: false });
              } : undefined}
              exploreLabel="Explore network"
            />
          )}
        </div>
      ) : <p className="ontology-context-note">No restrictions to display.</p>}
    </section>
  );
}
