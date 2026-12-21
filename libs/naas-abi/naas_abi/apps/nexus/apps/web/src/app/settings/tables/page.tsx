'use client';

import { Fragment, useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import { msg, UserError, useText, type Text } from '@/i18n/message';
import type { Formatter } from '@/i18n/format';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import {
  AlertCircle,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Download,
  Filter,
  Loader2,
} from 'lucide-react';
import {
  downloadJsonExport,
  downloadWorkbookExport,
} from '@/components/settings/users-table/users-table-export';
import { ColumnFilterPopover } from '@/components/graph/explore/ColumnFilterPopover';
import { isBlank } from '@/lib/graph-query/filters';
import type { FacetBucket } from '@/lib/graph-query/types';
import { rowMatchesColumnFilter } from '@/components/settings/users-table/users-table-filter';
import { authFetch } from '@/stores/auth';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';
import { matchesSearch } from '../lib/search';
import { fetchTableSchema, SchemaTable, type SchemaState } from '../components/schema-table';
import {
  buildJsonExport,
  buildWorkbookSheets,
  mapWithLimit,
  type ExportedTable,
} from '../lib/export-all';
import { platformTablePath, type PlatformTableSummary } from '../lib/tables';
import { useTablesView, type TablesColumnId as ColumnId } from '../lib/tables-view';
import '@/app/organizations/[orgId]/settings/users/users.css';
import { countFacets, readApiError } from '../lib/page-helpers';
import { SearchBox } from '@/components/ui/search-box';

function formatCount(format: Formatter, value: number | null): string {
  return value === null ? '—' : format.number(value);
}

/** The columns, by id: the page names each (`settings.platform.tables.columns`). */
const COLUMNS: { id: ColumnId; numeric?: boolean }[] = [
  { id: 'table' },
  { id: 'section' },
  { id: 'description' },
  { id: 'rows', numeric: true },
  { id: 'columns', numeric: true },
];

/** One row of the page: a registered table and its counts (null when missing here). */
type DashboardRow = PlatformTableSummary;

/** Filter values of a cell: the table filters on its name and its raw name. */
function cellValues(row: DashboardRow, columnId: ColumnId): string[] {
  if (columnId === 'table') return [row.label, row.name];
  if (columnId === 'section') return [row.section];
  if (columnId === 'description') return [row.description];
  const value = row[columnId];
  return [value === null ? '—' : String(value)];
}

function compareRows(a: DashboardRow, b: DashboardRow, columnId: ColumnId): number {
  if (columnId === 'rows' || columnId === 'columns') {
    return (a[columnId] ?? -1) - (b[columnId] ?? -1);
  }
  if (columnId === 'table') return a.label.localeCompare(b.label);
  return a[columnId].localeCompare(b[columnId]);
}

/**
 * Nexus tables: every table of the Nexus database, as the API's registry lists them,
 * with its section, row and column counts, sortable and filterable per column. Click
 * a table to open it; its chevron shows the schema here. Search, filters and sort stay
 * as they were when a table is closed.
 */
export default function NexusTablesPage() {
  const t = useTranslations('settings.platform.tables');
  const tc = useTranslations('common');
  const format = useFormatter();
  const text = useText();
  const router = useRouter();
  const [summaries, setSummaries] = useState<PlatformTableSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<Text>('');
  const [schemas, setSchemas] = useState<Record<string, SchemaState>>({});
  const [exporting, setExporting] = useState<{ done: number; total: number } | null>(null);
  const [exportError, setExportError] = useState<Text>('');
  const {
    search,
    setSearch,
    columnFilters,
    setColumnFilters,
    sortKey,
    sortDir,
    setSort,
    openTable,
    setOpenTable,
  } = useTablesView();
  const [openFilter, setOpenFilter] = useState<{ id: ColumnId; left: number; top: number } | null>(
    null
  );

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await authFetch('/api/admin/tables');
        if (cancelled) return;
        if (!res.ok) {
          setLoadError(await readApiError(res, msg('settings.platform.tables.loadFailedStatus', { status: res.status })));
          return;
        }
        const tables: PlatformTableSummary[] = await res.json();
        setSummaries(tables);
      } catch {
        if (!cancelled) setLoadError(msg('settings.platform.tables.loadFailed'));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // Registry order (by section) until a column is sorted.
  const dashboardRows: DashboardRow[] = summaries;

  const visibleRows = useMemo(() => {
    const rows = dashboardRows.filter((row) =>
      matchesSearch([row.label, row.name, row.section, row.description], search) &&
        COLUMNS.every((column) =>
        rowMatchesColumnFilter(cellValues(row, column.id), columnFilters[column.id])
      )
    );
    if (sortKey) {
      rows.sort((a, b) => {
        const cmp = compareRows(a, b, sortKey);
        return sortDir === 'asc' ? cmp : -cmp;
      });
    }
    return rows;
  }, [dashboardRows, search, columnFilters, sortKey, sortDir]);

  const loadFacets = useCallback(
    async (columnId: string, search: string): Promise<FacetBucket[]> => {
      const query = search.trim().toLowerCase();
      const values = dashboardRows.map((row) => cellValues(row, columnId as ColumnId)[0]);
      return countFacets(values).filter((bucket) => bucket.value.toLowerCase().includes(query));
    },
    [dashboardRows]
  );

  const toggleSort = (columnId: ColumnId) => {
    if (sortKey === columnId) {
      setSort(columnId, sortDir === 'asc' ? 'desc' : 'asc');
      return;
    }
    setSort(columnId, columnId === 'rows' || columnId === 'columns' ? 'desc' : 'asc');
  };

  const clearFilter = (columnId: ColumnId) =>
    setColumnFilters((current) => {
      const next = { ...current };
      delete next[columnId];
      return next;
    });

  const hasActiveFilters = COLUMNS.some((column) => !isBlank(columnFilters[column.id]));

  const totals = useMemo(
    () => ({
      tables: summaries.length,
      rows: summaries.reduce((sum, summary) => sum + (summary.rows ?? 0), 0),
    }),
    [summaries]
  );

  /** Fetches every table (masked, as the table pages show them) and downloads one file. */
  const exportAllTables = async (format: 'json' | 'xlsx') => {
    if (exporting) return;
    setExportError('');
    // The tables this database has (a table missing here has no counts).
    const names = summaries.filter((summary) => summary.rows !== null).map((summary) => summary.name);
    setExporting({ done: 0, total: names.length });
    try {
      const tables = await mapWithLimit(names, 4, async (name) => {
        const res = await authFetch(`/api/admin/tables/${encodeURIComponent(name)}`);
        if (!res.ok) {
          const reason = await readApiError(res, msg('settings.platform.tables.exportTableFailed', { name, status: res.status }));
          throw typeof reason === 'string' ? new Error(reason) : new UserError(reason);
        }
        const table: ExportedTable = await res.json();
        setExporting((current) => (current ? { ...current, done: current.done + 1 } : current));
        return table;
      });
      const now = new Date();
      const basename = `nexus_tables_${now.toISOString().slice(0, 10)}`;
      if (format === 'json') downloadJsonExport(buildJsonExport(tables, now), basename);
      else downloadWorkbookExport(buildWorkbookSheets(tables), basename);
    } catch (error) {
      setExportError(
        error instanceof UserError
          ? error.text
          : error instanceof Error
            ? error.message
            : msg('settings.platform.tables.exportFailed')
      );
    } finally {
      setExporting(null);
    }
  };

  const loadSchema = useCallback(async (name: string) => {
    setSchemas((current) => ({ ...current, [name]: { status: 'loading' } }));
    const state = await fetchTableSchema(name);
    setSchemas((current) => ({ ...current, [name]: state }));
  }, []);

  const toggleSchema = async (name: string) => {
    if (openTable === name) {
      setOpenTable(null);
      return;
    }
    setOpenTable(name);
    if (schemas[name]?.status === 'ready') return;
    await loadSchema(name);
  };

  // Back from a table with a schema open: show it again.
  useEffect(() => {
    if (openTable) void loadSchema(openTable);
    // Once, for the schema the page was left with.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="org-settings-users-page platform-dashboard-page">
      <div className="org-settings-users-main">
        <OrgSettingsPageHeader
          title={t('title')}
          badge={loading ? undefined : t('badge', { tables: totals.tables, rows: totals.rows })}
          subtitle={t('subtitle')}
          actions={
            <DropdownMenu.Root>
              <DropdownMenu.Trigger asChild>
                <button
                  type="button"
                  className="org-settings-users-secondary-button"
                  disabled={loading || exporting !== null}
                >
                  {exporting ? (
                    <Loader2 size={16} className="animate-spin" />
                  ) : (
                    <Download size={16} />
                  )}
                  {exporting ? t('exporting', { done: exporting.done, total: exporting.total }) : tc('export')}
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
                    onSelect={() => void exportAllTables('json')}
                  >
                    JSON
                  </DropdownMenu.Item>
                  <DropdownMenu.Item
                    className="org-settings-users-export-item"
                    onSelect={() => void exportAllTables('xlsx')}
                  >
                    {t('excelPerTable')}
                  </DropdownMenu.Item>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>
          }
        />

        <SearchBox
          value={search}
          onChange={setSearch}
          placeholder={t('searchPlaceholder')}
          label={t('searchLabel')}
        />

        {(loadError || exportError) && (
          <div className="org-settings-users-alert" role="alert">
            <AlertCircle size={16} />
            <span>{text(loadError || exportError)}</span>
          </div>
        )}

        {(hasActiveFilters || search.trim()) && (
          <p className="org-settings-users-filter-meta">
            {t('filteredCount', { shown: visibleRows.length, total: dashboardRows.length })}
            <button
              type="button"
              className="org-settings-users-filter-clear"
              onClick={() => {
                setSearch('');
                setColumnFilters(() => ({}));
              }}
            >
              {tc('clearSearchAndFilters')}
            </button>
          </p>
        )}

        <div className="org-settings-users-table-wrap">
          {loading ? (
            <div className="org-settings-loading">{t('loading')}</div>
          ) : (
            <table className="org-settings-users-table">
              <thead>
                <tr>
                  {COLUMNS.map((column) => {
                    const sorted = sortKey === column.id;
                    const active = !isBlank(columnFilters[column.id]);
                    return (
                      <th key={column.id}>
                        <div
                          className={`org-settings-users-th${column.numeric ? ' platform-dashboard-th-numeric' : ''}`}
                        >
                          <button
                            type="button"
                            className="org-settings-users-sort"
                            onClick={() => toggleSort(column.id)}
                            title={tc('sort')}
                          >
                            <span>{t(`columns.${column.id}`)}</span>
                            {sorted && sortDir === 'asc' && <ChevronUp size={12} />}
                            {sorted && sortDir === 'desc' && <ChevronDown size={12} />}
                          </button>
                          <button
                            type="button"
                            className={`org-settings-users-filter${active ? ' is-active' : ''}`}
                            data-filter-trigger=""
                            title={tc('filter')}
                            onClick={(event) => {
                              if (openFilter?.id === column.id) {
                                setOpenFilter(null);
                                return;
                              }
                              const rect = event.currentTarget.getBoundingClientRect();
                              setOpenFilter({ id: column.id, left: rect.left, top: rect.bottom + 4 });
                            }}
                          >
                            <Filter size={11} />
                          </button>
                        </div>
                        {openFilter?.id === column.id && (
                          <ColumnFilterPopover
                            columnId={column.id}
                            label={t(`columns.${column.id}`)}
                            datatype="string"
                            facetable
                            anchor={{ left: openFilter.left, top: openFilter.top }}
                            state={columnFilters[column.id]}
                            onChange={(next) =>
                              setColumnFilters((current) => ({ ...current, [column.id]: next }))
                            }
                            onClear={() => clearFilter(column.id)}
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
                    <td colSpan={COLUMNS.length} className="org-settings-users-no-match">
                      {t('noMatch')}
                    </td>
                  </tr>
                )}
                {visibleRows.map((row) => {
                  const isOpen = openTable === row.name;
                  return (
                    <Fragment key={row.name}>
                      <tr
                        className={`platform-dashboard-row${isOpen ? ' is-open' : ''}`}
                        onClick={() => router.push(platformTablePath(row.name))}
                      >
                        <td>
                          <span className="platform-dashboard-name">
                            <button
                              type="button"
                              className="platform-dashboard-schema-toggle"
                              aria-expanded={isOpen}
                              aria-label={isOpen ? t('hideSchemaOf', { name: row.name }) : t('showSchemaOf', { name: row.name })}
                              title={isOpen ? t('hideSchema') : t('showSchema')}
                              onClick={(event) => {
                                event.stopPropagation();
                                void toggleSchema(row.name);
                              }}
                            >
                              {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                            </button>
                            <span>
                              <Link
                                href={platformTablePath(row.name)}
                                className="platform-dashboard-link"
                                onClick={(event) => event.stopPropagation()}
                              >
                                {row.label}
                              </Link>
                              <span className="platform-dashboard-raw">{row.name}</span>
                              {row.derived && (
                                <span
                                  className="platform-users-badge"
                                  data-field="derived"
                                  title={t('derivedTitle')}
                                >
                                  {t('derived')}
                                </span>
                              )}
                            </span>
                          </span>
                        </td>
                        <td className="platform-dashboard-description">{row.section}</td>
                        <td className="platform-dashboard-description">{row.description}</td>
                        <td className="platform-dashboard-number">{formatCount(format, row.rows)}</td>
                        <td className="platform-dashboard-number">{formatCount(format, row.columns)}</td>
                      </tr>
                      {isOpen && (
                        <tr className="platform-dashboard-schema">
                          <td colSpan={COLUMNS.length}>
                            <SchemaTable state={schemas[row.name]} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
}
