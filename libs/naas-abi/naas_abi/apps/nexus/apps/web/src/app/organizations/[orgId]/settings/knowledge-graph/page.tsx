'use client';

/**
 * Organization Settings › Knowledge graph: the workspace feature's page
 * (`components/graph/explorer/knowledge-graph-page`) over the organization's own graph
 * (#2235), read only, for its administrators: its workspaces, people, roles and what each
 * workspace offers. As Platform Settings › Data › Knowledge graph, through its own routes.
 */
import { Suspense, useMemo } from 'react';
import { useParams, usePathname, useSearchParams } from 'next/navigation';
import { KnowledgeGraphPage } from '@/components/graph/explorer/knowledge-graph-page';
import { Loading } from '@/components/ui/spinner';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { explorerRequest, explorerScope, type ExplorerCatalog, type KnowledgeGraphTarget } from '@/lib/graph-explorer';

function OrganizationKnowledgeGraph({ orgId }: { orgId: string }) {
  const pathname = usePathname();
  const scope = explorerScope(useSearchParams().toString());
  const target = useMemo<KnowledgeGraphTarget>(() => ({ scope: 'organization', orgId }), [orgId]);
  const read = explorerRequest(target, 'catalog', { graph_uris: scope.graphs });
  const { data } = useGraphRequest<ExplorerCatalog>(read.endpoint, read.body);
  const catalog = useMemo(() => ({ data, revision: 0 }), [data]);
  return <KnowledgeGraphPage target={target} basePath={pathname} catalog={catalog} />;
}

export default function OrganizationKnowledgeGraphPage() {
  const orgId = useParams().orgId as string;
  return (
    <Suspense fallback={<Loading />}>
      <OrganizationKnowledgeGraph key={orgId} orgId={orgId} />
    </Suspense>
  );
}
