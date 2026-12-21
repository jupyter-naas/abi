'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import {
  AlertCircle,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Download,
  Filter,
  Table2,
  X,
} from 'lucide-react';
import { authFetch } from '@/stores/auth';
import { ColumnFilterPopover } from '@/components/graph/explore/ColumnFilterPopover';
import { isBlank, type ColumnFilterState } from '@/lib/graph-query/filters';
import type { FacetBucket } from '@/lib/graph-query/types';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';
import { rowMatchesColumnFilter } from '@/components/settings/users-table/users-table-filter';
import {
  downloadTableExport,
  type UsersExportFormat,
} from '@/components/settings/users-table/users-table-export';
import {
  cellText,
  compareCells,
  NULL_LABEL,
  REDACTED_LABEL,
  type CellValue,
} from '../../lib/table-cells';
import { PLATFORM_TABLES_PATH, platformRowId, platformRowPath } from '../../lib/tables';
import { matchesSearch } from '../../lib/search';
import { pageWindow, TABLE_PAGE_SIZE } from '../../lib/pagination';
import { fetchTableSchema, SchemaTable, type SchemaState } from '../../components/schema-table';
import '@/app/organizations/[orgId]/settings/users/users.css';
import { countFacets, readApiError, safeDecode } from '../../lib/page-helpers';
import { SearchBox } from '@/components/ui/search-box';

/** One table, as `GET /api/admin/tables/{name}` returns it. */
interface PlatformTable {
  name: string;
  label: string;
  description: string;
  columns: string[];
  rows: Record<string, CellValue>[];
  total: number;
  truncated: boolean;
  /** Columns that make up the row id; empty when rows cannot be opened. */
  primary_key?: string[];
}

type SortDir = 'asc' | 'desc';

/**
 * One table: every column and row, with sorting, per-column filters and
 * export. Secret columns arrive masked. Click a row to open its page; close
 * goes back to Nexus tables as it was left.
 */
