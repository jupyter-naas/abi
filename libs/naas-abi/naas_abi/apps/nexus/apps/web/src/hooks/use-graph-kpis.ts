'use client';

import { useEffect, useRef } from 'react';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { explorerRequest, type ExplorerKpis, type ExplorerOverview } from '@/lib/graph-explorer';

/**
 * The KPIs of the graphs in view: the Knowledge graph page's own overview read (one cache),
 * read again quietly while snapshots are still being counted, as the page does.
 */
export function useGraphKpis(workspaceId: string, graphs: string[]): ExplorerKpis | null {
  const read = explorerRequest({ scope: 'workspace', workspaceId }, 'overview', { graph_uris: graphs });
  const overview = useGraphRequest<ExplorerOverview>(read.endpoint, read.body, !!workspaceId);
  const pending = overview.data?.pending?.length ?? 0;
  const attempt = useRef(0);
  const { refresh } = overview;
  useEffect(() => {
    if (!pending) {
      attempt.current = 0;
      return;
    }
    const timer = window.setTimeout(refresh, Math.min(30_000, 2_000 * 2 ** attempt.current++));
    return () => window.clearTimeout(timer);
  }, [pending, refresh, overview.data]);
  return overview.data?.kpis ?? null;
}
