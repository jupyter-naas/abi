'use client';

import { useMemo, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import type { GraphEdge, GraphNode } from '@/stores/knowledge-graph';
import { ArrowUpRight } from 'lucide-react';
import { individualHref } from '@/lib/graph-instance-browser';
import { explorerQuery } from '@/lib/graph-explorer';
import { instanceDomainGraph, instanceDomainRelationsKey, type InstanceRelation } from '@/lib/detail-network';
import { BFO_LAYOUT_RELATIONS, buildTermGraph, filterTermGraph } from '@/lib/ontology-term-graph';
import { termNetworkRoute, termRoute } from '@/lib/ontology-navigation';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { INSTANCE_EGO_NODE_SPACING, InstanceNetworkCanvas } from './instance-network-canvas';
import './detail-network.css';

export function DetailNetwork({
  nodes,
  edges,
  selectedNodeId,
  onNodeSelect,
  onNodeDoubleClick,
  viewStateKey,
  layout = 'preview',
  searchPlaceholder,
  onOpen,
  bfoZones = false,
  ontologyCards = false,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedNodeId: string | null;
  onNodeSelect: (id: string | null) => void;
  onNodeDoubleClick?: (id: string) => void;
  viewStateKey: string;
  layout?: 'preview' | 'page';
  searchPlaceholder?: string;
  onOpen?: () => void;
  bfoZones?: boolean;
  ontologyCards?: boolean;
}) {
  const t = useTranslations('graph.detailNetwork');
  const tc = useTranslations('common');
  const pin = layout === 'preview';
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const nodesById = useMemo(() => new Map(nodes.map(node => [node.id, node])), [nodes]);
  const edge = pin ? undefined : edges.find(item => item.id === selectedEdgeId);
  return (
    <div className="graph-detail-network" data-layout={layout} aria-label={tc('network')}>
      <div className="graph-detail-network-canvas">
        <InstanceNetworkCanvas
          nodes={nodes}
          edges={edges}
          selectedNodeId={pin ? null : selectedNodeId}
          selectedEdgeIds={edge ? [edge.id] : []}
          onNodeSelect={id => { setSelectedEdgeId(null); onNodeSelect(id); }}
          onEdgeSelect={id => setSelectedEdgeId(id)}
          onNodeDoubleClick={pin ? undefined : onNodeDoubleClick}
          viewStateKey={viewStateKey}
          toolbar={layout === 'page'}
          searchPlaceholder={searchPlaceholder}
          nodeSpacing={INSTANCE_EGO_NODE_SPACING}
          minimumAutoFitScale={layout === 'page' ? 0.35 : 0.2}
          focusOnSelection={false}
          interactive={!pin}
          bfoZones={bfoZones}
          ontologyCards={ontologyCards}
        />
        {onOpen && (
          <button type="button" className="graph-detail-network-open" onClick={onOpen} aria-label={t('open')} title={t('open')}>
            <span>
              <ArrowUpRight size={12} />
            </span>
          </button>
        )}
      </div>
      {edge && <div className="graph-detail-network-relation" role="status">
        <span>{nodesById.get(edge.source)?.label} → {edge.label} → {nodesById.get(edge.target)?.label}</span>
        <button type="button" aria-label={t('closeRelationship')} onClick={() => setSelectedEdgeId(null)}>×</button>
      </div>}
    </div>
  );
}

export function InstanceDetailNetwork({
  uri,
  label,
  classLabel,
  relations,
  workspaceId,
  graphUri,
  layout = 'preview',
}: {
  uri: string;
  label: string;
  classLabel?: string;
  relations: InstanceRelation[];
  workspaceId: string;
  graphUri: string;
  layout?: 'preview' | 'page';
}) {
  const t = useTranslations('graph.detailNetwork');
  const router = useRouter();
  const query = useSearchParams().toString();
  const relationsKey = instanceDomainRelationsKey(relations);
  const graph = useMemo(
    () => instanceDomainGraph({ uri, label, class_label: classLabel }, relations),
    // Payload identity, not the array the parent reallocates on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [uri, label, classLabel, relationsKey],
  );
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  if (!graph.edges.length) {
    return layout === 'page'
      ? <p className="graph-detail-network-status" role="status">{t('noConnections')}</p>
      : null;
  }
  const open = (id: string) => {
    if (id === graph.rootId) return;
    router.push(individualHref(workspaceId, graphUri, '', id));
  };
  const openNetworkTab = () => {
    router.replace(`?${explorerQuery(query, { view: 'network' })}`, { scroll: false });
  };
  return (
    <DetailNetwork
      nodes={graph.nodes}
      edges={graph.edges}
      selectedNodeId={selectedNodeId}
      onNodeSelect={setSelectedNodeId}
      onNodeDoubleClick={open}
      viewStateKey={`instance:${graphUri}:${uri}:${layout}`}
      layout={layout}
      onOpen={layout === 'preview' ? openNetworkTab : undefined}
    />
  );
}

/**
 * Details pin / Open Network preview: the Network page's default view (BFO 7
 * buckets, restrictions only, zones hidden). Fullscreen ontology Network uses
 * OntologyTermNetwork (View → Connectors).
 */
export function TermDetailNetwork({
  term,
  terms,
  basePath,
  layout = 'preview',
}: {
  term: DictionaryTerm;
  terms: DictionaryTerm[];
  basePath?: string;
  layout?: 'preview' | 'page';
}) {
  const t = useTranslations('graph.detailNetwork');
  const router = useRouter();
  const params = useSearchParams();
  const graph = useMemo(() => filterTermGraph(buildTermGraph(term, terms), BFO_LAYOUT_RELATIONS), [term, terms]);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  if (!graph.edges.length) {
    return layout === 'page'
      ? <div className="graph-detail-network-page"><p className="graph-detail-network-status" role="status">{t('noConnections')}</p></div>
      : <p className="ontology-context-note">{t('noRestrictions')}</p>;
  }
  const open = (id: string) => {
    if (id === graph.rootId) return;
    const target = terms.find(item => `${item.type}:${item.id}` === id);
    if (!target) return;
    const next = termRoute(basePath ? 'view=classes' : params?.toString() || '', target);
    next.set('browser', 'dictionary');
    router.push(`${basePath || ''}?${next}`, { scroll: false });
  };
  const openNetworkTab = () => {
    const next = termNetworkRoute(basePath ? 'view=classes' : params?.toString() || '', term);
    const href = `${basePath || ''}?${next}`;
    if (basePath) router.push(href, { scroll: false });
    else router.replace(`?${next}`, { scroll: false });
  };
  const body = (
    <DetailNetwork
      nodes={graph.nodes}
      edges={graph.edges}
      selectedNodeId={selectedNodeId}
      onNodeSelect={setSelectedNodeId}
      onNodeDoubleClick={open}
      viewStateKey={`term:${term.type}:${term.id}:${layout}`}
      layout={layout}
      searchPlaceholder={t('searchTerms')}
      onOpen={layout === 'preview' ? openNetworkTab : undefined}
      bfoZones
      ontologyCards
    />
  );
  return layout === 'page' ? <div className="graph-detail-network-page">{body}</div> : body;
}
