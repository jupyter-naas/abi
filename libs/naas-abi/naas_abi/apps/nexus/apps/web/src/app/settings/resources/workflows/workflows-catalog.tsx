'use client';

/**
 * Platform settings › Resources › Workflows: every workflow and pipeline the platform's modules
 * bring, read only (module, type, description), and whether Orchestrations shows it (the jobs
 * runtime runs it) or only agents and the API run it. Which workspaces may run each is their
 * own offer's: Settings › Modules, and Settings › Orchestrations.
 */
import { useEffect, useState } from 'react';
import { Workflow } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { SettingsTableToolbar, countLabel } from '@/components/settings/settings-ui';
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
  CATALOG_COLUMNS,
  CATALOG_EXPORT_HEADERS,
  catalogCellValues,
  catalogExportRow,
  catalogKey,
  catalogSearchTexts,
  fetchWorkflowCatalog,
  orchestrationLabel,
  type CatalogWorkflow,
} from './workflows-catalog-model';

export function WorkflowCatalog({ load = fetchWorkflowCatalog }: { load?: () => Promise<CatalogWorkflow[]> }) {
  const [rows, setRows] = useState<CatalogWorkflow[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let alive = true;
    load()
      .then((found) => alive && setRows(found))
      .catch((e: unknown) => {
        if (!alive) return;
        setRows([]);
        setError(e instanceof Error ? e.message : 'Could not load the workflows.');
      });
    return () => {
      alive = false;
    };
  }, [load]);

  const table = useSettingsTable({
    rows: rows ?? [],
    columns: CATALOG_COLUMNS,
    cellValues: catalogCellValues,
    searchTexts: catalogSearchTexts,
    initialSort: 'module',
  });
  const all = rows ?? [];
  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(CATALOG_EXPORT_HEADERS, table.shown.map(catalogExportRow), format, `workflows_${date}`, 'Workflows');
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Workflows"
        badge={rows ? countLabel(table.shown.length, all.length, 'workflow') : undefined}
        description="Every workflow and pipeline of the platform's modules, and whether Orchestrations shows it. Workspaces enable them in their own settings."
        actions={<UsersExportMenu onExport={exportShown} disabled={table.shown.length === 0} />}
      />
      {error && <Notice tone="error">{error}</Notice>}
      {rows === null ? (
        <Loading label="Loading workflows…" />
      ) : all.length === 0 ? (
        <EmptyState
          framed
          icon={<Workflow size={40} className="opacity-40" />}
          title="No workflows"
          description="The platform's modules declare no workflow or pipeline."
        />
      ) : (
        <div className="space-y-4">
          <SettingsTableToolbar
            search={table.search}
            onSearchChange={table.setSearch}
            searchPlaceholder="Search workflows..."
            meta={<SettingsTableClear table={table} />}
          />
          <div className="org-settings-users-table-wrap">
            <table className="org-settings-users-table" aria-label="Workflows">
              <SettingsTableHead table={table} />
              <tbody>
                {table.shown.length === 0 && <SettingsTableNoMatch colSpan={CATALOG_COLUMNS.length} noun="workflows" />}
                {table.paged.pageRows.map((row) => (
                  <tr key={catalogKey(row)} data-workflow={catalogKey(row)}>
                    <td className="align-top">
                      <p className="font-medium">{row.display_name}</p>
                      {row.description ? (
                        <p className="line-clamp-2 text-xs text-muted-foreground" title={row.description}>
                          {row.description}
                        </p>
                      ) : null}
                    </td>
                    <td>
                      <Badge variant={row.type === 'pipeline' ? 'warning' : 'primary'}>{row.type}</Badge>
                    </td>
                    <td className="truncate text-muted-foreground">{row.module_id}</td>
                    <td>
                      <Badge variant={row.orchestration ? 'info' : 'neutral'}>{orchestrationLabel(row)}</Badge>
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
