'use client';

/** A table's columns: the data browser's list (name, type badge, key and partition markers), and
 *  the table page's sortable, filterable table. */
import { useCallback, useMemo } from 'react';
import { KeyRound, Layers } from 'lucide-react';
import { useTranslations } from 'next-intl';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
  type SettingsColumn,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import type { DatasetColumn, DatasetPartition } from './datasets-types';
import './dataset-table.css';

export function DatasetSchemaList({
  columns,
  primaryKey = [],
  partitions = [],
}: {
  columns: readonly DatasetColumn[];
  primaryKey?: readonly string[];
  partitions?: readonly DatasetPartition[];
}) {
  const t = useTranslations('datasets.schema');
  const keys = new Set(primaryKey);
  const parts = new Map(partitions.map((p) => [p.column, p.transform]));
  return (
    <ul className="datasets-schema" aria-label={t('columns')}>
      {columns.map((c) => {
        const transform = parts.get(c.name);
        return (
          <li key={c.name} className="datasets-schema-column">
            <span className="datasets-schema-name">{c.name}</span>
            {c.type && <span className={`datasets-schema-type datasets-schema-type-${c.type.toLowerCase()}`}>{c.type}</span>}
            {keys.has(c.name) && (
              <span className="datasets-schema-marker" title={t('primaryKeyHint')}>
                <KeyRound size={11} aria-hidden="true" /> {t('keyMarker')}
              </span>
            )}
            {transform !== undefined && (
              <span className="datasets-schema-marker" title={t('partitionHint')}>
                <Layers size={11} aria-hidden="true" />
                {partitionText(t, transform)}
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export type SchemaColumnId = 'position' | 'name' | 'type' | 'key' | 'partition';

/** One row per column of the table. */
export interface SchemaRow {
  position: number;
  name: string;
  type: string;
  key: boolean;
  /** Its partition transform ("identity", "month"…), null when it does not partition. */
  partition: string | null;
}

type SchemaT = ReturnType<typeof useTranslations<'datasets.schema'>>;

/** The schema table's columns, named in the page's language. */
export function schemaColumns(t: SchemaT): SettingsColumn<SchemaColumnId>[] {
  return [
    { id: 'position', label: '#', className: 'w-16' },
    { id: 'name', label: t('column') },
    { id: 'type', label: t('type') },
    { id: 'key', label: t('primaryKey') },
    { id: 'partition', label: t('partition') },
  ];
}

export function schemaRows(
  columns: readonly DatasetColumn[],
  primaryKey: readonly string[] = [],
  partitions: readonly DatasetPartition[] = [],
): SchemaRow[] {
  const keys = new Set(primaryKey);
  const parts = new Map(partitions.map((p) => [p.column, p.transform]));
  return columns.map((c, index) => ({
    position: index + 1,
    name: c.name,
    type: c.type ?? '',
    key: keys.has(c.name),
    partition: parts.get(c.name) ?? null,
  }));
}

const partitionText = (t: SchemaT, transform: string | null): string =>
  transform === null ? '' : transform === 'identity' ? t('partitionMarker') : t('partitionBy', { transform });

/** What a column's funnel and its export read of a row. */
export function schemaCellValues(t: SchemaT, row: SchemaRow, column: SchemaColumnId): string[] {
  switch (column) {
    case 'position':
      return [String(row.position)];
    case 'name':
      return [row.name];
    case 'type':
      return row.type ? [row.type] : [];
    case 'key':
      return [row.key ? t('yes') : t('no')];
    case 'partition':
      return row.partition === null ? [] : [partitionText(t, row.partition)];
  }
}

/**
 * A table's columns as a settings table (as Workspace › Features): one row per column, sorted
 * and filtered by its headers, 100 a page.
 */
export function DatasetSchemaTable({
  columns,
  primaryKey = [],
  partitions = [],
}: {
  columns: readonly DatasetColumn[];
  primaryKey?: readonly string[];
  partitions?: readonly DatasetPartition[];
}) {
  const t = useTranslations('datasets.schema');
  const rows = useMemo(() => schemaRows(columns, primaryKey, partitions), [columns, primaryKey, partitions]);
  const tableColumns = useMemo(() => schemaColumns(t), [t]);
  const cellValues = useCallback((row: SchemaRow, column: SchemaColumnId) => schemaCellValues(t, row, column), [t]);
  const table = useSettingsTable({
    rows,
    columns: tableColumns,
    cellValues,
    searchTexts: () => [],
    sortValue: (row: SchemaRow, column: SchemaColumnId) =>
      column === 'position' ? row.position : cellValues(row, column).join(', '),
    initialSort: 'position',
    initialPageSize: 100,
  });
  return (
    <div className="space-y-4" data-schema-table>
      {table.narrowed ? (
        <p className="text-xs text-muted-foreground">
          <SettingsTableClear table={table} />
        </p>
      ) : null}
      <div className="org-settings-users-table-wrap">
        <table className="org-settings-users-table" aria-label={t('columns')}>
          <SettingsTableHead table={table} />
          <tbody>
            {table.shown.length === 0 && <SettingsTableNoMatch colSpan={tableColumns.length} noun={t('noun')} />}
            {table.paged.pageRows.map((row) => (
              <tr key={row.name} data-column={row.name}>
                <td className="text-muted-foreground tabular-nums">{row.position}</td>
                <td>
                  <span className="datasets-schema-name">{row.name}</span>
                </td>
                <td>
                  {row.type ? (
                    <span className={`datasets-schema-type datasets-schema-type-${row.type.toLowerCase()}`}>{row.type}</span>
                  ) : null}
                </td>
                <td>
                  {row.key ? (
                    <span className="datasets-schema-marker" title={t('primaryKeyHint')}>
                      <KeyRound size={11} aria-hidden="true" /> {t('keyMarker')}
                    </span>
                  ) : null}
                </td>
                <td>
                  {row.partition !== null ? (
                    <span className="datasets-schema-marker" title={t('partitionHint')}>
                      <Layers size={11} aria-hidden="true" />
                      {partitionText(t, row.partition)}
                    </span>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <TablePager total={table.shown.length} paged={table.paged} />
    </div>
  );
}
