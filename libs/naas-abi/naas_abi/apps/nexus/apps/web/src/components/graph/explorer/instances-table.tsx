'use client';

/**
 * The instances of the Knowledge graph page as a settings table, as the Datasets table: headers
 * that sort and filter, Export (CSV, Excel) of the rows shown, the same cells and states. The
 * rows are one page the server read (`explorer/instances`): the server pages them (the page's
 * `ServerTablePager`), the headers sort and filter that page, and the table says so.
 */
import { useEffect, useMemo, useRef, type ReactNode } from 'react';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
  type SettingsColumn,
} from '@/components/settings/users-table/settings-table';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import { DataGridCell } from '@/components/datasets/data-grid';
import type { ApiDiscoveryInstance } from '../individuals-table';

const RDFS_LABEL = 'http://www.w3.org/2000/01/rdf-schema#label';

export type InstanceColumn = 'label' | 'class' | 'graph' | 'uri' | 'bucket' | 'outgoing' | 'incoming' | 'properties';

const COUNTS = {
  outgoing: 'domain_relations_count',
  incoming: 'range_relations_count',
  properties: 'properties_count',
} as const satisfies Partial<Record<InstanceColumn, keyof ApiDiscoveryInstance>>;

/** The last segment of an IRI (after `#` or `/`), the IRI itself when it has none. */
export function compactUri(uri: string): string {
  if (!uri) return '';
  for (const sep of ['#', '/']) {
    if (uri.includes(sep)) {
      const tail = uri.split(sep).pop();
      if (tail) return tail;
    }
  }
  return uri;
}

/** What a row is called: its label, its `rdfs:label`, else the end of its IRI. */
export function instanceLabel(instance: ApiDiscoveryInstance): string {
  return instance.label || instance.properties?.[RDFS_LABEL] || compactUri(instance.uri);
}

/** A row's key: an instance shows once per graph it is in. */
export const instanceKey = (instance: ApiDiscoveryInstance) => `${instance.graph_uri ?? ''}:${instance.uri}`;

/** The columns, `graph` only when the rows may come from several graphs. */
export function instanceColumns(showGraph: boolean): SettingsColumn<InstanceColumn>[] {
  return [
    { id: 'label', label: 'Label' },
    { id: 'class', label: 'Class' },
    ...(showGraph ? [{ id: 'graph' as const, label: 'Graph' }] : []),
    { id: 'uri', label: 'URI' },
    { id: 'bucket', label: 'Bucket' },
    { id: 'outgoing', label: 'Outgoing', className: 'w-24' },
    { id: 'incoming', label: 'Incoming', className: 'w-24' },
    { id: 'properties', label: 'Properties', className: 'w-24' },
  ];
}

/** A cell as text: what its funnel, its sort and the export read; '' is empty. */
export function instanceCell(
  instance: ApiDiscoveryInstance,
  column: InstanceColumn,
  graphLabels: Record<string, string>,
): string {
  switch (column) {
    case 'label':
      return instanceLabel(instance);
    case 'class':
      return instance.class_label || compactUri(instance.class_uri);
    case 'graph':
      return instance.graph_uri ? graphLabels[instance.graph_uri] || compactUri(instance.graph_uri) : '';
    case 'uri':
      return instance.uri;
    case 'bucket':
      return instance.bfo_bucket_label ?? '';
    default: {
      const count = instance[COUNTS[column]];
      return typeof count === 'number' ? String(count) : '';
    }
  }
}

/** The export of the rows a table shows, for a menu outside it. */
export interface InstancesExporter {
  run: (format: UsersExportFormat) => void;
  /** The rows it would export: none disables the menu. */
  rows: number;
}

