import { useCallback } from 'react';
import { readGraph } from '@/hooks/use-graph-request';
import { explorerRequest, type ExplorerRead, type KnowledgeGraphTarget } from '@/lib/graph-explorer';

/** One Explorer read of the graph on screen; `force` reads again what the page's cache holds. */
export type ReadExplorer = <T>(kind: ExplorerRead, body: Record<string, unknown>, signal: AbortSignal, force?: boolean) => Promise<T>;

export function useExplorerRead(target: KnowledgeGraphTarget, graphUri: string): ReadExplorer {
  return useCallback(
    <T,>(kind: ExplorerRead, body: Record<string, unknown>, signal: AbortSignal, force = false) => {
      const request = explorerRequest(target, kind, { graph_uris: [graphUri], ...body });
      return readGraph<T>(request.endpoint, JSON.stringify(request.body), signal, force);
    },
    [target, graphUri],
  );
}
