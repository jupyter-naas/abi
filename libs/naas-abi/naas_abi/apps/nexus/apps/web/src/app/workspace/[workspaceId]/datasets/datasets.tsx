'use client';

/**
 * Datasets in a workspace: the shared dashboard (`components/datasets`) over the workspace's
 * tables (the store) and the sidebar's filters. `/datasets` shows the namespaces,
 * `/datasets/{namespace}` that namespace's tables. Platform Settings › Data › Datasets
 * renders the same dashboard over every namespace. A namespace's gallery takes a dropped CSV
 * from the workspace's owners and admins (`DatasetsDropZone`).
 */
import { useCallback, useEffect } from 'react';
import { Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useNavText } from '@/components/shell/nav-registry';
import { Button } from '@/components/ui/button';
import { usePathname, useRouter } from 'next/navigation';
import { Header } from '@/components/shell/header';
import { DatasetsDashboard } from '@/components/datasets/datasets-dashboard';
import { useFreshnessBadges } from '@/components/datasets/use-freshness-badges';
import { useNamespaceJobs } from '@/components/datasets/use-namespace-jobs';
import { useModuleBadges } from '@/components/datasets/dataset-module-badge';
import { DatasetsMenuBar } from './components/datasets-menu-bar';
import { DatasetsDropZone } from './components/datasets-drop-zone';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useDatasetsStore, type DatasetInfo } from '@/stores/datasets';
import { useWorkspaceStore } from '@/stores/workspace';
import { useCanWriteDatasets, useDatasetWrites } from './lib/dataset-writes';
import { datasetsCatalogPath, datasetsNamespacePath, datasetsTablePath, parseDatasetsRoute } from './lib/datasets-route';
import './datasets.css';

export default function DatasetsCatalog() {
  const isMobile = useIsMobile();
  const router = useRouter();
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const datasets = useDatasetsStore((s) => s.datasets);
  const loading = useDatasetsStore((s) => s.loading);
  const error = useDatasetsStore((s) => s.error);
  const fetchDatasets = useDatasetsStore((s) => s.fetchDatasets);
  const namespaces = useDatasetsStore((s) => s.namespaceFilter);
  const query = useDatasetsStore((s) => s.searchQuery);
  const clearFilters = useDatasetsStore((s) => s.clearFilters);

  useEffect(() => {
    if (currentWorkspaceId) void fetchDatasets(currentWorkspaceId);
  }, [currentWorkspaceId, fetchDatasets]);

  // `/datasets/<namespace>`: that namespace's gallery alone.
  const { namespace } = parseDatasetsRoute(usePathname());
  // The jobs behind the namespaces, read once for the page: Fresh / Stale badges.
  const { lineageFor } = useNamespaceJobs({ scope: 'workspace', workspaceId: currentWorkspaceId });
  const { namespaceBadges: freshnessBadges, namespaceFreshnessText, tableBadges } = useFreshnessBadges(lineageFor);
  const namespaceBadges = useModuleBadges(freshnessBadges, lineageFor, { scope: 'workspace', workspaceId: currentWorkspaceId });
  // The module badge alone: the database shows Freshness and Module as separate properties.
  const moduleBadge = useModuleBadges(undefined, lineageFor, { scope: 'workspace', workspaceId: currentWorkspaceId });
  const renderNamespaceBadge = useCallback(
    (key: 'freshness' | 'module', ns: string, tables: DatasetInfo[]) =>
      key === 'freshness' ? freshnessBadges(ns, tables) : moduleBadge(ns, tables),
    [freshnessBadges, moduleBadge],
  );
  const moduleOf = useCallback((ns: string) => lineageFor(ns).moduleId, [lineageFor]);
  const canWrite = useCanWriteDatasets();
  const openWrite = useDatasetWrites((s) => s.open);

  const t = useTranslations('datasets.page');
  const nav = useNavText();

  if (isMobile) return null;

  return (
    <div className="datasets-root">
      <div className="datasets-header-gap">
        <Header title={nav.label('datasets')} nav={<DatasetsMenuBar />} />
      </div>
      <div className="datasets-body">
        <DatasetsDropZone namespace={namespace}>
          <DatasetsDashboard
            scope="workspace"
            tables={datasets}
            loading={loading}
            workspaceId={currentWorkspaceId}
            onBack={() => router.push(datasetsCatalogPath(currentWorkspaceId))}
            moduleOf={moduleOf}
            freshnessOf={namespaceFreshnessText}
            renderNamespaceBadge={renderNamespaceBadge}
            actions={
              canWrite ? (
                <Button size="sm" onClick={() => openWrite({ kind: 'create', namespace: namespace ?? '' })}>
                  <Plus size={14} aria-hidden="true" />
                  {t('newTable')}
                </Button>
              ) : undefined
            }
            error={error}
            namespace={namespace}
            filters={{ namespaces, query }}
            onClearFilters={clearFilters}
            onOpenNamespace={(ns) => router.push(datasetsNamespacePath(currentWorkspaceId, ns))}
            onOpenTable={(table) => router.push(datasetsTablePath(currentWorkspaceId, table.namespace, table.name))}
            namespaceBadges={namespaceBadges}
            tableBadges={tableBadges}
          />
        </DatasetsDropZone>
      </div>
    </div>
  );
}
