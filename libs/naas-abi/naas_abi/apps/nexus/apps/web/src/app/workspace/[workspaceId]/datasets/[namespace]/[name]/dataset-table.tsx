'use client';

/**
 * A table of the workspace's datasets: the shared table page (`components/datasets`) over
 * the workspace's datasets API. Its size and last change come from the store's list too (the
 * history's last snapshot when the list has none); History and the freshness badge are #1687.
 */
import { useEffect, useMemo } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { Header } from '@/components/shell/header';
import { useNavText } from '@/components/shell/nav-registry';
import { DatasetTablePage, type DatasetTablePageProps } from '@/components/datasets/dataset-table-page';
import { usePrivateTo } from '@/components/view-as/private-to-person';
import { useHistoryTab } from '@/components/datasets/dataset-history';
import { useNamespaceJobs } from '@/components/datasets/use-namespace-jobs';
import { useLineageTab } from '@/components/datasets/dataset-lineage';
import type { DatasetsApi } from '@/components/datasets/datasets-api';
import { datasetsApiFor, useDatasetsStore } from '@/stores/datasets';
import { useWorkspaceStore } from '@/stores/workspace';
import { DatasetsMenuBar } from '../../components/datasets-menu-bar';
import { useDatasetWrites } from '../../lib/dataset-writes';
import { datasetsCatalogPath, datasetsNamespacePath } from '../../lib/datasets-route';
import '../../datasets.css';

function param(value: string | string[] | undefined): string {
  return typeof value === 'string' ? value : '';
}

export default function DatasetTable() {
  const params = useParams();
  const router = useRouter();
  const nav = useNavText();
  const namespace = param(params?.namespace);
  const name = param(params?.name);
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const datasets = useDatasetsStore((s) => s.datasets);
  const listedFor = useDatasetsStore((s) => s.workspaceId);
  const fetchDatasets = useDatasetsStore((s) => s.fetchDatasets);
  // Bumped by an upload: the page reads the table again.
  const revision = useDatasetWrites((s) => s.revision);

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
        <Header title={nav.label('datasets')} subtitle={`${namespace}.${name}`} nav={<DatasetsMenuBar />} />
      </div>
      <div className="datasets-body">
        {api && namespace && name ? (
          <WorkspaceTablePage
            key={revision}
            api={api}
            workspaceId={workspaceId}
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

/** The table page with its History tab and its module's schedule (freshness). */
function WorkspaceTablePage({
  api,
  workspaceId,
  ...props
}: Omit<DatasetTablePageProps, 'api' | 'extraTabs' | 'stats' | 'scheduleIntervals'> & {
  api: DatasetsApi;
  workspaceId: string | null;
}) {
  // A view only reads: the person's connections are their own to make.
  const inView = usePrivateTo() !== null;
  const history = useHistoryTab(api, props.namespace, props.name);
  const namespaceJobs = useNamespaceJobs({ scope: 'workspace', workspaceId });
  const { lineageFor } = namespaceJobs;
  const lineage = useLineageTab(namespaceJobs, props.namespace, { scope: 'workspace', workspaceId });
  const extraTabs = useMemo(() => [...(history.tab ? [history.tab] : []), lineage], [history.tab, lineage]);
  const stats = useMemo(
    () => (!props.listed?.updated_at && history.updatedAt ? { updatedAt: history.updatedAt } : undefined),
    [props.listed?.updated_at, history.updatedAt],
  );
  return (
    <DatasetTablePage
      api={api}
      {...props}
      extraTabs={extraTabs}
      stats={stats}
      scheduleIntervals={lineageFor(props.namespace).intervalsMs}
      connectFrom={inView ? null : workspaceId}
    />
  );
}
