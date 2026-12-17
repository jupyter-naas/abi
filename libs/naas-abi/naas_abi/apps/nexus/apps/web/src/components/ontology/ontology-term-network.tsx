'use client';

import { useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { useRouter, useSearchParams } from 'next/navigation';
import { X } from 'lucide-react';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { BFO_LAYOUT_RELATIONS, buildTermGraph, filterTermGraph } from '@/lib/ontology-term-graph';
import { buildProcessGraph, PROCESS_BUCKET_DEFS, processPresentationRoute } from '@/lib/ontology-process-graph';
import { termRoute } from '@/lib/ontology-navigation';
import { termKey } from '@/lib/ontology-context';
import { ontologySpacing, spaceOntologyNodes } from '@/lib/ontology-spacing';
import { usePublishOntologySystemTree } from '@/hooks/use-ontology-system-tree';
import { OntologyNodeInspector } from './ontology-node-inspector';
import './ontology-page.css';
import './ontology-term-network.css';

const COUNT_BADGE = 'inline-flex shrink-0 items-center bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary';
const countLabel = (count: number, one: string, many: string) => `${count.toLocaleString()} ${count === 1 ? one : many}`;

const VisNetwork = dynamic(() => import('@/components/graph/vis-network').then(module => module.VisNetwork), { ssr: false });
const BFOBucketFilters = dynamic(() => import('@/components/graph/vis-network').then(module => module.BFOBucketFilters), { ssr: false });

export function OntologyTermNetwork({ term, terms, systemSidebar = false }: { term: DictionaryTerm; terms: DictionaryTerm[]; systemSidebar?: boolean }) {
  const router = useRouter(); const params = useSearchParams();
  const spacing = ontologySpacing(params?.toString() || '');
  // The BFO 7 buckets layout (the default) shows restrictions only.
  const [hierarchy, setHierarchy] = useState(BFO_LAYOUT_RELATIONS.hierarchy);
  const [restrictions, setRestrictions] = useState(BFO_LAYOUT_RELATIONS.restrictions);
  const [properties, setProperties] = useState(BFO_LAYOUT_RELATIONS.properties);
  // BFO 7 buckets by default: occurrents above continuants, one zone per bucket.
  const [layout, setLayout] = useState<'bfo' | 'network' | 'TD' | 'LR'>('bfo');
  // The zones the BFO layout is drawn in: hidden until asked for. The cards keep their places either way.
  const [zoneTopLevel, setZoneTopLevel] = useState(false);
  // Zone is on by default, as on the ontology Network view.
  const [zoneBuckets, setZoneBuckets] = useState(true);
  const [activeBuckets, setActiveBuckets] = useState<Set<string>>(new Set());
  const [hiddenNodeIds, setHiddenNodeIds] = useState<Set<string>>(new Set());
  // The BFO legend (bucket filters) is opt-in. Hiding it also drops its filters,
  // so nothing stays filtered without a visible control to undo it.
  const [showBfoLegend, setShowBfoLegend] = useState(false);
  const toggleBfoLegend = (show: boolean) => {
    if (!show) { setActiveBuckets(new Set()); setHiddenNodeIds(new Set()); }
    setShowBfoLegend(show);
  };
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [focusRequestKey, setFocusRequestKey] = useState(0);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const graph = useMemo(() => buildTermGraph(term, terms), [term, terms]);
  const processGraph = useMemo(() => systemSidebar ? buildProcessGraph(term, terms) : null, [systemSidebar, term, terms]);
  const processView = Boolean(processGraph && params?.get('processView') !== 'ontology');
  const displayedGraph = processView ? processGraph! : graph;
  const zones = !processView && layout === 'bfo';
  const relationGraph = useMemo(() => processView ? processGraph! : filterTermGraph(graph, { hierarchy, restrictions, properties }), [processView, processGraph, graph, hierarchy, restrictions, properties]);
  const visible = useMemo(() => processView ? processGraph! : filterTermGraph(graph, { hierarchy, restrictions, properties }, activeBuckets, hiddenNodeIds), [processView, processGraph, graph, hierarchy, restrictions, properties, activeBuckets, hiddenNodeIds]);
  const canvasNodes = useMemo(() => processView ? spaceOntologyNodes(visible.nodes, spacing.scale) : visible.nodes, [visible.nodes, processView, spacing.scale]);
  const nodesById = useMemo(() => new Map(displayedGraph.nodes.map(node => [node.id, node])), [displayedGraph.nodes]);
  const nodesPerBucket = useMemo(() => {
    const buckets = new Map<string, { id: string; label: string }[]>();
    for (const node of relationGraph.nodes) {
      // The term being explored stays visible while its neighbours are filtered.
      if (node.id === graph.rootId) continue;
      const entries = buckets.get(node.type) || [];
      entries.push({ id: node.id, label: node.label }); buckets.set(node.type, entries);
    }
    for (const entries of buckets.values()) entries.sort((a, b) => a.label.localeCompare(b.label));
    return buckets;
  }, [relationGraph.nodes, graph.rootId]);
  const selected = terms.find(item => termKey(item) === selectedNodeId);
  const selectedNode = visible.nodes.find(node => node.id === selectedNodeId);
  const selectedEdge = visible.edges.find(edge => edge.id === selectedEdgeId);
  // Selecting only marks the node: the whole graph stays in view. "Focus node" centres it.
  function selectNode(id: string | null) {
    setSelectedNodeId(id); setSelectedEdgeId(null);
  }
  const relationNames = [
    !zones && hierarchy ? 'subclass links' : '',
    restrictions ? 'restrictions' : '',
    properties ? 'object properties' : '',
  ].filter(Boolean);
  const joined = relationNames.length > 1 ? `${relationNames.slice(0, -1).join(', ')} and ${relationNames[relationNames.length - 1]}` : relationNames[0];
  const subject = term.type === 'relationship' ? 'This object property' : 'This class';
  const placement = zones ? ', placed in the BFO 7 buckets' : layout === 'network' ? ', laid out as a network' : layout === 'TD' ? ', top to bottom' : ', left to right';
  const shows = processView
    ? 'The ledger groupings of this process and the source connections between them.'
    : joined ? `${subject} and the terms its ${joined} connect it to${placement}.` : 'Turn on Restrictions or Object properties to draw its connections.';

  function navigate(target: DictionaryTerm, network: boolean) {
    const next = termRoute(params?.toString() || '', target);
    if (network) next.set('view', 'network');
    router.push(`?${next}`, { scroll: false });
  }
  function changePresentation(presentation: 'process' | 'ontology', nodeId?: string) {
    const node = processGraph?.nodes.find(item => item.id === nodeId);
    setSelectedNodeId(presentation === 'ontology' && nodeId ? String(node?.properties.formal_term_id || graph.rootId) : null);
    setSelectedEdgeId(null);
    router.replace(`?${processPresentationRoute(params?.toString() || '', presentation)}`, { scroll: false });
  }
  function toggleBucket(bucket: string) {
    setActiveBuckets(previous => { const next = new Set(previous); if (next.has(bucket)) next.delete(bucket); else next.add(bucket); return next; });
  }
  function toggleNode(id: string) {
    setHiddenNodeIds(previous => { const next = new Set(previous); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  }

  usePublishOntologySystemTree(systemSidebar, {
    nodes: relationGraph.nodes, edges: relationGraph.edges, selectedNodeId: selectedNode?.id || null,
    onSelect: selectNode,
    bucketDefinitions: processView ? PROCESS_BUCKET_DEFS : undefined, bucketHeading: processView ? 'Process buckets' : undefined,
    onOpen: selectNode, canOpen: id => visible.nodes.some(node => node.id === id), openLabel: 'Inspect',
  });

  return <section className="ontology-term-network" aria-label={`Network for ${term.name}`}>
    <div className="ontology-term-toolbar">
      <div className="ontology-term-head">
        <div className="flex min-w-0 items-center gap-2">
          <h1><button type="button" className="ontology-term-title" title={`Inspect ${term.name}`} aria-expanded={selectedNode?.id === graph.rootId} onClick={() => selectNode(graph.rootId)}>{term.name}</button></h1>
          {processView ? <span className={COUNT_BADGE}>{countLabel(Math.max(0, visible.nodes.length - 1), 'element', 'elements')}</span> : <>
            <span className={COUNT_BADGE}>{countLabel(visible.nodes.length, 'term', 'terms')}</span>
            <span className={COUNT_BADGE}>{countLabel(visible.edges.length, 'relation', 'relations')}</span>
          </>}
        </div>
        <p className="mt-0.5 text-sm text-muted-foreground">{shows}</p>
      </div>
      <div className="ontology-term-row">
        {processGraph && <div className="ontology-term-presentation" role="group" aria-label="Process presentation">
          <button type="button" aria-pressed={processView} onClick={() => changePresentation('process')}>Process</button>
          <button type="button" aria-pressed={!processView} onClick={() => changePresentation('ontology')}>Ontology</button>
        </div>}
        {!processView && <>
          <label className="ontology-term-layout">Layout
            <select value={layout} onChange={event => {
              const next = event.target.value as 'bfo' | 'network' | 'TD' | 'LR';
              setLayout(next);
              if (next === 'bfo') {
                setHierarchy(BFO_LAYOUT_RELATIONS.hierarchy);
                setRestrictions(BFO_LAYOUT_RELATIONS.restrictions);
                setProperties(BFO_LAYOUT_RELATIONS.properties);
              }
            }}>
              <option value="bfo">BFO 7 buckets</option>
              <option value="network">Network</option>
              <option value="TD">Top to bottom</option>
              <option value="LR">Left to right</option>
            </select>
          </label>
          <div className="flex flex-wrap items-center gap-1" role="group" aria-label="Graph">
            {zones && <button type="button" className="ontology-quick-filter" aria-pressed={zoneBuckets} title="A zone and its title for each BFO bucket: Who, What, When, Where, Why, How it is, How we know" onClick={() => setZoneBuckets(on => !on)}>Zone</button>}
            {zones && <button type="button" className="ontology-quick-filter" aria-pressed={zoneTopLevel} title="The top-level zones and their titles: Occurrents and Continuants" onClick={() => setZoneTopLevel(on => !on)}>Top level</button>}
            {!zones && <button type="button" className="ontology-quick-filter" aria-pressed={hierarchy} title="The class hierarchy and ancestors" onClick={() => setHierarchy(on => !on)}>{term.type === 'entity' ? 'SubclassOf' : 'Hierarchy'}</button>}
            <button type="button" className="ontology-quick-filter" aria-pressed={restrictions} title="Restrictions declared on this term and its ancestors" onClick={() => setRestrictions(on => !on)}>Restrictions</button>
            <button type="button" className="ontology-quick-filter" aria-pressed={properties} title="Object property domains and ranges" onClick={() => setProperties(on => !on)}>Object properties</button>
          </div>
          {!systemSidebar && <label className="ontology-term-legend" title="Show or hide the BFO 7 buckets legend and its filters">
            <input type="checkbox" checked={showBfoLegend} onChange={event => toggleBfoLegend(event.target.checked)} />BFO legend
          </label>}
        </>}
      </div>
    </div>
    <div className="ontology-term-body" onKeyDown={event => { if (event.key === 'Escape' && !event.defaultPrevented) { event.preventDefault(); selectNode(null); } }}>
    <div className="ontology-term-canvas" data-process-overview={processView || undefined}>
      <div className="ontology-term-viewport">
        <VisNetwork zoomOnDoubleClick key={`${processView ? 'process' : 'ontology'}:${layout}`} spacingKey={spacing.value} minimumAutoFitScale={zones ? 0.35 : 1} nodes={canvasNodes} edges={visible.edges} selectedNodeId={selectedNode?.id || null}
          selectedEdgeIds={selectedEdge ? [selectedEdge.id] : []}
          onNodeSelect={selectNode}
          onEdgeSelect={id => { setSelectedEdgeId(id); if (id) setSelectedNodeId(null); }}
          onNodeDoubleClick={selectNode}
          orthogonalEdges={params?.get('connectors') !== 'curved'}
          nodeSpacing={processView ? undefined : spacing.gap} fixedLayout={processView} processOverview={processView}
          layoutDirection={processView || layout === 'network' || layout === 'bfo' ? undefined : layout}
          bfoZones={zones}
          bfoZonesVisible={{ topLevel: zoneTopLevel, buckets: zoneBuckets }}
          physicsEnabled={false} fillContainer overview focusRequestKey={focusRequestKey}
          viewStateKey={processView ? `ontology:process:${graph.rootId}` : `ontology:term:${graph.rootId}:${layout}:${hierarchy}:${restrictions}:${properties}`}
        />
      </div>
      {!systemSidebar && showBfoLegend && <BFOBucketFilters activeBuckets={activeBuckets} onToggle={toggleBucket} nodesPerBucket={nodesPerBucket} hiddenNodeIds={hiddenNodeIds} onNodeToggle={toggleNode} />}
    </div>
    {selectedNode && <OntologyNodeInspector node={selectedNode} nodes={visible.nodes} edges={visible.edges} terms={terms}
      context={systemSidebar ? term : undefined} onClose={() => selectNode(null)} onSelect={selectNode}
      onOpenFullPage={target => navigate(target, false)} onFocus={() => setFocusRequestKey(value => value + 1)}
      onExplore={processView ? () => changePresentation('ontology', selectedNode.id) : selected && selectedNode.id !== graph.rootId ? () => navigate(selected, true) : undefined}
      exploreLabel={processView ? 'View ontology' : 'Explore connections'} />}
    </div>
    <div className="ontology-term-status" aria-live="polite">
      {selectedEdge ? <span title={(selectedEdge.properties?.source_files as Array<{path: string}> || []).map(file => file.path).join('\n')}>
        {nodesById.get(selectedEdge.source)?.label} → {selectedEdge.label} → {nodesById.get(selectedEdge.target)?.label}
        {selectedEdge.properties?.declaration === 'domain / range' && ' · Domain / range declaration'}
      </span> : processView ? <span title="Original ledger groupings. Ontology shows formal BFO types and relationships.">Ledger overview</span> : null}
      {selectedEdge && <button type="button" aria-label="Clear selection" onClick={() => { setSelectedNodeId(null); setSelectedEdgeId(null); }}><X size={12} /></button>}
      {!selectedNode && !selectedEdge && <span className="ontology-term-status-hint">Select a node to inspect</span>}
      {!processView && (activeBuckets.size > 0 || hiddenNodeIds.size > 0) && <button type="button" onClick={() => { setActiveBuckets(new Set()); setHiddenNodeIds(new Set()); }}>Reset filters</button>}
    </div>
  </section>;
}
