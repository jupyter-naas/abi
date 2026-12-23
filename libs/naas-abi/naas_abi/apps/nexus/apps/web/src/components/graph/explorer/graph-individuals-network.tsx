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
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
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
import { INDIVIDUAL_KEYS, useIndividualsSchema, type IndividualKey } from './graph-individuals-database';
import '@/components/ontology/ontology-dashboard.css';
import '@/components/ontology/ontology-page.css';
import '../instance-browser.css';

function LoadingNetwork() {
  const t = useTranslations('graph.graphIndividualsNetwork');
  return <p className="ontology-dashboard-empty">{t('loading')}</p>;
}

const OntologyFileNetworkFlow = dynamic(
  () => import('@/components/ontology/ontology-file-network-flow').then((mod) => mod.OntologyFileNetworkFlow),
  { ssr: false, loading: () => <LoadingNetwork /> },
);

/** The individuals drawn: the server's page of the network read. */
const DRAWN = 100;

type NetworkViewType = 'network';

/** The saved views' options and the view type, named in the page's language. */
function useNetworkViews() {
  const t = useTranslations('graph.graphIndividualsNetwork');
  const tCommon = useTranslations('common');
  return useMemo(() => {
    const options: DatabaseViewsOptions<IndividualKey, NetworkViewType> = {
      storagePrefix: 'nexus.graph.individuals.network.views.v1',
      viewTypeLabels: { network: tCommon('network') },
      propertyKeys: INDIVIDUAL_KEYS,
      titleKey: 'name',
      createView: (type, name) => ({ name, type, visible: [], filters: [], sort: null, groupBy: null }),
      defaultViews: () => [options.createView('network', t('bucketsView'))],
    };
    const types: ViewTypeDef<NetworkViewType>[] = [{ type: 'network', label: tCommon('network'), icon: Share2 }];
    return { options, types };
  }, [t]);
}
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
  const t = useTranslations('graph.graphIndividualsNetwork');
  const tc = useTranslations('common');
  const text = useText();
  const schema = useIndividualsSchema();
  const { options, types } = useNetworkViews();
  const workspaceId = target.scope === 'workspace' ? target.workspaceId : '';
  const api = useDatabaseViews(workspaceId || null, options);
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
    () => (search.trim() ? new Set(schema.applySearch(records, search).map((record) => record.uri)) : null),
    [schema, records, search],
  );
  const network = useMemo(
    () =>
      request.data
        ? presentIndividualsNetwork(individualsNetwork(keptNetworkData(request.data, kept), bucketOf, { relations }), records, view.visible, text)
        : { nodes: [], edges: [] },
    [request.data, kept, bucketOf, relations, records, view.visible, text],
  );
  const selected = network.nodes.find((node) => node.id === selectedId) ?? null;
  const shown = kept ? kept.size : records.length;
  const countLabel = (n: number) =>
    [
      tc('instanceCount', { count: n }),
      relations ? t('relations', { count: network.edges.length }) : null,
      request.data?.has_more ? t('firstOfGraph', { count: records.length }) : null,
      relations && request.data?.relations_truncated ? t('relationsLeftOut') : null,
    ]
      .filter((part): part is string => part !== null)
      .join(' · ');

  let canvas;
  if (request.loading || !(api.hydrated || !workspaceId)) canvas = <Loading label={t('loading')} />;
  else if (request.error)
    canvas = (
      <Notice tone="error">
        {request.error}{' '}
        <button type="button" className="underline" onClick={request.retry}>
          {tc('retry')}
        </button>
      </Notice>
    );
  else if (!network.nodes.length)
    canvas = (
      <p className="ontology-dashboard-empty">
        {records.length ? t('noMatch') : t('empty')}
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
        schema={schema}
        viewTypes={types}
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
          <div className="ms-2 flex shrink-0 items-center gap-1" role="group" aria-label={tc('graph')}>
            <button type="button" className="ontology-quick-filter" aria-pressed={zones} onClick={() => setZones((on) => !on)}>
              {tc('zone')}
            </button>
            <button type="button" className="ontology-quick-filter" aria-pressed={relations} onClick={() => setRelations((on) => !on)}>
              {t('relationsToggle')}
            </button>
          </div>
        }
      />
      <section className="ontology-dashboard-network" aria-label={t('graphNetwork')}>
        <div className="ontology-dashboard-network-stage">
          <div className="ontology-dashboard-network-canvas">{canvas}</div>
          {selected && workspaceId ? (
            <aside className="graph-instance-panel graph-network-inspector" aria-label={tc('instance')}>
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
