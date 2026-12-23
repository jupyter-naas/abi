'use client';

/**
 * The Table tab: a collection's stored vectors as a settings table (Settings › Users' table:
 * its headers sort and filter, 20 a page, Export of the rows shown). One column per metadata
 * key (the API reads an older point's nested payload into its metadata). The API pages with
 * a cursor: "Load more" reads the next page (`next_cursor`) after the rows loaded. Owners and admins select
 * rows and delete them. Searching is the Search tab's: the table has no search box.
 */
import { useMemo, useState } from 'react';
import { Trash2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate, useText, type Text } from '@/i18n/message';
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
import { cellText, pointMetadata, type TextOf } from './vectors-model';
import type { VectorDocument } from './vectors-types';
import '@/app/organizations/[orgId]/settings/users/users.css';

const ROW = 'row';
const ID = 'id';
const metadataColumn = (key: string) => `m:${key}`;

/** The value of a column of a row: its id or a metadata key. */
export function vectorCellValue(document: VectorDocument, column: string): unknown {
  if (column === ID) return document.id;
  if (column.startsWith('m:')) return pointMetadata(document)[column.slice(2)];
  return undefined;
}

/** A loaded vector and its place in the store's order (1 first): "Load more" adds at the end. */
interface VectorRow {
  position: number;
  document: VectorDocument;
}

/** The table's columns: '#', the id, each metadata key (`text`: the page's, `useText()`). */
export function vectorColumns(keys: string[], text: TextOf = translate): SettingsColumn<string>[] {
  return [
    { id: ROW, label: '#', className: 'w-14' },
    { id: ID, label: text(msg('vectors.table.id')) },
    ...keys.map((key) => ({ id: metadataColumn(key), label: key })),
  ];
}

function Cell({ value }: { value: unknown }) {
  const text = cellText(value);
  if (!text) return <span className="vector-cell own-direction vector-cell--empty">—</span>;
  return (
    <span className="vector-cell own-direction" dir="auto" title={text.length > 40 ? text : undefined}>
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
  exportName,
  metadataHint,
}: {
  /** Every vector loaded so far, in the store's order. */
  documents: VectorDocument[];
  /** Their metadata keys: one column each. */
  fields: string[];
  /** Next to the Metadata label (Platform Settings, the store's own word). */
  metadataHint?: string | null;
  /** Vectors in the collection: "50 of 1,200 loaded". */
  total: number | null;
  /** More to read after these (the last page's `next_cursor`). */
  nextCursor: string | null;
  loadingMore?: boolean;
  onLoadMore: () => void;
  /** Owners and admins: rows to select and delete. */
  canDelete?: boolean;
  onDelete?: (ids: string[]) => Promise<void>;
  /** The export's file name, before its date. */
  exportName: string;
}) {
  const t = useTranslations('vectors.table');
  const tc = useTranslations('common');
  const text = useText();
  const columns = useMemo(() => vectorColumns(fields, text), [fields, text]);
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
      ...Object.values(pointMetadata(document)).map(cellText),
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
  const [deleteError, setDeleteError] = useState<Text | null>(null);
  const selected = [...selection.selected];

  const exportShown = (format: UsersExportFormat) =>
    downloadTableExport(
      dataColumns.map((c) => c.label),
      shown.map(({ document }) => dataColumns.map((c) => cellText(vectorCellValue(document, c.id)))),
      format,
      `${exportName}_${new Date().toISOString().slice(0, 10)}`,
      t('sheetName'),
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
      setDeleteError(failure instanceof Error && failure.message ? failure.message : msg('vectors.table.deleteFailed'));
    } finally {
      setDeleting(false);
    }
  };

  const span = columns.length + (canDelete ? 1 : 0);

  return (
    <div className="space-y-4" data-vectors-table="">
      <div className="vector-collection-bar">
        <span className="text-xs text-muted-foreground" data-loaded="">
          {total !== null && total > documents.length
            ? t('loadedOf', { loaded: documents.length, count: total })
            : t('count', { count: documents.length })}
          {' · '}
          <span data-metadata-label="">
            {metadataHint ? t('columnsHinted', { hint: metadataHint }) : t('columns')}
          </span>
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
              {t('deleteSelected', { count: selected.length })}
            </Button>
          ) : null}
          <UsersExportMenu onExport={exportShown} disabled={shown.length === 0} />
        </span>
      </div>
      <div className="org-settings-users-table-wrap">
        <table className="org-settings-users-table" aria-label={t('label')}>
          <SettingsTableHead
            table={table}
            leading={
              canDelete ? <SelectAllCell selection={selection} keys={keys} noun={t('noun')} disabled={deleting} /> : undefined
            }
          />
          <tbody>
            {shown.length === 0 && <SettingsTableNoMatch colSpan={span} noun={t('nounPlural')} />}
            {table.paged.pageRows.map(({ position, document }) => (
              <tr key={document.id} data-vector={document.id}>
                {canDelete ? (
                  <SelectRowCell selection={selection} rowKey={document.id} label={document.id} disabled={deleting} />
                ) : null}
                <td className="text-muted-foreground tabular-nums">{position}</td>
                {dataColumns.map((column) => (
                  <td key={column.id} className={column.id === ID ? 'vector-id own-direction' : undefined}>
                    <Cell value={vectorCellValue(document, column.id)} />
                  </td>
                ))}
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
            {t('loadMore')}
          </Button>
        </div>
      ) : null}
      <ConfirmDialog
        open={confirming}
        title={t('deleteTitle', { count: selected.length })}
        description={t('deleteDescription')}
        confirmLabel={tc('delete')}
        busy={deleting}
        error={deleteError ? text(deleteError) : null}
        onConfirm={() => void remove()}
        onCancel={() => setConfirming(false)}
      />
    </div>
  );
}
