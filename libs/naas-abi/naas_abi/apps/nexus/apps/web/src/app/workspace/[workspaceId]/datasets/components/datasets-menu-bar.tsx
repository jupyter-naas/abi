'use client';

import { usePathname } from 'next/navigation';
import { Menu, MenuBar, type MenuEntry } from '@/components/ui/menu';
import { useDatasetsStore } from '@/stores/datasets';
import { useWorkspaceStore } from '@/stores/workspace';
import { fileMenuWriteEntries, useCanWriteDatasets, useDatasetWrites } from '../lib/dataset-writes';
import { parseDatasetsRoute } from '../lib/datasets-route';
import { DatasetWriteDialogs } from './dataset-write-dialogs';

/**
 * The File menu's rows: New table, Upload CSV and Delete table for a workspace's owners and
 * admins (the last two on the table on screen), then Refresh for everyone.
 */
export function useDatasetsFileMenu(): MenuEntry[] {
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const loading = useDatasetsStore((s) => s.loading || s.refreshing);
  const fetchDatasets = useDatasetsStore((s) => s.fetchDatasets);
  const canWrite = useCanWriteDatasets();
  const open = useDatasetWrites((s) => s.open);
  const { namespace, name } = parseDatasetsRoute(usePathname());
  return [
    ...fileMenuWriteEntries({ canWrite: canWrite && !!workspaceId, namespace, name, open }),
    {
      id: 'refresh',
      label: loading ? 'Refreshing…' : 'Refresh',
      disabled: loading || !workspaceId,
      onSelect: () => void fetchDatasets(workspaceId, { force: true }),
    },
  ];
}

/**
 * The Datasets section's app menu bar, sitting in the topnav through
 * `Header nav=`: the File menu (`useDatasetsFileMenu`), and the write dialogs it opens.
 */
export function DatasetsMenuBar() {
  const canWrite = useCanWriteDatasets();
  const items = useDatasetsFileMenu();
  return (
    <>
      <MenuBar label="Datasets menus" title="Datasets" testId="datasets-menu-bar">
        <Menu label="File" testId="datasets-menu-file" itemTestIdPrefix="datasets-menuitem-" items={items} />
      </MenuBar>
      {canWrite ? <DatasetWriteDialogs /> : null}
    </>
  );
}
