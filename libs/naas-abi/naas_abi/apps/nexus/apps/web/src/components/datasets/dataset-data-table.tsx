'use client';

/**
 * The Data tab: the table's first rows (a preview) as a settings table, as the Schema tab: its
 * headers sort and filter, 100 a page, Export (CSV, Excel) of the rows shown. No search: the
 * preview is a sample, SQL is where the table is searched. Export also connects the whole table to
 * Excel and Power BI, from a workspace (`connect`).
 */
import { useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
  type SettingsColumn,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import { ConnectTableDialog } from '@/components/connections/connection-dialog';
import type { ConnectedTable } from '@/lib/connections';
import { DataGridCell, useGridFooter } from './data-grid';

const ROW = 'row';

export interface DataRow {
  /** Its place in the preview, 1 first. */
  position: number;
  values: unknown[];
}

/** A cell as text: what its funnel, its sort and the export read; null and '' are empty. */
export function cellText(value: unknown): string {
  if (value === null || value === undefined) return '';
  return typeof value === 'string' ? value : typeof value === 'number' || typeof value === 'boolean' ? String(value) : JSON.stringify(value);
}

export function DatasetDataTable({
  columns,
  rows,
  total,
  exportName,
  connect = null,
}: {
  columns: { name: string; type?: string }[];
  rows: unknown[][];
  /** Rows in the whole table, when known: "100 of N rows". */
  total?: number | null;
  /** The export's file name, before its date. */
  exportName: string;
  /** The table to read live from Excel or Power BI; null offers no connection. */
  connect?: ConnectedTable | null;
}) {
  const [connecting, setConnecting] = useState(false);
  const t = useTranslations('datasets.grid');
  const gridFooter = useGridFooter();
  // '#' first: the preview opens in its own order, a header click sorts it otherwise.
  const tableColumns = useMemo<SettingsColumn<string>[]>(
    () => [{ id: ROW, label: '#', className: 'w-14' }, ...columns.map((c, index) => ({ id: String(index), label: c.name }))],
    [columns],
  );
  const records = useMemo<DataRow[]>(() => rows.map((values, index) => ({ position: index + 1, values })), [rows]);
  const table = useSettingsTable({
    rows: records,
    columns: tableColumns,
    cellValues: (row: DataRow, column: string) => {
      if (column === ROW) return [String(row.position)];
      const text = cellText(row.values[Number(column)]);
      return text === '' ? [] : [text];
    },
    searchTexts: () => [],
    sortValue: (row: DataRow, column: string) => {
      if (column === ROW) return row.position;
      const value = row.values[Number(column)];
      return typeof value === 'number' ? value : cellText(value);
    },
    initialSort: ROW,
    initialPageSize: 100,
  });
  const shown = table.shown;

  const exportShown = (format: UsersExportFormat) =>
    downloadTableExport(
      columns.map((c) => c.name),
      shown.map((row) => columns.map((_, index) => cellText(row.values[index]))),
      format,
      `${exportName}_${new Date().toISOString().slice(0, 10)}`,
      t('sheetName'),
    );

  return (
    <div className="space-y-4" data-data-table>
      <div className="flex items-center justify-between gap-3">
        <p className="data-grid-footer m-0 text-xs text-muted-foreground">
          {gridFooter(rows.length, total)}
          {table.narrowed ? (
            <>
              {' · '}
              <SettingsTableClear table={table} />
            </>
          ) : null}
        </p>
        <UsersExportMenu
          onExport={exportShown}
          disabled={shown.length === 0}
          connect={
            connect ? { label: t('connect'), note: t('connectNote'), onSelect: () => setConnecting(true) } : undefined
          }
        />
      </div>
      {connect && connecting ? <ConnectTableDialog table={connect} onClose={() => setConnecting(false)} /> : null}
      <div className="org-settings-users-table-wrap">
        <table className="org-settings-users-table" aria-label={t('rowsLabel')}>
          <SettingsTableHead table={table} />
          <tbody>
            {shown.length === 0 && <SettingsTableNoMatch colSpan={columns.length + 1} noun={t('noun')} />}
            {table.paged.pageRows.map((row) => (
              <tr key={row.position} data-row={row.position}>
                <td className="text-muted-foreground tabular-nums">{row.position}</td>
                {columns.map((c, index) => (
                  <td key={c.name} className={typeof row.values[index] === 'number' ? 'text-end tabular-nums' : undefined}>
                    <DataGridCell value={row.values[index]} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <TablePager total={shown.length} paged={table.paged} />
    </div>
  );
}