export function InstancesTable({
  instances,
  graphLabels,
  showGraph,
  selected,
  onOpen,
  exportName,
  note,
  onExporter,
}: {
  /** The page of instances the server read. */
  instances: ApiDiscoveryInstance[];
  graphLabels: Record<string, string>;
  /** The Graph column: the rows span several graphs. */
  showGraph: boolean;
  /** The instance the inspector shows: its row is marked. */
  selected?: ApiDiscoveryInstance | null;
  /** A row click opens its instance (the inspector); none, the rows are read only. */
  onOpen?: (instance: ApiDiscoveryInstance) => void;
  /** The export's file name, before its date. */
  exportName: string;
  /** More of the line above the table (what one row is). */
  note?: ReactNode;
  /**
   * The page shows Export elsewhere (its header): the table hands it the export of the rows
   * shown, and none when it unmounts. Without it, Export sits above the table.
   */
  onExporter?: (exporter: InstancesExporter | null) => void;
}) {
  const columns = useMemo(() => instanceColumns(showGraph), [showGraph]);
  const table = useSettingsTable({
    rows: instances,
    columns,
    cellValues: (row: ApiDiscoveryInstance, column: InstanceColumn) => {
      const text = instanceCell(row, column, graphLabels);
      return text === '' ? [] : [text];
    },
    searchTexts: () => [],
    sortValue: (row: ApiDiscoveryInstance, column: InstanceColumn) => {
      if (column in COUNTS) return row[COUNTS[column as keyof typeof COUNTS]] ?? -1;
      return instanceCell(row, column, graphLabels);
    },
    initialSort: 'label',
    // The server pages: the table shows its page whole (100 is the largest page it asks for).
    initialPageSize: 100,
  });
  const shown = table.shown;
  const selectedKey = selected ? instanceKey(selected) : null;

  const exportShown = (format: UsersExportFormat) =>
    downloadTableExport(
      columns.map((c) => c.label),
      shown.map((row) => columns.map((c) => instanceCell(row, c.id, graphLabels))),
      format,
      `${exportName}_${new Date().toISOString().slice(0, 10)}`,
      'Instances',
    );

  // The latest rows shown, read when the header's Export is used.
  const exportRef = useRef(exportShown);
  exportRef.current = exportShown;
  useEffect(() => {
    onExporter?.({ run: (format) => exportRef.current(format), rows: shown.length });
  }, [onExporter, shown.length]);
  useEffect(() => () => onExporter?.(null), [onExporter]);

  return (
    <div className="knowledge-graph-instances-table space-y-4" data-instances-table>
      <div className="flex items-center justify-between gap-3">
        <p className="data-grid-footer m-0 text-xs text-muted-foreground" data-field="instances-shown">
          {instances.length.toLocaleString()} {instances.length === 1 ? 'instance' : 'instances'} on this page
          {note ? <> · {note}</> : null}
          {' · '}
          <span title="The server pages the instances; a header sorts and filters the page shown.">
            headers sort and filter this page
          </span>
          {table.narrowed ? (
            <>
              {' · '}
              <SettingsTableClear table={table} />
            </>
          ) : null}
        </p>
        {onExporter ? null : <UsersExportMenu onExport={exportShown} disabled={shown.length === 0} />}
      </div>
      <div className="org-settings-users-table-wrap">
        <table className="org-settings-users-table" aria-label="Instances">
          <SettingsTableHead table={table} />
          <tbody>
            {shown.length === 0 && <SettingsTableNoMatch colSpan={columns.length} noun="instances" />}
            {shown.map((instance) => {
              const key = instanceKey(instance);
              const label = instanceLabel(instance);
              return (
                <tr
                  key={key}
                  data-row={key}
                  data-selected={key === selectedKey || undefined}
                  aria-selected={onOpen ? key === selectedKey : undefined}
                  className={onOpen ? 'knowledge-graph-instance-row' : undefined}
                  onClick={onOpen ? () => onOpen(instance) : undefined}
                >
                  {columns.map((column) => {
                    switch (column.id) {
                      case 'label':
                        return (
                          <td key="label" title={label}>
                            {onOpen ? (
                              <button
                                type="button"
                                className="knowledge-graph-instance-open"
                                data-action="open-instance"
                                onClick={(event) => {
                                  event.stopPropagation();
                                  onOpen(instance);
                                }}
                              >
                                {label}
                              </button>
                            ) : (
                              label
                            )}
                          </td>
                        );
                      case 'class':
                        return (
                          <td key="class" title={instance.class_uri}>
                            <DataGridCell value={instanceCell(instance, 'class', graphLabels)} />
                          </td>
                        );
                      case 'graph':
                        return (
                          <td key="graph" title={instance.graph_uri}>
                            <DataGridCell value={instanceCell(instance, 'graph', graphLabels)} />
                          </td>
                        );
                      case 'uri':
                        return (
                          <td key="uri" className="font-mono text-muted-foreground" title={instance.uri}>
                            {compactUri(instance.uri)}
                          </td>
                        );
                      case 'bucket':
                        return (
                          <td key="bucket">
                            <DataGridCell value={instance.bfo_bucket_label} />
                          </td>
                        );
                      default: {
                        const count = instance[COUNTS[column.id]];
                        return (
                          <td key={column.id} className="text-right tabular-nums">
                            <DataGridCell value={count} />
                          </td>
                        );
                      }
                    }
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