export default function PlatformTablePage() {
  const params = useParams<{ table: string }>();
  const tableName = safeDecode(params?.table ?? '');
  const t = useTranslations('settings.platform.tables');
  const tc = useTranslations('common');
  const text = useText();
  const router = useRouter();
  const [table, setTable] = useState<PlatformTable | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<Text>('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(0);
  const tableWrapRef = useRef<HTMLDivElement>(null);
  const [showSchema, setShowSchema] = useState(false);
  const [schema, setSchema] = useState<SchemaState | null>(null);
  const [sortKey, setSortKey] = useState<string | null>(null);
  const [sortDir, setSortDir] = useState<SortDir>('asc');
  const [columnFilters, setColumnFilters] = useState<Record<string, ColumnFilterState>>({});
  const [openFilter, setOpenFilter] = useState<{ id: string; left: number; top: number } | null>(
    null
  );

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError('');
    setTable(null);
    setSortKey(null);
    setColumnFilters({});
    setOpenFilter(null);
    setSearch('');
    setShowSchema(false);
    setSchema(null);
    (async () => {
      try {
        const res = await authFetch(`/api/admin/tables/${encodeURIComponent(tableName)}`);
        if (cancelled) return;
        if (!res.ok) {
          setLoadError(
            res.status === 404
              ? await readApiError(res, msg('settings.platform.tables.table.notAvailable'))
              : await readApiError(res, msg('settings.platform.tables.table.loadFailedStatus', { name: tableName, status: res.status }))
          );
          return;
        }
        const loaded: PlatformTable = await res.json();
        setTable(loaded);
      } catch {
        if (!cancelled) setLoadError(msg('settings.platform.tables.table.loadFailed', { name: tableName }));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [tableName]);

  const columns = useMemo(() => table?.columns ?? [], [table]);
  const rows = useMemo(() => table?.rows ?? [], [table]);

  const visibleRows = useMemo(() => {
    const filtered = rows.filter(
      (row) =>
        matchesSearch(
          columns.map((column) => cellText(row[column])),
          search
        ) &&
        columns.every((column) =>
          rowMatchesColumnFilter([cellText(row[column])], columnFilters[column])
        )
    );
    if (sortKey) {
      filtered.sort((a, b) => {
        const cmp = compareCells(a[sortKey], b[sortKey]);
        return sortDir === 'asc' ? cmp : -cmp;
      });
    }
    return filtered;
  }, [rows, columns, search, columnFilters, sortKey, sortDir]);

  // A new search, filter or sort starts again from the first page.
  useEffect(() => {
    setPage(0);
  }, [table, search, columnFilters, sortKey, sortDir]);

  const pager = pageWindow(visibleRows.length, page);
  const pagedRows = visibleRows.slice(pager.start, pager.end);

  const goToPage = (next: number) => {
    setPage(next);
    tableWrapRef.current?.scrollTo({ top: 0 });
  };

  const loadFacets = useCallback(
    async (columnId: string, search: string): Promise<FacetBucket[]> => {
      const query = search.trim().toLowerCase();
      const values = rows.map((row) => cellText(row[columnId]));
      return countFacets(values).filter((bucket) => bucket.value.toLowerCase().includes(query));
    },
    [rows]
  );

  const toggleSort = (column: string) => {
    if (sortKey === column) {
      setSortDir((current) => (current === 'asc' ? 'desc' : 'asc'));
      return;
    }
    setSortKey(column);
    setSortDir('asc');
  };

  const toggleSchema = async () => {
    const next = !showSchema;
    setShowSchema(next);
    if (!next || schema?.status === 'ready') return;
    setSchema({ status: 'loading' });
    setSchema(await fetchTableSchema(tableName));
  };

  const clearFilter = (column: string) =>
    setColumnFilters((current) => {
      const next = { ...current };
      delete next[column];
      return next;
    });

  const hasActiveFilters = columns.some((column) => !isBlank(columnFilters[column]));

  const exportVisibleRows = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(
      columns,
      visibleRows.map((row) => columns.map((column) => cellText(row[column]))),
      format,
      `${tableName}_${date}`,
      tableName
    );
  };

  return (
    <div className="org-settings-users-page platform-table-page">
      <div className="org-settings-users-main">
        <OrgSettingsPageHeader
          title={table?.label ?? tableName}
          badge={
            table
              ? t('table.badge', { name: tableName, rows: table.total, columns: columns.length })
              : tableName
          }
          subtitle={table?.description ?? ''}
          actions={
            <div className="platform-table-actions">
            <DropdownMenu.Root>
              <DropdownMenu.Trigger asChild>
                <button
                  type="button"
                  className="org-settings-users-secondary-button"
                  disabled={visibleRows.length === 0}
                >
                  <Download size={16} />
                  {tc('export')}
                  <ChevronDown size={14} />
                </button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content
                  align="end"
                  sideOffset={4}
                  className="org-settings-users-export-menu"
                >
                  <DropdownMenu.Item
                    className="org-settings-users-export-item"
                    onSelect={() => exportVisibleRows('csv')}
                  >
                    CSV
                  </DropdownMenu.Item>
                  <DropdownMenu.Item
                    className="org-settings-users-export-item"
                    onSelect={() => exportVisibleRows('xlsx')}
                  >
                    {t('table.excel')}
                  </DropdownMenu.Item>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>
            <button
              type="button"
              className="platform-table-close"
              onClick={() => router.push(PLATFORM_TABLES_PATH)}
              aria-label={t('table.closeLabel')}
              title={tc('close')}
            >
              <X size={16} />
            </button>
            </div>
          }
        />

        <div className="platform-table-schema-toggle-row">
          <button
            type="button"
            className="org-settings-users-secondary-button"
            onClick={() => void toggleSchema()}
            aria-expanded={showSchema}
          >
            {showSchema ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            {showSchema ? t('hideSchema') : t('showSchema')}
          </button>
        </div>

        {showSchema && (
          <div className="platform-table-schema-panel">
            <SchemaTable state={schema ?? undefined} />
          </div>
        )}

        <SearchBox
          value={search}
          onChange={setSearch}
          placeholder={t('table.searchPlaceholder')}
          label={t('table.searchLabel', { name: tableName })}
        />

        {loadError && (
          <div className="org-settings-users-alert" role="alert">
            <AlertCircle size={16} />
            <span>{text(loadError)}</span>
          </div>
        )}

        {table?.truncated && (
          <p className="org-settings-users-filter-meta">
            {t('table.truncated', { shown: rows.length, total: table.total })}
          </p>
        )}

        {(hasActiveFilters || search.trim()) && (
          <p className="org-settings-users-filter-meta">
            {t('table.filteredCount', { shown: visibleRows.length, total: rows.length })}
            <button
              type="button"
              className="org-settings-users-filter-clear"
              onClick={() => {
                setSearch('');
                setColumnFilters({});
              }}
            >
              {tc('clearSearchAndFilters')}
            </button>
          </p>
        )}

        <div className="org-settings-users-table-wrap" ref={tableWrapRef}>
          {loading ? (
            <div className="org-settings-loading">{t('table.loading', { name: tableName })}</div>
          ) : !table ? null : rows.length === 0 ? (
            <div className="org-settings-empty">
              <div className="org-settings-empty-icon">
                <Table2 size={24} />
              </div>
              <p className="org-settings-empty-title">{t('table.noRows')}</p>
              <p className="org-settings-empty-body">{t('table.columnsList', { columns: columns.join(', ') })}</p>
            </div>
          ) : (
            <table className="org-settings-users-table">
              <thead>
                <tr>
                  {columns.map((column) => {
                    const sorted = sortKey === column;
                    const active = !isBlank(columnFilters[column]);
                    return (
                      <th key={column}>
                        <div className="org-settings-users-th">
                          <button
                            type="button"
                            className="org-settings-users-sort"
                            onClick={() => toggleSort(column)}
                            title={tc('sort')}
                          >
                            <span>{column}</span>
                            {sorted && sortDir === 'asc' && <ChevronUp size={12} />}
                            {sorted && sortDir === 'desc' && <ChevronDown size={12} />}
                          </button>
                          <button
                            type="button"
                            className={`org-settings-users-filter${active ? ' is-active' : ''}`}
                            data-filter-trigger=""
                            title={tc('filter')}
                            onClick={(event) => {
                              if (openFilter?.id === column) {
                                setOpenFilter(null);
                                return;
                              }
                              const rect = event.currentTarget.getBoundingClientRect();
                              setOpenFilter({ id: column, left: rect.left, top: rect.bottom + 4 });
                            }}
                          >
                            <Filter size={11} />
                          </button>
                        </div>
                        {openFilter?.id === column && (
                          <ColumnFilterPopover
                            columnId={column}
                            label={column}
                            datatype="string"
                            facetable
                            anchor={{ left: openFilter.left, top: openFilter.top }}
                            state={columnFilters[column]}
                            onChange={(next) =>
                              setColumnFilters((current) => ({ ...current, [column]: next }))
                            }
                            onClear={() => clearFilter(column)}
                            loadFacets={loadFacets}
                            onClose={() => setOpenFilter(null)}
                          />
                        )}
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                {visibleRows.length === 0 && (
                  <tr>
                    <td colSpan={columns.length} className="org-settings-users-no-match">
                      {t('table.noMatch')}
                    </td>
                  </tr>
                )}
                {pagedRows.map((row, index) => {
                  const id = platformRowId(row, table.primary_key ?? []);
                  const open = id === null ? undefined : () => router.push(platformRowPath(tableName, id));
                  return (
                  <tr
                    key={id ?? index}
                    className={open ? 'platform-table-row-link' : undefined}
                    onClick={open}
                    onKeyDown={(event) => {
                      if (open && event.key === 'Enter') open();
                    }}
                    tabIndex={open ? 0 : undefined}
                    role={open ? 'link' : undefined}
                  >
                    {columns.map((column) => {
                      const cell = cellText(row[column]);
                      const className =
                        cell === NULL_LABEL && row[column] === null
                          ? 'platform-table-cell-null'
                          : cell === REDACTED_LABEL
                            ? 'platform-table-cell-redacted'
                            : undefined;
                      return (
                        <td key={column} className={className} title={cell}>
                          {cell}
                        </td>
                      );
                    })}
                  </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        {visibleRows.length > TABLE_PAGE_SIZE && (
          <nav className="platform-table-pager" aria-label={t('table.pagesLabel')}>
            <span>{t('table.rowsRange', { from: pager.start + 1, to: pager.end, total: visibleRows.length })}</span>
            <span className="platform-table-pager-controls">
              <button
                type="button"
                className="org-settings-users-secondary-button"
                onClick={() => goToPage(pager.page - 1)}
                disabled={pager.page === 0}
                aria-label={tc('previousPage')}
              >
                <ChevronLeft size={14} />
                {tc('previous')}
              </button>
              <span>{t('table.pageOf', { page: pager.page + 1, count: pager.pageCount })}</span>
              <button
                type="button"
                className="org-settings-users-secondary-button"
                onClick={() => goToPage(pager.page + 1)}
                disabled={pager.page >= pager.pageCount - 1}
                aria-label={tc('nextPage')}
              >
                {tc('next')}
                <ChevronRight size={14} />
              </button>
            </span>
          </nav>
        )}

        <p className="org-settings-footnote">
          {t('table.footnote', { limit: 2000 })}
        </p>
      </div>
    </div>
  );
}
