'use client';

/**
 * A graph's Network tab, drawn as an ontology's (`ontology-terms-database` in network mode):
 * the view bar first (its saved views, BFO 7 Buckets by default, with Zone and Relations
 * beside them, then the count, the search and the tools: Properties writes more lines under
 * each individual, Filter, Sort and Group stay closed), then the individuals in the BFO 7
 * buckets, each in its class's bucket, the class written under its name. Relationships are
 * off at first: the page shows where each one sits. Selecting one opens its inspector beside
 * the canvas.
 */
import { useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { Share2 } from 'lucide-react';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { explorerRequest, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import {
  individualRecords,
  individualsNetwork,
  keptNetworkData,
  presentIndividualsNetwork,
  type IndividualsNetworkData,
} from '@/lib/graph-explorer-page';
import type { BfoBucketDef } from '@/lib/bfo-buckets';
import { InstanceInspector } from '../instance-inspector';
import { INDIVIDUALS_SCHEMA, type IndividualKey } from './graph-individuals-database';
import '@/components/ontology/ontology-dashboard.css';
import '@/components/ontology/ontology-page.css';
import '../instance-browser.css';

const OntologyFileNetworkFlow = dynamic(
  () => import('@/components/ontology/ontology-file-network-flow').then((mod) => mod.OntologyFileNetworkFlow),
  { ssr: false, loading: () => <p className="ontology-dashboard-empty">Loading network…</p> },
);

/** The individuals drawn: the server's page of the network read. */
const DRAWN = 100;

type NetworkViewType = 'network';

const VIEW_TYPES: ViewTypeDef<NetworkViewType>[] = [{ type: 'network', label: 'Network', icon: Share2 }];
const OPTIONS: DatabaseViewsOptions<IndividualKey, NetworkViewType> = {
  storagePrefix: 'nexus.graph.individuals.network.views.v1',
  viewTypeLabels: { network: 'Network' },
  propertyKeys: INDIVIDUALS_SCHEMA.properties.map((p) => p.key),
  titleKey: 'name',
  createView: (type, name) => ({ name, type, visible: [], filters: [], sort: null, groupBy: null }),
  defaultViews: () => [OPTIONS.createView('network', 'BFO 7 Buckets')],
};
const ANNOTATED: NetworkViewType[] = ['network'];

/** The network read of a graph: the Network tab's, shared (cached) with an individual's page. */
export function graphNetworkRead(target: KnowledgeGraphTarget, graphUri: string) {
  return explorerRequest(target, 'network', { graph_uris: [graphUri], class_uris: [], search: '', offset: 0, limit: DRAWN });
}

export type NetworkRead = IndividualsNetworkData & { has_more?: boolean; relations_truncated?: boolean };

export function GraphIndividualsNetwork({
  target,
  graphUri,
  graphLabel,
  bucketOf,
  selectedId,
  onSelect,
  onOpenIndividual,
}: {
  target: KnowledgeGraphTarget;
  graphUri: string;
  graphLabel?: string;
  bucketOf: (classUri: string) => BfoBucketDef;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  /** Opens an individual's page; none on the platform (its inspector reads the workspace's routes). */
  onOpenIndividual?: (uri: string) => void;
}) {
  const workspaceId = target.scope === 'workspace' ? target.workspaceId : '';
  const api = useDatabaseViews(workspaceId || null, OPTIONS);
  const view = api.activeView;
  const [search, setSearch] = useState('');
  const [zones, setZones] = useState(true);
  const [relations, setRelations] = useState(false);
  const [focusRequestKey, setFocusRequestKey] = useState(0);
  const read = graphNetworkRead(target, graphUri);
  const request = useGraphRequest<NetworkRead>(read.endpoint, read.body);
  const records = useMemo(
    () => (request.data ? individualRecords(request.data.items, bucketOf, graphUri) : []),
    [request.data, bucketOf, graphUri],
  );
  const kept = useMemo(
    () => (search.trim() ? new Set(INDIVIDUALS_SCHEMA.applySearch(records, search).map((record) => record.uri)) : null),
    [records, search],
  );
  const network = useMemo(
    () =>
      request.data
        ? presentIndividualsNetwork(individualsNetwork(keptNetworkData(request.data, kept), bucketOf, { relations }), records, view.visible)
        : { nodes: [], edges: [] },
    [request.data, kept, bucketOf, relations, records, view.visible],
  );
  const selected = network.nodes.find((node) => node.id === selectedId) ?? null;
  const shown = kept ? kept.size : records.length;
  const countLabel = (n: number) =>
    `${n.toLocaleString()} ${n === 1 ? 'individual' : 'individuals'}${
      relations ? ` · ${network.edges.length.toLocaleString()} ${network.edges.length === 1 ? 'relation' : 'relations'}` : ''
    }${request.data?.has_more ? ` · the first ${records.length} of the graph` : ''}${
      relations && request.data?.relations_truncated ? ' · some relations left out' : ''
    }`;

  let canvas;
  if (request.loading || !(api.hydrated || !workspaceId)) canvas = <Loading label="Loading network…" />;
  else if (request.error)
    canvas = (
      <Notice tone="error">
        {request.error}{' '}
        <button type="button" className="underline" onClick={request.retry}>
          Retry
        </button>
      </Notice>
    );
  else if (!network.nodes.length)
    canvas = (
      <p className="ontology-dashboard-empty">
        {records.length ? 'No individual matches the search.' : 'This graph holds no individuals to draw.'}
      </p>
    );
  else
    canvas = (
      <OntologyFileNetworkFlow
        key={`${graphUri}:${relations}:${kept ? [...kept].sort().join('|') : ''}`}
        nodes={network.nodes}
        edges={network.edges}
        zones={zones}
        selectedNodeId={selected?.id ?? null}
        focusRequestKey={focusRequestKey}
        focusOnSelect={false}
        onSelect={onSelect}
      />
    );

  return (
    <div className="ontology-page-database is-network graph-individuals-network">
      <ViewBar
        api={api}
        schema={INDIVIDUALS_SCHEMA}
        viewTypes={VIEW_TYPES}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={request.loading ? undefined : shown}
        countLabel={countLabel}
        defaultFilterProperty="class"
        groupedTypes={[]}
        annotatedTypes={ANNOTATED}
        iconOnly
        singleRow
        flush
        afterViews={
          <div className="ml-2 flex shrink-0 items-center gap-1" role="group" aria-label="Graph">
            <button type="button" className="ontology-quick-filter" aria-pressed={zones} onClick={() => setZones((on) => !on)}>
              Zone
            </button>
            <button type="button" className="ontology-quick-filter" aria-pressed={relations} onClick={() => setRelations((on) => !on)}>
              Relations
            </button>
          </div>
        }
      />
      <section className="ontology-dashboard-network" aria-label="Graph network">
        <div className="ontology-dashboard-network-stage">
          <div className="ontology-dashboard-network-canvas">{canvas}</div>
          {selected && workspaceId ? (
            <aside className="graph-instance-panel graph-network-inspector" aria-label="Individual">
              <InstanceInspector
                key={selected.id}
                instance={{
                  uri: selected.id,
                  label: selected.label,
                  class_uri: String(selected.properties.class_uri || ''),
                  class_label: String(selected.properties.class_label || ''),
                }}
                graphUri={graphUri}
                graphLabel={graphLabel}
                workspaceId={workspaceId}
                onClose={() => onSelect(null)}
                onSelectInstance={(instance) => {
                  // A related individual off the canvas opens its page instead.
                  if (!network.nodes.some((node) => node.id === instance.uri)) {
                    onOpenIndividual?.(instance.uri);
                    return;
                  }
                  onSelect(instance.uri);
                  setFocusRequestKey((value) => value + 1);
                }}
                onOpenPage={onOpenIndividual ? () => onOpenIndividual(selected.id) : undefined}
              />
            </aside>
          ) : null}
        </div>
      </section>
    </div>
  );
}
