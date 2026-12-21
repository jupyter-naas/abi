'use client';

import { useMemo } from 'react';
import { usePathname } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useNavText } from '@/components/shell/nav-registry';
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
  const t = useTranslations('datasets.menu');
  const tc = useTranslations('common');
  const label = useMemo(() => (id: 'newTable' | 'uploadCsv' | 'deleteTable') => t(id), [t]);
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const loading = useDatasetsStore((s) => s.loading || s.refreshing);
  const fetchDatasets = useDatasetsStore((s) => s.fetchDatasets);
  const canWrite = useCanWriteDatasets();
  const open = useDatasetWrites((s) => s.open);
  const { namespace, name } = parseDatasetsRoute(usePathname());
  return [
    ...fileMenuWriteEntries({ canWrite: canWrite && !!workspaceId, namespace, name, open, label }),
    {
      id: 'refresh',
      label: loading ? t('refreshing') : tc('refresh'),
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
  const t = useTranslations('datasets.menu');
  const datasets = useNavText().label('datasets');
  const canWrite = useCanWriteDatasets();
  const items = useDatasetsFileMenu();
  return (
    <>
      <MenuBar label={t('menus')} title={datasets} testId="datasets-menu-bar">
        <Menu label={t('file')} testId="datasets-menu-file" itemTestIdPrefix="datasets-menuitem-" items={items} />
      </MenuBar>
      {canWrite ? <DatasetWriteDialogs /> : null}
    </>
  );
}
