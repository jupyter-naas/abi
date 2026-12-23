'use client';

import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowDown,
  ArrowUp,
  ChevronLeft,
  ChevronRight,
  Download,
  ListFilter,
  Search,
  X,
} from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { isRtlElement } from '@/i18n/bidi';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Select } from '@/components/ui/input';

// ─── Public types ────────────────────────────────────────────────────────────

export interface ApiNodeInstance {
  uri: string;
  label: string;
  properties: Record<string, string>; // propUri → value
}

export interface ApiRelationTableRow {
  relation_uri: string;
  relation_label: string;
  domain_uri: string;
  domain_label: string;
  domain_properties: Record<string, string>;
  range_uri: string;
  range_label: string;
  range_properties: Record<string, string>;
}

export interface ChainTableRow {
  nodes: Array<{ uri: string; label: string; properties: Record<string, string> }>;
  relations: string[]; // length = nodes.length - 1
}

// ─── Component props ─────────────────────────────────────────────────────────

interface GraphNodeTableProps {
  mode: 'single' | 'dual' | 'chain';
  // Single node mode
  classLabel?: string;
  instances?: ApiNodeInstance[];
  // Dual node mode (2 nodes selected with a relation)
  domainClassLabel?: string;
  rangeClassLabel?: string;
  relationRows?: ApiRelationTableRow[];
  // Extra selected property URIs (beyond uri/label) per class
  domainSelectedPropUris?: string[];
  rangeSelectedPropUris?: string[];
  // Chain mode (2+ nodes in a connected path)
  chainClassLabels?: string[];
  chainPairs?: Array<{ parentIdx: number; childIdx: number }>; // actual connected pairs (parent → child)
  chainRows?: ChainTableRow[];
  chainSelectedPropUrisPerClass?: string[][]; // extra prop URIs per class (RDFS_LABEL already shown)
  statsSlot?: ReactNode;
}

// ─── Internal types ───────────────────────────────────────────────────────────

interface ColDef {
  key: string;
  label: string;
  align: 'left' | 'right';
}

interface RowData {
  id: string;
  cells: Record<string, string>;
}

// ─── Helpers ─────────────────────────────────────────────────────────────────

function uriFragment(uri: string): string {
  if (!uri) return '';
  for (const sep of ['#', '/']) {
    if (uri.includes(sep)) {
      const tail = uri.split(sep).pop();
      if (tail) return tail;
    }
  }
  return uri;
}

const PAGE_SIZES = [20, 50, 100] as const;
type PageSize = (typeof PAGE_SIZES)[number];
type SortDir = 'asc' | 'desc';

// ─── CSV export helpers ───────────────────────────────────────────────────────

export type CsvEncoding = 'utf-8' | 'utf-8-bom' | 'latin-1' | 'windows-1252' | 'iso-8859-15';
export type CsvOptions = { encoding: CsvEncoding; separator: string; decimal: string };

/** The encodings offered, in this order; their names are the catalog's (`graph.nodeTable.csv.encodings`). */
const CSV_ENCODINGS: CsvEncoding[] = ['utf-8', 'utf-8-bom', 'windows-1252', 'latin-1', 'iso-8859-15'];

