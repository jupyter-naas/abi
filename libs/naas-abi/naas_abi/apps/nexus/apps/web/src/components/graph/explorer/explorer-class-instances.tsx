'use client';

import { useTranslations } from 'next-intl';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { EXPLORER_SIDEBAR_INSTANCE_LIMIT, explorerShowsGraphHint, instanceGraphsHint, mergeInstanceHits } from '@/lib/graph-explorer';
import type { ApiDiscoveryInstance } from '../individuals-table';

export function ExplorerClassInstances({
  workspaceId,
  graphs,
  classUri,
  classLabel,
  selectedUri,
  graphLabels,
  workspaceGraphCount,
  onOpen,
}: {
  workspaceId: string;
  graphs: string[];
  classUri: string;
  classLabel: string;
  selectedUri?: string | null;
  graphLabels: Record<string, string>;
  workspaceGraphCount: number;
  onOpen: (instance: { uri: string; graph_uri: string; class_uri: string }) => void;
}) {
  const t = useTranslations('shell.sidebar.graph.explorer');
  const tc = useTranslations('common');
  const request = useGraphRequest<{ items: ApiDiscoveryInstance[]; has_more: boolean }>(
    'explorer/instances',
    {
      workspace_id: workspaceId,
      graph_uris: graphs,
      class_uris: [classUri],
      search: '',
      offset: 0,
      limit: EXPLORER_SIDEBAR_INSTANCE_LIMIT,
    },
  );
  if (request.loading) {
    return (
      <p className="graph-explorer-message" role="status">
        {t('loadingInstances')}
      </p>
    );
  }
  if (request.error) {
    return (
      <p className="graph-explorer-message" role="alert">
        {request.error}{' '}
        <button type="button" onClick={request.retry}>
          {tc('retry')}
        </button>
      </p>
    );
  }
  // An instance in several graphs is one row, its graphs counted.
  const items = mergeInstanceHits((request.data?.items || []).map((item) => ({ ...item, graph_uri: item.graph_uri || graphs[0] || '' })));
  if (!items.length) {
    return <p className="graph-explorer-message">{t('noClassInstances')}</p>;
  }
  const showGraphHint = explorerShowsGraphHint(
    graphs,
    workspaceGraphCount,
    items.map((item) => item.graph_uri || graphs[0] || ''),
  );
  return (
    <ul>
      {items.map((item) => {
        const graphUri = item.graph_uri || graphs[0] || '';
        return (
          <li key={item.uri} data-ontology-tree-row>
            <div className="graph-explorer-tree-row">
              <button
                type="button"
                data-ontology-tree-item={`${graphUri}:${item.uri}`}
                data-ontology-tree-select
                aria-current={selectedUri === item.uri ? 'page' : undefined}
                title={item.uri}
                onClick={() =>
                  onOpen({
                    uri: item.uri,
                    graph_uri: graphUri,
                    class_uri: item.class_uri || classUri,
                  })
                }
              >
                <OntologyTopicIcon subject={{ id: classUri, name: classLabel, type: 'entity' }} />
                <span>{item.label || item.uri.split(/[#/]/).pop() || item.uri}</span>
                {showGraphHint || item.graph_uris.length > 1 ? (
                  <small className="graph-explorer-graph-hint" title={instanceGraphsHint(item.graph_uris, graphLabels).title} data-instance-graphs={item.graph_uris.length}>
                    {item.graph_uris.length > 1 ? tc('graphCount', { count: item.graph_uris.length }) : instanceGraphsHint(item.graph_uris, graphLabels).text}
                  </small>
                ) : null}
              </button>
            </div>
          </li>
        );
      })}
      {request.data?.has_more && (
        <li>
          <p className="graph-explorer-message">
            {t('firstShown', { count: EXPLORER_SIDEBAR_INSTANCE_LIMIT })}
          </p>
        </li>
      )}
    </ul>
  );
}
