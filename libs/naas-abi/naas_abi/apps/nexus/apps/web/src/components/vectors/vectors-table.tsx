'use client';

/**
 * The Vectors tab: a collection's stored vectors as a settings table (Settings › Users' table:
 * its headers sort and filter, 20 a page, Export of the rows shown). One column per payload
 * field, then one per metadata field (`metadata.<key>`). The API pages with a cursor: "Load
 * more" reads the next page (`next_cursor`) after the rows loaded. Each row offers "More like
 * this" (a search by its id); owners and admins also select rows and delete them.
 */
import { useMemo, useState } from 'react';
import { ScanSearch, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Spinner } from '@/components/ui/spinner';
import { SelectAllCell, SelectRowCell, useRowSelection } from '@/components/settings/bulk-access';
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
import { cellText, formatCount, plural, type DocumentFields } from './vectors-model';
import type { VectorDocument } from './vectors-types';
import '@/app/organizations/[orgId]/settings/users/users.css';

const ROW = 'row';
const ID = 'id';
const payloadColumn = (key: string) => `p:${key}`;
const metadataColumn = (key: string) => `m:${key}`;

/** The value of a column of a row: its id, a payload field or a metadata field. */
export function vectorCellValue(document: VectorDocument, column: string): unknown {
  if (column === ID) return document.id;
  if (column.startsWith('p:')) return document.payload?.[column.slice(2)];
  if (column.startsWith('m:')) return document.metadata?.[column.slice(2)];
  return undefined;
}

/** A loaded vector and its place in the store's order (1 first): "Load more" adds at the end. */
interface VectorRow {
  position: number;
  document: VectorDocument;
}

/** The table's columns: '#', the id, each payload field, each metadata field (`metadata.<key>`). */
export function vectorColumns(fields: DocumentFields): SettingsColumn<string>[] {
  return [
    { id: ROW, label: '#', className: 'w-14' },
    { id: ID, label: 'ID' },
    ...fields.payload.map((key) => ({ id: payloadColumn(key), label: key })),
    ...fields.metadata.map((key) => ({ id: metadataColumn(key), label: `metadata.${key}` })),
  ];
}

function Cell({ value }: { value: unknown }) {
  const text = cellText(value);
  if (!text) return <span className="vector-cell vector-cell--empty">—</span>;
  return (
    <span className="vector-cell" title={text.length > 40 ? text : undefined}>
      {text}
    </span>
  );
}

