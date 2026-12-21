'use client';

/**
 * The workspace's Knowledge graph (`/workspace/{id}/graph/explorer`): the menu bar, then
 * the shared page (`knowledge-graph-page.tsx`) over the workspace's graphs. Platform
 * Settings › Data › Knowledge graph renders the same page over every graph.
 */
import { useMemo } from 'react';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { GraphHeader } from '../graph-header';
import { useNavText } from '@/components/shell/nav-registry';
import { useGraphExplorer } from '@/stores/graph-explorer';
import { explorerScope, openGraphResource, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { usePublishFeatureResource } from '@/stores/feature-pane';
import { KnowledgeGraphPage } from './knowledge-graph-page';
import './graph-explorer.css';

export default function GraphExplorerPage() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const router = useRouter();
  const nav = useNavText();
  const query = useSearchParams().toString();
  const scope = explorerScope(query);
  // The open graph rides into the Knowledge Graph agent's pane: its tools default to it.
  usePublishFeatureResource(openGraphResource(query));
  // The sidebar reads the same catalog: one request for both.
  const catalog = useGraphExplorer(workspaceId, scope.graphs);
  const root = `/workspace/${workspaceId}/graph`;
  const target = useMemo<KnowledgeGraphTarget>(() => ({ scope: 'workspace', workspaceId }), [workspaceId]);
  return (
    <div className="graph-explorer-page">
      <GraphHeader title={nav.label('graph')} />
      <div className="knowledge-graph-scroll">
        <KnowledgeGraphPage
          target={target}
          basePath={`${root}/explorer`}
          catalog={catalog}
          onNewGraph={() => router.push(`${root}/create-graph`)}
        />
      </div>
    </div>
  );
}