/** Export CSV options: encoding (among `encodings`), column and decimal separators, then Export. */
export function CsvExportDialog({
  open,
  encodings = CSV_ENCODINGS,
  onClose,
  onExport,
}: {
  open: boolean;
  encodings?: CsvEncoding[];
  onClose: () => void;
  onExport: (options: CsvOptions) => void;
}) {
  const t = useTranslations('graph.nodeTable.csv');
  const tc = useTranslations('common');
  const [options, setOptions] = useState<CsvOptions>({ encoding: 'utf-8', separator: ';', decimal: ',' });
  const set = (patch: Partial<CsvOptions>) => setOptions((o) => ({ ...o, ...patch }));
  return (
    <Dialog
      open={open}
      size="sm"
      title={t('title')}
      onClose={onClose}
      onSubmit={() => onExport(options)}
      footer={
        <>
          <Button variant="secondary" size="sm" onClick={onClose}>
            {tc('cancel')}
          </Button>
          <Button size="sm" onClick={() => onExport(options)}>
            {tc('export')}
          </Button>
        </>
      }
    >
      <Field label={t('encoding')} htmlFor="csv-export-encoding">
        <Select id="csv-export-encoding" value={options.encoding} onChange={(e) => set({ encoding: e.target.value as CsvEncoding })}>
          {CSV_ENCODINGS.filter((e) => encodings.includes(e)).map((e) => (
            <option key={e} value={e}>
              {t(`encodings.${e}`)}
            </option>
          ))}
        </Select>
      </Field>
      <Field label={t('columnSeparator')} htmlFor="csv-export-separator">
        <Select id="csv-export-separator" value={options.separator} onChange={(e) => set({ separator: e.target.value })}>
          <option value=";">{t('semicolon')}</option>
          <option value=",">{t('comma')}</option>
          <option value={'\t'}>{t('tab')}</option>
          <option value="|">{t('pipe')}</option>
        </Select>
      </Field>
      <Field label={t('decimalSeparator')} htmlFor="csv-export-decimal">
        <Select id="csv-export-decimal" value={options.decimal} onChange={(e) => set({ decimal: e.target.value })}>
          <option value=",">{t('comma')}</option>
          <option value=".">{t('period')}</option>
        </Select>
      </Field>
    </Dialog>
  );
}

// Windows-1252 extra mappings for the 0x80–0x9F control block
const CP1252: Record<number, number> = {
  0x20AC: 0x80, 0x201A: 0x82, 0x0192: 0x83, 0x201E: 0x84, 0x2026: 0x85,
  0x2020: 0x86, 0x2021: 0x87, 0x02C6: 0x88, 0x2030: 0x89, 0x0160: 0x8A,
  0x2039: 0x8B, 0x0152: 0x8C, 0x017D: 0x8E, 0x2018: 0x91, 0x2019: 0x92,
  0x201C: 0x93, 0x201D: 0x94, 0x2022: 0x95, 0x2013: 0x96, 0x2014: 0x97,
  0x02DC: 0x98, 0x2122: 0x99, 0x0161: 0x9A, 0x203A: 0x9B, 0x0153: 0x9C,
  0x017E: 0x9E, 0x0178: 0x9F,
};

// ISO-8859-15 differs from Latin-1 in 8 code points in the 0xA0–0xFF range
const ISO8859_15: Record<number, number> = {
  0x20AC: 0xA4, 0x0160: 0xA6, 0x0161: 0xA8, 0x017D: 0xB4,
  0x017E: 0xB8, 0x0152: 0xBC, 0x0153: 0xBD, 0x0178: 0xBE,
};

function toSingleByteArray(str: string, table?: Record<number, number>): Uint8Array {
  const bytes = new Uint8Array(str.length);
  for (let i = 0; i < str.length; i++) {
    const cp = str.charCodeAt(i);
    if (table && cp in table) {
      bytes[i] = table[cp];
    } else {
      bytes[i] = cp <= 0xFF ? cp : 0x3F; // '?' for unmappable chars
    }
  }
  return bytes;
}