export function VectorsTable({
  documents,
  fields,
  total,
  nextCursor,
  loadingMore = false,
  onLoadMore,
  canDelete = false,
  onDelete,
  onMoreLikeThis,
  exportName,
}: {
  /** Every vector loaded so far, in the store's order. */
  documents: VectorDocument[];
  fields: DocumentFields;
  /** Vectors in the collection: "50 of 1,200 loaded". */
  total: number | null;
  /** More to read after these (the last page's `next_cursor`). */
  nextCursor: string | null;
  loadingMore?: boolean;
  onLoadMore: () => void;
  /** Owners and admins: rows to select and delete. */
  canDelete?: boolean;
  onDelete?: (ids: string[]) => Promise<void>;
  /** Search the collection by this vector's id. */
  onMoreLikeThis?: (id: string) => void;
  /** The export's file name, before its date. */
  exportName: string;
}) {
  const columns = useMemo(() => vectorColumns(fields), [fields]);
  const dataColumns = useMemo(() => columns.filter((column) => column.id !== ROW), [columns]);
  const rows = useMemo<VectorRow[]>(() => documents.map((document, index) => ({ position: index + 1, document })), [documents]);
  // '#' first: the vectors open in the store's order, a header click sorts them otherwise.
  const table = useSettingsTable({
    rows,
    columns,
    cellValues: (row: VectorRow, column: string) => {
      if (column === ROW) return [String(row.position)];
      const text = cellText(vectorCellValue(row.document, column));
      return text === '' ? [] : [text];
    },
    searchTexts: ({ document }: VectorRow) => [
      document.id,
      ...Object.values(document.payload ?? {}).map(cellText),
      ...Object.values(document.metadata ?? {}).map(cellText),
    ],
    sortValue: (row: VectorRow, column: string) => {
      if (column === ROW) return row.position;
      const value = vectorCellValue(row.document, column);
      return typeof value === 'number' ? value : cellText(value);
    },
    initialSort: ROW,
  });
  const shown = table.shown;
  const keys = useMemo(() => (canDelete ? shown.map((row) => row.document.id) : []), [canDelete, shown]);
  const selection = useRowSelection(keys);
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const selected = [...selection.selected];

  const exportShown = (format: UsersExportFormat) =>
    downloadTableExport(
      dataColumns.map((c) => c.label),
      shown.map(({ document }) => dataColumns.map((c) => cellText(vectorCellValue(document, c.id)))),
      format,
      `${exportName}_${new Date().toISOString().slice(0, 10)}`,
      'Vectors',
    );

  const remove = async () => {
    if (!onDelete) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await onDelete(selected);
      selection.clear();
      setConfirming(false);
    } catch (failure) {
      setDeleteError(failure instanceof Error ? failure.message : 'Could not delete the vectors.');
    } finally {
      setDeleting(false);
    }
  };

  const span = columns.length + (canDelete ? 1 : 0) + (onMoreLikeThis ? 1 : 0);

  return (
    <div className="space-y-4" data-vectors-table="">
      <div className="vector-collection-bar">
        <input
          type="search"
          aria-label="Search the vectors loaded"
          placeholder="Search the vectors loaded…"
          value={table.search}
          onChange={(event) => table.setSearch(event.target.value)}
          className="h-8 w-64 border border-input bg-background px-2 text-xs"
        />
        <span className="text-xs text-muted-foreground" data-loaded="">
          {total !== null && total > documents.length
            ? `${formatCount(documents.length)} of ${formatCount(total)} vectors loaded`
            : plural(documents.length, 'vector')}
          {table.narrowed ? (
            <>
              {' · '}
              <SettingsTableClear table={table} />
            </>
          ) : null}
        </span>
        <span className="vector-collection-bar__end">
          {canDelete && selected.length > 0 ? (
            <Button
              size="sm"
              variant="destructive-ghost"
              onClick={() => {
                setDeleteError(null);
                setConfirming(true);
              }}
              data-action="delete-selected"
            >
              <Trash2 size={14} aria-hidden="true" />
              Delete {plural(selected.length, 'vector')}
            </Button>
          ) : null}
          <UsersExportMenu onExport={exportShown} disabled={shown.length === 0} />
        </span>
      </div>
      <div className="org-settings-users-table-wrap">
        <table className="org-settings-users-table" aria-label="Vectors">
          <SettingsTableHead
            table={table}
            leading={
              canDelete ? <SelectAllCell selection={selection} keys={keys} noun="vector" disabled={deleting} /> : undefined
            }
            trailing={onMoreLikeThis ? <th aria-label="Actions" /> : undefined}
          />
          <tbody>
            {shown.length === 0 && <SettingsTableNoMatch colSpan={span} noun="vectors" />}
            {table.paged.pageRows.map(({ position, document }) => (
              <tr key={document.id} data-vector={document.id}>
                {canDelete ? (
                  <SelectRowCell selection={selection} rowKey={document.id} label={document.id} disabled={deleting} />
                ) : null}
                <td className="text-muted-foreground tabular-nums">{position}</td>
                {dataColumns.map((column) => (
                  <td key={column.id} className={column.id === ID ? 'vector-id' : undefined}>
                    <Cell value={vectorCellValue(document, column.id)} />
                  </td>
                ))}
                {onMoreLikeThis ? (
                  <td className="text-right">
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => onMoreLikeThis(document.id)}
                      data-action="more-like-this"
                      title="Search the vectors nearest to this one"
                    >
                      <ScanSearch size={14} aria-hidden="true" />
                      More like this
                    </Button>
                  </td>
                ) : null}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <TablePager total={shown.length} paged={table.paged} />
      {nextCursor ? (
        <div className="flex justify-center">
          <Button variant="secondary" size="sm" onClick={onLoadMore} disabled={loadingMore} data-action="load-more">
            {loadingMore ? <Spinner size={14} /> : null}
            Load more vectors
          </Button>
        </div>
      ) : null}
      <ConfirmDialog
        open={confirming}
        title={`Delete ${plural(selected.length, 'vector')}?`}
        description="They leave the collection for good: searches stop finding them."
        confirmLabel="Delete"
        busy={deleting}
        error={deleteError}
        onConfirm={() => void remove()}
        onCancel={() => setConfirming(false)}
      />
    </div>
  );
}
