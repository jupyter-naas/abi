'use client';

/**
 * Platform Settings › Data › Knowledge graph: the workspace feature's page
 * (`components/graph/explorer/knowledge-graph-page`) over every graph of the catalog,
 * read through the platform administrators' routes, then the data browser for raw
 * changes (create a graph by IRI, replace its Turtle, delete it).
 *
 *   /settings/data/knowledge-graph                      → the graphs, as a database
 *   /settings/data/knowledge-graph?graph=…&view=…       → one graph: KPIs, then its instances (read only)
 *   /settings/data/knowledge-graph?browse=1             → the browser
 *
 * The graphs' list ends with the store's snapshots (`knowledge-graph-snapshots`) and the
 * read model the pages read (`knowledge-graph-read-model`, #1737).
 */
import { useMemo } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { FolderOpen } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { KnowledgeGraphPage } from '@/components/graph/explorer/knowledge-graph-page';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { explorerRequest, explorerScope, type ExplorerCatalog, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { SystemFrame, SystemRefresh } from '../../system-frame';
import { KnowledgeGraphReadModel } from './knowledge-graph-read-model';
import { KnowledgeGraphSnapshots } from './knowledge-graph-snapshots';

const PLATFORM: KnowledgeGraphTarget = { scope: 'platform' };

export function PlatformKnowledgeGraph() {
  const t = useTranslations('settings.platform.system.data.dashboards');
  const tNav = useTranslations('settings.platform.nav.items');
  const tc = useTranslations('common');
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const scope = explorerScope(params.toString());
  const read = explorerRequest(PLATFORM, 'catalog', { graph_uris: scope.graphs });
  const request = useGraphRequest<ExplorerCatalog>(read.endpoint, read.body);
  const catalog = useMemo(() => ({ data: request.data, revision: 0 }), [request.data]);
  return (
    <SystemFrame title={tc('knowledgeGraph')} subtitle={t('graphSubtitle')} bare>
      <div className="p-6">
        <KnowledgeGraphPage
          target={PLATFORM}
          basePath={pathname}
          catalog={catalog}
          actions={
            <>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => router.push(`${pathname}?browse=1`)}
                title={t('graphBrowseTitle')}
              >
                <FolderOpen size={14} aria-hidden="true" />
                {t('browseAndEdit')}
              </Button>
              {/* Every Explorer read listens for it and loads again. */}
              <SystemRefresh onClick={() => window.dispatchEvent(new Event('graph-cache-refresh'))} />
            </>
          }
        />
        {params.get('graph') ? null : (
          <>
            <KnowledgeGraphSnapshots />
            <KnowledgeGraphReadModel />
          </>
        )}
      </div>
    </SystemFrame>
  );
}
