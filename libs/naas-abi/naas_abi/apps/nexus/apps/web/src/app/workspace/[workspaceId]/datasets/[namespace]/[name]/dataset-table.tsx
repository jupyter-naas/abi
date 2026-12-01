'use client';

/**
 * A table of the workspace's datasets: the shared table page (`components/datasets`) over
 * the workspace's datasets API. Its row count (and size, updated) come from the store's
 * list, which the workspace's `describe` does not give.
 */
import { useEffect, useMemo } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { Header } from '@/components/shell/header';
import { DatasetTablePage } from '@/components/datasets/dataset-table-page';
import { datasetsApiFor, useDatasetsStore } from '@/stores/datasets';
import { useWorkspaceStore } from '@/stores/workspace';
import { DatasetsMenuBar } from '../../components/datasets-menu-bar';
import { datasetsCatalogPath, datasetsNamespacePath } from '../../lib/datasets-route';
import '../../datasets.css';

function param(value: string | string[] | undefined): string {
  return typeof value === 'string' ? value : '';
}

export default function DatasetTable() {
  const params = useParams();
  const router = useRouter();
  const namespace = param(params?.namespace);
  const name = param(params?.name);
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const datasets = useDatasetsStore((s) => s.datasets);
  const listedFor = useDatasetsStore((s) => s.workspaceId);
  const fetchDatasets = useDatasetsStore((s) => s.fetchDatasets);

  const api = useMemo(() => (workspaceId ? datasetsApiFor(workspaceId) : null), [workspaceId]);

  // Opened from a link: the list (and its row counts) may not be loaded yet.
  useEffect(() => {
    if (workspaceId && listedFor !== workspaceId) void fetchDatasets(workspaceId);
  }, [workspaceId, listedFor, fetchDatasets]);

  const listed = useMemo(
    () => datasets.find((table) => table.namespace === namespace && table.name === name) ?? null,
    [datasets, namespace, name],
  );

  return (
    <div className="datasets-root">
      <div className="datasets-header-gap">
        <Header title="Datasets" subtitle={`${namespace}.${name}`} nav={<DatasetsMenuBar />} />
      </div>
      <div className="datasets-body">
        {api && namespace && name ? (
          <DatasetTablePage
            api={api}
            namespace={namespace}
            name={name}
            listed={listed}
            onOpenDatasets={() => router.push(datasetsCatalogPath(workspaceId))}
            onOpenNamespace={(ns) => router.push(datasetsNamespacePath(workspaceId, ns))}
          />
        ) : null}
      </div>
    </div>
  );
}
