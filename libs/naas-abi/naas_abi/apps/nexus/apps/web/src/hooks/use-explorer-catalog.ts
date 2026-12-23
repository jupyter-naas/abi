import { useMemo } from 'react';
import { useSearchParams } from 'next/navigation';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { explorerRequest, explorerScope, type ExplorerCatalog, type KnowledgeGraphTarget } from '@/lib/graph-explorer';

/** The `catalog` of a Knowledge graph page outside a workspace (the platform's, an
 *  organization's): its graphs, within the ones the address names. */
export function useExplorerCatalog(target: KnowledgeGraphTarget) {
  const scope = explorerScope(useSearchParams().toString());
  const read = explorerRequest(target, 'catalog', { graph_uris: scope.graphs });
  const { data } = useGraphRequest<ExplorerCatalog>(read.endpoint, read.body);
  return useMemo(() => ({ data, revision: 0 }), [data]);
}
