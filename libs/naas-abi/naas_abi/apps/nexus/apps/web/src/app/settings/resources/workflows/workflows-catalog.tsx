'use client';

/**
 * Platform settings › Resources › Workflows: every workflow and pipeline the platform's modules
 * bring, read only (module, type, description), and whether Orchestrations shows it (the jobs
 * runtime runs it) or only agents and the API run it. Which workspaces may run each is their
 * own offer's: Settings › Modules, and Settings › Orchestrations.
 */
import { useEffect, useMemo, useState } from 'react';
import { Workflow } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { UserError, useText } from '@/i18n/message';
import { Badge } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { SettingsTableToolbar } from '@/components/settings/settings-ui';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import {
  CATALOG_EXPORT_COLUMNS,
  catalogCellValues,
  catalogColumns,
  catalogExportRow,
  catalogKey,
  catalogSearchTexts,
  fetchWorkflowCatalog,
  orchestrationLabel,
  type CatalogWorkflow,
} from './workflows-catalog-model';

export function WorkflowCatalog({ load = fetchWorkflowCatalog }: { load?: () => Promise<CatalogWorkflow[]> }) {
  const t = useTranslations('settings.platform.workflows');
  const tc = useTranslations('common');
  const text = useText();
  const [rows, setRows] = useState<CatalogWorkflow[] | null>(null);
  const [error, setError] = useState('');
  const words = useMemo(() => ({ shown: t('shown'), apiOnly: t('apiOnly') }), [t]);
  const columns = useMemo(() => catalogColumns((id) => t(`columns.${id}`)), [t]);
  useEffect(() => {
    let alive = true;
    load()
      .then((found) => alive && setRows(found))
      .catch((e: unknown) => {
        if (!alive) return;
        setRows([]);
        setError(e instanceof UserError ? text(e.text) : e instanceof Error ? e.message : t('loadFailed'));
      });
    return () => {
      alive = false;
    };
  }, [load, t, text]);

  const table = useSettingsTable({
    rows: rows ?? [],
    columns,
    cellValues: (row: CatalogWorkflow, column) => catalogCellValues(row, column, words),
    searchTexts: catalogSearchTexts,
    initialSort: 'module',
  });
  const all = rows ?? [];
  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(
      CATALOG_EXPORT_COLUMNS.map((id) => t(`exportColumns.${id}`)),
      table.shown.map((row) => catalogExportRow(row, words)),
      format,
      `workflows_${date}`,
      tc('workflows')
    );
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={tc('workflows')}
        badge={
          rows
            ? t('count', { shown: table.shown.length, total: all.length, filtered: table.shown.length === all.length ? 'no' : 'yes' })
            : undefined
        }
        description={t('description')}
        actions={<UsersExportMenu onExport={exportShown} disabled={table.shown.length === 0} />}
      />
      {error && <Notice tone="error">{error}</Notice>}
      {rows === null ? (
        <Loading label={t('loading')} />
      ) : all.length === 0 ? (
        <EmptyState
          framed
          icon={<Workflow size={40} className="opacity-40" />}
          title={t('emptyTitle')}
          description={t('emptyDescription')}
        />
      ) : (
        <div className="space-y-4">
          <SettingsTableToolbar
            search={table.search}
            onSearchChange={table.setSearch}
            searchPlaceholder={t('searchPlaceholder')}
            meta={<SettingsTableClear table={table} />}
          />
          <div className="org-settings-users-table-wrap">
            <table className="org-settings-users-table" aria-label={tc('workflows')}>
              <SettingsTableHead table={table} />
              <tbody>
                {table.shown.length === 0 && <SettingsTableNoMatch colSpan={columns.length} />}
                {table.paged.pageRows.map((row) => (
                  <tr key={catalogKey(row)} data-workflow={catalogKey(row)}>
                    <td className="align-top">
                      <p className="font-medium">{row.display_name}</p>
                      {row.description ? (
                        <p dir="auto" className="line-clamp-2 text-xs text-muted-foreground own-direction" title={row.description}>
                          {row.description}
                        </p>
                      ) : null}
                    </td>
                    <td>
                      <Badge variant={row.type === 'pipeline' ? 'warning' : 'primary'}>{row.type}</Badge>
                    </td>
                    <td className="truncate text-muted-foreground">{row.module_id}</td>
                    <td>
                      <Badge variant={row.orchestration ? 'info' : 'neutral'}>{orchestrationLabel(row, words)}</Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <TablePager total={table.shown.length} paged={table.paged} />
        </div>
      )}
    </div>
  );
}
