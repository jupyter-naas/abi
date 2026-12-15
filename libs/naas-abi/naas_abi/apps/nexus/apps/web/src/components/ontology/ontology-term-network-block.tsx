'use client';

/**
 * The Network block on a term page: the term and its restrictions, drawn like
 * the ontology BFO view (React Flow, focus, detail under the graph).
 */
import { useEffect, useMemo, useRef, useState } from 'react';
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
  const [zones, setZones] = useState(true);
  const [focusRequestKey, setFocusRequestKey] = useState(0);
  const block = useRef<HTMLElement>(null);
  useEffect(() => {
    const node = block.current;
    if (!selectedNodeId || !node) return;
    const scroller = node.closest('.ontology-page-body');
    if (!(scroller instanceof HTMLElement)) {
      node.scrollIntoView({ behavior: 'smooth', block: 'start' });
      return;
    }
    const top = node.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
    scroller.scrollTo({ top, behavior: 'smooth' });
  }, [selectedNodeId]);
  if (term.type !== 'entity' && term.type !== 'relationship') return null;

  const selectedNode = graph.nodes.find((node) => node.id === selectedNodeId) ?? null;
  const inspected = selectedNode ? inspectorTerm(selectedNode, terms) : undefined;
  const classCount = graph.nodes.length;
  const restrictionCount = graph.edges.length;
  const shows = term.type === 'relationship'
    ? 'This object property and the classes its restrictions join, placed in the BFO 7 buckets.'
    : 'This class and the classes its restrictions point to, placed in the BFO 7 buckets.';
  const query = basePath ? 'view=classes' : params?.toString() || '';
  const openTerm = (target: DictionaryTerm) => {
    const next = termRoute(query, target);
    next.set('browser', 'dictionary');
    router.push(`${basePath || ''}?${next}`, { scroll: false });
  };

  return (
    <section ref={block} className="ontology-context-network" aria-label={`Network for ${term.name}`}>
      <div className="ontology-context-network-head">
        <div className="min-w-0">
          <div className="flex min-w-0 items-center gap-2">
            <h2>Network</h2>
            <span className="inline-flex shrink-0 items-center bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">
              {classCount.toLocaleString()} {classCount === 1 ? 'class' : 'classes'}
            </span>
            <span className="inline-flex shrink-0 items-center bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">
              {restrictionCount.toLocaleString()} {restrictionCount === 1 ? 'restriction' : 'restrictions'}
            </span>
          </div>
          <p className="mt-0.5 text-sm text-muted-foreground">{shows}</p>
        </div>
        {graph.edges.length > 0 && (
          <button type="button" className="ontology-quick-filter" aria-pressed={zones} onClick={() => setZones((on) => !on)}>Zone</button>
        )}
      </div>
      {graph.edges.length ? (
        <>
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
          </div>
          {selectedNode && (
            <OntologyNodeInspector
              placement="below"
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
        </>
      ) : <p className="ontology-context-note">No restrictions to display.</p>}
    </section>
  );
}