function downloadBlob(data: string | Uint8Array<ArrayBufferLike>, filename: string, mime: string) {
  const blob = new Blob([data as BlobPart], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

function exportTableToCsv(
  rows: RowData[],
  columns: ColDef[],
  filename: string,
  options: CsvOptions,
) {
  const { encoding, separator, decimal } = options;
  const applyDecimal = (v: string) =>
    decimal === '.' ? v : v.replace(/(?<=\d)\.(?=\d)/g, decimal);
  const escape = (v: string) => {
    const val = applyDecimal((v ?? '').replace(/"/g, '""'));
    return `"${val}"`;
  };
  const header = columns.map((c) => escape(c.label)).join(separator);
  const lines  = rows.map((row) => columns.map((c) => escape(row.cells[c.key] ?? '')).join(separator));
  const content = [header, ...lines].join('\n');

  if (encoding === 'utf-8') {
    downloadBlob(content, filename, 'text/csv;charset=utf-8;');
  } else if (encoding === 'utf-8-bom') {
    downloadBlob('﻿' + content, filename, 'text/csv;charset=utf-8;');
  } else if (encoding === 'latin-1') {
    downloadBlob(toSingleByteArray(content), filename, 'text/csv;charset=iso-8859-1;');
  } else if (encoding === 'windows-1252') {
    downloadBlob(toSingleByteArray(content, CP1252), filename, 'text/csv;charset=windows-1252;');
  } else if (encoding === 'iso-8859-15') {
    downloadBlob(toSingleByteArray(content, ISO8859_15), filename, 'text/csv;charset=iso-8859-15;');
  }
}

// ─── FilterDropdown ───────────────────────────────────────────────────────────

function FilterDropdown({
  availableValues,
  selectedValues,
  onChange,
  onClose,
  anchorRef,
}: {
  availableValues: string[];
  selectedValues: string[] | undefined;
  onChange: (vals: string[] | undefined) => void;
  onClose: () => void;
  anchorRef: React.MutableRefObject<HTMLButtonElement | null>;
}) {
  const t = useTranslations('graph.nodeTable');
  const tCommon = useTranslations('common');
  const dropRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [search, setSearch] = useState('');
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);

  useEffect(() => {
    if (anchorRef.current) {
      const rect = anchorRef.current.getBoundingClientRect();
      // Lined up with the anchor's end: its right edge left to right, its left edge right to left.
      const left = isRtlElement(anchorRef.current)
        ? Math.min(rect.left, document.documentElement.clientWidth - 212) + window.scrollX
        : Math.max(4, rect.right + window.scrollX - 208);
      setPos({ top: rect.bottom + window.scrollY + 2, left });
    }
    inputRef.current?.focus();
  }, [anchorRef]);

  useEffect(() => {
    function handle(e: MouseEvent) {
      if (
        dropRef.current && !dropRef.current.contains(e.target as Node) &&
        anchorRef.current && !anchorRef.current.contains(e.target as Node)
      ) onClose();
    }
    document.addEventListener('mousedown', handle);
    return () => document.removeEventListener('mousedown', handle);
  }, [onClose, anchorRef]);

  const displayed = search
    ? availableValues.filter((v) => v.toLowerCase().includes(search.toLowerCase()))
    : availableValues;

  const isChecked = (val: string) =>
    selectedValues === undefined || selectedValues.includes(val);

  const allChecked =
    selectedValues === undefined ||
    availableValues.every((v) => selectedValues.includes(v));
  const someChecked =
    !allChecked && availableValues.some((v) => isChecked(v));

  function toggleValue(val: string) {
    let next: string[];
    if (selectedValues === undefined) {
      next = availableValues.filter((v) => v !== val);
    } else {
      next = isChecked(val)
        ? selectedValues.filter((v) => v !== val)
        : [...selectedValues, val];
    }
    onChange(next.length === availableValues.length ? undefined : next);
  }

  function toggleAll() {
    onChange(allChecked ? [] : undefined);
  }

  if (!pos) return null;

  return createPortal(
    <div
      ref={dropRef}
      style={{ position: 'absolute', top: pos.top, left: pos.left, zIndex: 9999 }}
      className="w-52 rounded border border-border bg-popover shadow-xl flex flex-col max-h-72"
    >
      {/* Search */}
      <div className="flex items-center gap-1.5 border-b border-border px-2 py-1.5 shrink-0">
        <Search className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        <input
          ref={inputRef}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder={tCommon('searchValues')}
          className="flex-1 bg-transparent text-xs text-foreground placeholder:text-muted-foreground focus:outline-none"
          onKeyDown={(e) => e.key === 'Escape' && onClose()}
        />
        {search && (
          <button onClick={() => setSearch('')} className="text-muted-foreground hover:text-foreground">
            <X className="h-3 w-3" />
          </button>
        )}
      </div>

      {/* Select All */}
      {!search && (
        <label className="flex cursor-pointer items-center gap-2 border-b border-border px-2 py-1.5 text-xs font-medium hover:bg-muted/40 shrink-0">
          <input
            type="checkbox"
            checked={allChecked}
            ref={(el) => { if (el) el.indeterminate = someChecked; }}
            onChange={toggleAll}
            className="h-3.5 w-3.5 cursor-pointer accent-workspace-accent"
          />
          {t('selectAll')}
        </label>
      )}

      {/* Value list */}
      <div className="overflow-y-auto">
        {displayed.length === 0 ? (
          <p className="px-2 py-3 text-center text-xs text-muted-foreground">{tCommon('noValues')}</p>
        ) : (
          displayed.map((val) => (
            <label
              key={val}
              className="flex cursor-pointer items-center gap-2 px-2 py-1 text-xs hover:bg-muted/40"
            >
              <input
                type="checkbox"
                checked={isChecked(val)}
                onChange={() => toggleValue(val)}
                className="h-3.5 w-3.5 cursor-pointer accent-workspace-accent"
              />
              <span className="truncate">{val}</span>
            </label>
          ))
        )}
      </div>

      {/* Footer */}
      <div className="flex items-center justify-between border-t border-border px-2 py-1 shrink-0">
        <span className="text-[10px] text-muted-foreground">
          {selectedValues === undefined
            ? t('allSelected')
            : t('selectedCount', { selected: selectedValues.length, total: availableValues.length })}
        </span>
        <button
          onClick={onClose}
          className="rounded bg-workspace-accent px-2 py-0.5 text-[10px] font-medium text-white hover:opacity-80"
        >
          OK
        </button>
      </div>
    </div>,
    document.body,
  );
}

// ─── Inner table renderer ─────────────────────────────────────────────────────

function DataTable({ columns, rows, exportFilename, statsSlot }: { columns: ColDef[]; rows: RowData[]; exportFilename?: string; statsSlot?: ReactNode }) {
  const t = useTranslations('graph.nodeTable');
  const tc = useTranslations('common');
  const format = useFormatter();
  const [sortKey, setSortKey] = useState<string>(columns[0]?.key ?? '');
  const [sortDir, setSortDir] = useState<SortDir>('asc');
  const [filters, setFilters] = useState<Record<string, string[]>>({});
  const [openFilter, setOpenFilter] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(20);
  const [csvExportOpen, setCsvExportOpen] = useState(false);

  // Column reorder state
  const [colOrder, setColOrder] = useState<string[]>(() => columns.map((c) => c.key));
  const [dragCol, setDragCol] = useState<string | null>(null);
  const [dragOverCol, setDragOverCol] = useState<string | null>(null);
  const [dragInsertAfter, setDragInsertAfter] = useState(false);

  useEffect(() => {
    setColOrder(columns.map((c) => c.key));
  }, [columns]);

  const displayColumns = useMemo(() => {
    const map = new Map(columns.map((c) => [c.key, c]));
    return colOrder.map((k) => map.get(k)).filter((c): c is ColDef => c !== undefined);
  }, [colOrder, columns]);

  const filterBtnRefs = useRef<Record<string, React.MutableRefObject<HTMLButtonElement | null>>>({});
  for (const col of columns) {
    if (!filterBtnRefs.current[col.key]) {
      filterBtnRefs.current[col.key] = { current: null };
    }
  }

  function toggleSort(key: string) {
    if (sortKey === key) setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    else { setSortKey(key); setSortDir('asc'); }
    setPage(1);
  }

  function applyFilter(col: string, vals: string[] | undefined) {
    setFilters((prev) => {
      const next = { ...prev };
      if (vals === undefined) delete next[col];
      else next[col] = vals;
      return next;
    });
    setPage(1);
  }

  function clearAllFilters() {
    setFilters({});
    setPage(1);
  }

  // Filter rows
  const filtered = useMemo(() => {
    const entries = Object.entries(filters);
    if (entries.length === 0) return rows;
    return rows.filter((r) =>
      entries.every(([col, vals]) => vals.includes(r.cells[col] ?? ''))
    );
  }, [rows, filters]);

  // Sort rows
  const sorted = useMemo(() => {
    return [...filtered].sort((a, b) => {
      const av = a.cells[sortKey] ?? '';
      const bv = b.cells[sortKey] ?? '';
      const cmp = av.localeCompare(bv);
      return sortDir === 'asc' ? cmp : -cmp;
    });
  }, [filtered, sortKey, sortDir]);

  // Dropdown values for the open filter column (excluding its own filter)
  const dropdownValues = useMemo((): string[] => {
    if (!openFilter) return [];
    const entries = Object.entries(filters);
    const rowsExcept = rows.filter((r) =>
      entries.every(([col, vals]) => col === openFilter || vals.includes(r.cells[col] ?? ''))
    );
    const vals = rowsExcept.map((r) => r.cells[openFilter] ?? '');
    return [...new Set(vals)].sort((a, b) => a.localeCompare(b));
  }, [openFilter, rows, filters]);

  const totalPages = Math.max(1, Math.ceil(sorted.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pageStart = (safePage - 1) * pageSize;
  const pageRows = sorted.slice(pageStart, pageStart + pageSize);

  const hasFilters = Object.keys(filters).length > 0;

  return (
    <div className="flex flex-col gap-2 h-full">
      {/* Toolbar: stats + filter banner + export button */}
      <div className="flex items-center gap-2 shrink-0">
        {statsSlot}
        {hasFilters && (
          <div className="flex flex-1 items-center gap-2 rounded border border-amber-200 bg-amber-50/70 dark:border-amber-800 dark:bg-amber-950/20 px-3 py-1.5 text-xs text-muted-foreground">
            <ListFilter className="h-3 w-3 shrink-0" />
            <span>{t('rowsShown', { shown: sorted.length, total: rows.length })}</span>
            <button onClick={clearAllFilters} className="ms-auto underline hover:text-foreground">
              {tc('clearAllFilters')}
            </button>
          </div>
        )}
        <button
          onClick={() => setCsvExportOpen(true)}
          disabled={sorted.length === 0}
          className="ms-auto flex items-center gap-1.5 rounded border border-border px-2.5 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
          title={t('exportTitle')}
        >
          <Download className="h-3 w-3" />
          {t('exportCsv')}
        </button>
      </div>

      <div className="flex-1 overflow-auto min-h-0">
        <table className="w-full border-collapse text-xs">
          <thead className="sticky top-0 z-20 bg-card">
            <tr className="bg-workspace-accent-10 text-muted-foreground">
              {displayColumns.map(({ key, label, align }) => {
                const isActiveSort = sortKey === key;
                const isActiveFilter = key in filters;
                const isDragging = dragCol === key;
                const isDropTarget = dragOverCol === key && dragCol !== key;
                return (
                  <th
                    key={key}
                    draggable
                    onDragStart={(e) => {
                      setDragCol(key);
                      e.dataTransfer.effectAllowed = 'move';
                    }}
                    onDragOver={(e) => {
                      e.preventDefault();
                      e.dataTransfer.dropEffect = 'move';
                      if (key === dragCol) return;
                      const rect = e.currentTarget.getBoundingClientRect();
                      setDragOverCol(key);
                      // After: past the middle toward the end of the line (the left half right to left).
                      setDragInsertAfter(e.clientX > rect.left + rect.width / 2 !== isRtlElement(e.currentTarget));
                    }}
                    onDragLeave={(e) => {
                      if (!e.currentTarget.contains(e.relatedTarget as Node)) {
                        setDragOverCol(null);
                      }
                    }}
                    onDrop={(e) => {
                      e.preventDefault();
                      if (!dragCol || dragCol === key) { setDragCol(null); setDragOverCol(null); return; }
                      const rect = e.currentTarget.getBoundingClientRect();
                      const insertAfter = e.clientX > rect.left + rect.width / 2 !== isRtlElement(e.currentTarget);
                      setColOrder((prev) => {
                        const next = [...prev];
                        let from = next.indexOf(dragCol);
                        let to = next.indexOf(key);
                        next.splice(from, 1);
                        if (from < to) to--;
                        next.splice(insertAfter ? to + 1 : to, 0, dragCol);
                        return next;
                      });
                      setDragCol(null);
                      setDragOverCol(null);
                    }}
                    onDragEnd={() => { setDragCol(null); setDragOverCol(null); }}
                    className={cn(
                      'border border-border px-0 py-0 text-start cursor-grab select-none',
                      isDragging && 'opacity-40',
                      isDropTarget && !dragInsertAfter && 'border-s-[3px] border-s-blue-500',
                      isDropTarget && dragInsertAfter && 'border-e-[3px] border-e-blue-500',
                    )}
                  >
                    <div className="flex items-stretch">
                      <button
                        onClick={() => toggleSort(key)}
                        className={cn(
                          'flex flex-1 items-center gap-1 px-2 py-2 font-semibold uppercase tracking-wide select-none transition-colors hover:bg-workspace-accent-10',
                          align === 'right' ? 'justify-end' : 'justify-start',
                          isActiveSort && 'text-foreground',
                        )}
                      >
                        {label}
                        {isActiveSort && (
                          sortDir === 'asc'
                            ? <ArrowUp className="h-3 w-3 shrink-0" />
                            : <ArrowDown className="h-3 w-3 shrink-0" />
                        )}
                      </button>
                      <button
                        ref={(el) => {
                          const ref = filterBtnRefs.current[key];
                          if (ref) ref.current = el;
                        }}
                        onClick={(e) => {
                          e.stopPropagation();
                          setOpenFilter((prev) => (prev === key ? null : key));
                        }}
                        className={cn(
                          'flex shrink-0 items-center border-s border-border px-1.5 py-2 transition-colors hover:bg-workspace-accent-10',
                          isActiveFilter
                            ? 'text-workspace-accent bg-workspace-accent/5'
                            : 'text-muted-foreground hover:text-foreground',
                        )}
                        title={isActiveFilter ? t('filterActive', { count: (filters[key] ?? []).length }) : tc('filter')}
                      >
                        <ListFilter className={cn('h-3 w-3', isActiveFilter && 'fill-workspace-accent/20')} />
                      </button>
                      {openFilter === key && (
                        <FilterDropdown
                          availableValues={dropdownValues}
                          selectedValues={filters[key]}
                          onChange={(vals) => applyFilter(key, vals)}
                          onClose={() => setOpenFilter(null)}
                          anchorRef={filterBtnRefs.current[key]}
                        />
                      )}
                    </div>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {pageRows.map((row) => (
              <tr
                key={row.id}
                className="bg-white hover:bg-muted/20 dark:bg-background dark:hover:bg-muted/20 transition-colors"
              >
                {displayColumns.map(({ key, align }) => (
                  <td
                    key={key}
                    className={cn(
                      'border border-border px-2 py-1.5 max-w-[240px] truncate',
                      align === 'right' && 'text-end tabular-nums',
                    )}
                    title={row.cells[key] ?? ''}
                  >
                    {row.cells[key] || <span className="text-muted-foreground">—</span>}
                  </td>
                ))}
              </tr>
            ))}

            {pageRows.length === 0 && (
              <tr>
                <td
                  colSpan={displayColumns.length}
                  className="border border-border px-5 py-10 text-center text-sm text-muted-foreground"
                >
                  {t('noRows')}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <CsvExportDialog
        open={csvExportOpen}
        onClose={() => setCsvExportOpen(false)}
        onExport={(options) => {
          exportTableToCsv(sorted, displayColumns, exportFilename ?? 'graph-table.csv', options);
          setCsvExportOpen(false);
        }}
      />

      {/* Pagination footer */}
      <div className="flex items-center justify-between gap-4 pt-1 text-xs text-muted-foreground shrink-0">
        <span>
          {sorted.length === 0
            ? tc('noResults')
            : t('range', {
                from: format.number(pageStart + 1),
                to: format.number(Math.min(pageStart + pageSize, sorted.length)),
                total: sorted.length,
              })}
        </span>
        <div className="flex items-center gap-4">
          <div className="flex items-center gap-1.5">
            <span>{t('rows')}</span>
            <div className="flex items-center gap-0.5">
              {PAGE_SIZES.map((size) => (
                <button
                  key={size}
                  onClick={() => { setPageSize(size); setPage(1); }}
                  className={cn(
                    'rounded px-2 py-0.5 text-xs transition-colors',
                    pageSize === size
                      ? 'bg-workspace-accent text-white font-semibold'
                      : 'hover:bg-muted',
                  )}
                >
                  {size}
                </button>
              ))}
            </div>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={safePage === 1}
              className="rounded p-0.5 hover:bg-muted disabled:opacity-30 disabled:cursor-not-allowed"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
            <span className="tabular-nums">{safePage} / {totalPages}</span>
            <button
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={safePage === totalPages}
              className="rounded p-0.5 hover:bg-muted disabled:opacity-30 disabled:cursor-not-allowed"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

// ─── Main export ─────────────────────────────────────────────────────────────

export function GraphNodeTable({
  mode,
  classLabel,
  instances,
  domainClassLabel,
  rangeClassLabel,
  relationRows,
  domainSelectedPropUris,
  rangeSelectedPropUris,
  chainClassLabels,
  chainPairs,
  chainRows,
  chainSelectedPropUrisPerClass,
  statsSlot,
}: GraphNodeTableProps) {
  const relationColumn = useTranslations('graph.nodeTable')('relationColumn');
  const { columns, rows } = useMemo<{ columns: ColDef[]; rows: RowData[] }>(() => {
    if (mode === 'single') {
      const cls = classLabel ?? 'Node';
      const extraPropUris = domainSelectedPropUris ?? [];

      const cols: ColDef[] = [
        { key: `${cls}.uri`, label: `${cls}.uri`, align: 'left' },
        { key: `${cls}.label`, label: `${cls}.label`, align: 'left' },
        ...extraPropUris.map((propUri) => {
          const colKey = `${cls}.${uriFragment(propUri)}`;
          return { key: colKey, label: colKey, align: 'left' as const };
        }),
      ];

      const tableRows: RowData[] = (instances ?? []).map((inst) => {
        const cells: Record<string, string> = {
          [`${cls}.uri`]: inst.uri,
          [`${cls}.label`]: inst.label,
        };
        for (const propUri of extraPropUris) {
          const colKey = `${cls}.${uriFragment(propUri)}`;
          cells[colKey] = inst.properties[propUri] ?? '';
        }
        return { id: inst.uri, cells };
      });

      return { columns: cols, rows: tableRows };
    }

    // Chain mode (2+ nodes)
    if (mode === 'chain') {
      const labels = chainClassLabels ?? [];
      const chainRowData = chainRows ?? [];
      const propUrisPerClass = chainSelectedPropUrisPerClass ?? [];
      // Fall back to sequential pairs if not provided (e.g., only 2 nodes selected).
      const pairs = chainPairs ?? labels.slice(0, -1).map((_, i) => ({ parentIdx: i, childIdx: i + 1 }));

      // Pre-compute unique relation labels per pair index from actual row data.
      const uniqueRelsByPairIdx: string[][] = pairs.map((_, pairIdx) =>
        [...new Set(chainRowData.map((r) => r.relations[pairIdx]).filter(Boolean))]
      );

      function sanitize(s: string) { return s.replace(/[^a-zA-Z0-9]/g, '_'); }

      // Map pair index → column key(s) for that pair's relation(s)
      const relColKeysByPairIdx: string[][] = pairs.map((_, pairIdx) => {
        const rels = uniqueRelsByPairIdx[pairIdx];
        if (rels.length === 0) return [`rel_p${pairIdx}`]; // placeholder while loading
        return rels.map((rel) => `rel_p${pairIdx}_${sanitize(rel)}`);
      });

      // Lookup: childIdx → pairIdx (for column placement)
      const childIdxToPairIdx = new Map(pairs.map((pair, pairIdx) => [pair.childIdx, pairIdx]));

      // Build columns: for each class, place the incoming relation column first, then class data.
      const cols: ColDef[] = [];
      for (let classIdx = 0; classIdx < labels.length; classIdx++) {
        const lbl = labels[classIdx];
        const extraUris = propUrisPerClass[classIdx] ?? [];
        // Incoming relation column (if this class is a child in some pair)
        const pairIdx = childIdxToPairIdx.get(classIdx);
        if (pairIdx !== undefined) {
          const pair = pairs[pairIdx];
          const left = labels[pair.parentIdx];
          const right = labels[classIdx];
          const rels = uniqueRelsByPairIdx[pairIdx];
          const keys = relColKeysByPairIdx[pairIdx];
          if (rels.length === 0) {
            cols.push({ key: keys[0], label: `${left}_relation_${right}`, align: 'left' });
          } else {
            rels.forEach((rel, ri) => {
              cols.push({ key: keys[ri], label: `${left}_${rel}_${right}`, align: 'left' });
            });
          }
        }
        // Class data columns
        cols.push({ key: `cls_${classIdx}_uri`, label: `${lbl}.uri`, align: 'left' });
        cols.push({ key: `cls_${classIdx}_label`, label: `${lbl}.label`, align: 'left' });
        for (const propUri of extraUris) {
          cols.push({ key: `cls_${classIdx}_${uriFragment(propUri)}`, label: `${lbl}.${uriFragment(propUri)}`, align: 'left' });
        }
      }

      const tableRows: RowData[] = chainRowData.map((row, rowIdx) => {
        const cells: Record<string, string> = {};
        // Class data
        for (let classIdx = 0; classIdx < row.nodes.length; classIdx++) {
          const nodeData = row.nodes[classIdx];
          const extraUris = propUrisPerClass[classIdx] ?? [];
          cells[`cls_${classIdx}_uri`] = nodeData.uri;
          cells[`cls_${classIdx}_label`] = nodeData.label;
          for (const propUri of extraUris) {
            cells[`cls_${classIdx}_${uriFragment(propUri)}`] = nodeData.properties[propUri] ?? '';
          }
        }
        // Relation values — row.relations[pairIdx] is the relation for pairs[pairIdx]
        for (let pairIdx = 0; pairIdx < pairs.length; pairIdx++) {
          if (pairIdx >= row.relations.length) continue;
          const relLabel = row.relations[pairIdx];
          const rels = uniqueRelsByPairIdx[pairIdx] ?? [];
          const keys = relColKeysByPairIdx[pairIdx];
          if (rels.length <= 1) {
            cells[keys[0]] = relLabel;
          } else if (relLabel) {
            cells[`rel_p${pairIdx}_${sanitize(relLabel)}`] = relLabel;
          }
        }
        return { id: `chain_${rowIdx}`, cells };
      });

      return { columns: cols, rows: tableRows };
    }

    // Dual mode
    const domCls = domainClassLabel ?? 'Domain';
    const rngCls = rangeClassLabel ?? 'Range';
    const domExtraUris = domainSelectedPropUris ?? [];
    const rngExtraUris = rangeSelectedPropUris ?? [];

    const cols: ColDef[] = [
      { key: `${domCls}.uri`, label: `${domCls}.uri`, align: 'left' },
      { key: `${domCls}.label`, label: `${domCls}.label`, align: 'left' },
      ...domExtraUris.map((propUri) => {
        const colKey = `${domCls}.${uriFragment(propUri)}`;
        return { key: colKey, label: colKey, align: 'left' as const };
      }),
      { key: 'Relation', label: relationColumn, align: 'left' },
      { key: `${rngCls}.uri`, label: `${rngCls}.uri`, align: 'left' },
      { key: `${rngCls}.label`, label: `${rngCls}.label`, align: 'left' },
      ...rngExtraUris.map((propUri) => {
        const colKey = `${rngCls}.${uriFragment(propUri)}`;
        return { key: colKey, label: colKey, align: 'left' as const };
      }),
    ];

    const tableRows: RowData[] = (relationRows ?? []).map((rel, idx) => {
      const cells: Record<string, string> = {
        [`${domCls}.uri`]: rel.domain_uri,
        [`${domCls}.label`]: rel.domain_label,
        Relation: rel.relation_label,
        [`${rngCls}.uri`]: rel.range_uri,
        [`${rngCls}.label`]: rel.range_label,
      };
      for (const propUri of domExtraUris) {
        const colKey = `${domCls}.${uriFragment(propUri)}`;
        cells[colKey] = rel.domain_properties[propUri] ?? '';
      }
      for (const propUri of rngExtraUris) {
        const colKey = `${rngCls}.${uriFragment(propUri)}`;
        cells[colKey] = rel.range_properties[propUri] ?? '';
      }
      return {
        id: `${rel.domain_uri}|${rel.relation_label}|${rel.range_uri}|${idx}`,
        cells,
      };
    });

    return { columns: cols, rows: tableRows };
  }, [
    mode,
    classLabel,
    instances,
    domainClassLabel,
    rangeClassLabel,
    relationRows,
    domainSelectedPropUris,
    rangeSelectedPropUris,
    chainClassLabels,
    chainPairs,
    chainRows,
    chainSelectedPropUrisPerClass,
    relationColumn,
  ]);

  const filename = mode === 'single'
    ? `${(classLabel ?? 'node').toLowerCase().replace(/\s+/g, '-')}-instances.csv`
    : mode === 'chain'
      ? `${(chainClassLabels ?? []).join('-x-').toLowerCase().replace(/\s+/g, '-') || 'chain'}.csv`
      : `${(domainClassLabel ?? 'domain').toLowerCase().replace(/\s+/g, '-')}-x-${(rangeClassLabel ?? 'range').toLowerCase().replace(/\s+/g, '-')}.csv`;

  return <DataTable columns={columns} rows={rows} exportFilename={filename} statsSlot={statsSlot} />;
}
