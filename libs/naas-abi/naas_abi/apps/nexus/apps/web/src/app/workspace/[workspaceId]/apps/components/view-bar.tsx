'use client';

import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { Columns3, LayoutGrid, List, Table2 } from 'lucide-react';
import { ViewBar as DatabaseViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import type { AppViewsApi } from './use-app-views';
import { useAppsSchema } from './use-apps-schema';
import { VIEW_TYPES, type AppRecord, type ViewType } from './types';

const VIEW_ICONS: Record<ViewType, typeof LayoutGrid> = { gallery: LayoutGrid, table: Table2, list: List, board: Columns3 };

export function ViewBar({
  api,
  records,
  search,
  onSearchChange,
  count,
}: {
  api: AppViewsApi;
  /** Unfiltered rows — filter menus offer the values that actually exist. */
  records: AppRecord[];
  search: string;
  onSearchChange: (value: string) => void;
  count: number;
}) {
  const t = useTranslations('apps');
  const schema = useAppsSchema();
  const viewTypes = useMemo<ViewTypeDef<ViewType>[]>(
    () => VIEW_TYPES.map((type) => ({ type, label: t(`viewTypes.${type}`), icon: VIEW_ICONS[type] })),
    [t],
  );
  return (
    <DatabaseViewBar
      api={api}
      schema={schema}
      viewTypes={viewTypes}
      records={records}
      search={search}
      onSearchChange={onSearchChange}
      count={count}
      countLabel={(n) => t('count', { count: n })}
      defaultFilterProperty="category"
      groupedTypes={['board']}
      defaultGroupBy="module"
      // Icons only, tabs and tools on one row: like Tasks, and no labels on a phone (#1661).
      iconOnly
      singleRow
      // Under the page's title, flush with the cards (as Datasets' namespaces).
      flush
    />
  );
}
