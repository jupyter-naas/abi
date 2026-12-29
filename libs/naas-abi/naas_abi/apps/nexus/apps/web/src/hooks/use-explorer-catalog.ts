import { useMemo } from 'react';
import { useSearchParams } from 'next/navigation';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { explorerRequest, explorerScope, type ExplorerCatalog, type ExplorerTarget } from '@/lib/graph-explorer';

/** The `catalog` of a Knowledge graph page outside a workspace (the platform's, an
 *  organization's, the person's own): its graphs, within the ones the address names. */
export function useExplorerCatalog(target: ExplorerTarget) {
  const scope = explorerScope(useSearchParams().toString());
  const read = explorerRequest(target, 'catalog', { graph_uris: scope.graphs });
  const { data } = useGraphRequest<ExplorerCatalog>(read.endpoint, read.body);
  return useMemo(() => ({ data }), [data]);
}
