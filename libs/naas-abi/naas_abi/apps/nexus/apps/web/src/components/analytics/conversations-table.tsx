'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowUp,
  ArrowDown,
  ChevronLeft,
  ChevronRight,
  ListFilter,
  X,
  Search,
} from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { isRtlElement } from '@/i18n/bidi';
import { Ltr } from '@/components/ui/ltr';
import { Avatar } from './avatar';
import type { ChatTopRow } from './types';

type SortKey = keyof ChatTopRow;
type SortDir = 'asc' | 'desc';

const PAGE_SIZES = [20, 50, 100] as const;
type PageSize = typeof PAGE_SIZES[number];

type ColKey =
  | 'title'
  | 'user_email'
  | 'agents'
  | 'tools'
  | 'message_count'
  | 'likes'
  | 'dislikes'
  | 'last_message_at';

/** The columns; their names are `analytics.conversations.columns.<key>` in the catalog. */
const COLUMNS: { key: ColKey; align: 'left' | 'right' }[] = [
  { key: 'title', align: 'left' },
  { key: 'user_email', align: 'left' },
  { key: 'agents', align: 'left' },
  { key: 'tools', align: 'left' },
  { key: 'message_count', align: 'right' },
  { key: 'likes', align: 'right' },
  { key: 'dislikes', align: 'right' },
  { key: 'last_message_at', align: 'right' },
];

/** How a cell reads, in the page's language: its date, numbers, and what an empty cell says. */
interface CellText {
  date: (iso: string) => string;
  number: (n: number) => string;
  noUser: string;
  noAgent: string;
  noTools: string;
  noDate: string;
}

interface Props {
  rows: ChatTopRow[];
  formatDateTime: (s: string) => string;
  /** Opens a conversation's messages; omitted, rows are metadata only (no message view). */
  onRowClick?: (id: string) => void;
  /** Picks a row's user; omitted (or null for that email), the user is plain text. */
  onUserClick?: ((email: string) => void) | null;
  /** Whether a row's user can be picked (an in-scope member). */
  canPickUser?: (email: string) => boolean;
  externalFilter?: { col: ColKey; values: string[] } | null;
  onExternalFilterClear?: () => void;
}

// Human-readable cell value — for scalar columns only (tools handled separately)
function displayValue(r: ChatTopRow, key: ColKey, cells: CellText): string {
  switch (key) {
    case 'title': return r.title || r.conversation_id;
    case 'user_email': return r.user_email ?? cells.noUser;
    case 'agents': return (r.agents ?? []).join(', ') || cells.noAgent;
    case 'tools': return (r.tools ?? []).join(', ') || cells.noTools;
    case 'message_count': return cells.number(r.message_count);
    case 'likes': return cells.number(r.likes);
    case 'dislikes': return cells.number(r.dislikes);
    case 'last_message_at': return r.last_message_at ? cells.date(r.last_message_at as string) : cells.noDate;
  }
}

function sortValue(r: ChatTopRow, key: SortKey): string | number {
  switch (key) {
    case 'title': return r.title ?? r.conversation_id;
    case 'user_email': return r.user_email ?? '';
    case 'agents': return (r.agents ?? []).length;
    case 'tools': return (r.tools ?? []).length;
    case 'message_count': return r.message_count;
    case 'likes': return r.likes;
    case 'dislikes': return r.dislikes;
    case 'last_message_at': return r.last_message_at ?? '';
    default: return '';
  }
}

// For the tools column, filtering is "row uses at least one of the selected tools"
function rowMatchesFilter(r: ChatTopRow, col: ColKey, vals: string[], cells: CellText): boolean {
  if (col === 'agents') return vals.some((v) => (r.agents ?? []).includes(v));
  if (col === 'tools') return vals.some((v) => (r.tools ?? []).includes(v));
  return vals.includes(displayValue(r, col, cells));
}

// Available filter values for a column (tools → individual names, others → unique display values)
function availableValuesForCol(rows: ChatTopRow[], col: ColKey, cells: CellText): string[] {
  if (col === 'agents') {
    const all = rows.flatMap((r) => r.agents ?? []);
    return [...new Set(all)].sort((a, b) => a.localeCompare(b));
  }
  if (col === 'tools') {
    const all = rows.flatMap((r) => r.tools ?? []);
    return [...new Set(all)].sort((a, b) => a.localeCompare(b));
  }
  const all = rows.map((r) => displayValue(r, col, cells));
  return [...new Set(all)].sort((a, b) => a.localeCompare(b));
}

// ─── Excel-style checkbox filter dropdown ───────────────────────────────────

function FilterDropdown({
  availableValues,
  selectedValues,
  onChange,
  onClose,
  anchorRef,
}: {
  availableValues: string[];
  selectedValues: string[] | undefined; // undefined = all selected (no filter)
  onChange: (vals: string[] | undefined) => void;
  onClose: () => void;
  anchorRef: React.MutableRefObject<HTMLButtonElement | null>;
}) {
  const t = useTranslations('analytics.conversations');
  const tc = useTranslations('common');
  const dropRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [search, setSearch] = useState('');
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);

  useEffect(() => {
    if (anchorRef.current) {
      const rect = anchorRef.current.getBoundingClientRect();
      // The dropdown lines up with the anchor's end: its right edge left to right, its left edge right to left.
      const left = isRtlElement(anchorRef.current)
        ? Math.max(4, Math.min(rect.left, window.innerWidth - 212) + window.scrollX)
        : Math.max(4, rect.right + window.scrollX - 208); // 208 = w-52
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
          placeholder={tc('searchValues')}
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
            className="h-3.5 w-3.5 cursor-pointer accent-primary"
          />
          {t('selectAll')}
        </label>
      )}

      {/* Value list */}
      <div className="overflow-y-auto">
        {displayed.length === 0 ? (
          <p className="px-2 py-3 text-center text-xs text-muted-foreground">{tc('noValues')}</p>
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
                className="h-3.5 w-3.5 cursor-pointer accent-primary"
              />
              <span dir="auto" className="truncate">{val}</span>
            </label>
          ))
        )}
      </div>

      {/* Footer */}
      <div className="flex items-center justify-between border-t border-border px-2 py-1 shrink-0">
        <span className="text-[10px] text-muted-foreground">
          {selectedValues === undefined
            ? t('allSelected')
            : t('selectedOf', { selected: selectedValues.length, total: availableValues.length })}
        </span>
        <button
          onClick={onClose}
          className="rounded bg-primary px-2 py-0.5 text-[10px] font-medium text-primary-foreground hover:opacity-80"
        >
          {t('ok')}
        </button>
      </div>
    </div>,
    document.body,
  );
}

// ─── Main table ─────────────────────────────────────────────────────────────

export function ConversationsTable({
  rows,
  formatDateTime,
  onRowClick,
  onUserClick,
  canPickUser,
  externalFilter,
  onExternalFilterClear,
}: Props) {
  const t = useTranslations('analytics.conversations');
  const tCommon = useTranslations('common');
  const format = useFormatter();
  const cells = useMemo<CellText>(
    () => ({
      date: formatDateTime,
      number: (n) => format.number(n),
      noUser: t('noUser'),
      noAgent: t('noAgent'),
      noTools: t('noTools'),
      noDate: t('noDate'),
    }),
    [formatDateTime, format, t]
  );
  const [sortKey, setSortKey] = useState<SortKey>('last_message_at');
  const [sortDir, setSortDir] = useState<SortDir>('desc');
  // filters: key present → active filter; undefined value never stored (key deleted instead)
  const [filters, setFilters] = useState<Partial<Record<ColKey, string[]>>>({});
  const [openFilter, setOpenFilter] = useState<ColKey | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(20);

  // Track which col was last set by an external filter so we can clean it up when cleared
  const lastExternalCol = useRef<ColKey | null>(null);

  useEffect(() => {
    if (externalFilter) {
      lastExternalCol.current = externalFilter.col;
      setFilters((prev) => ({ ...prev, [externalFilter.col]: externalFilter.values }));
      setPage(1);
    } else if (lastExternalCol.current) {
      const col = lastExternalCol.current;
      lastExternalCol.current = null;
      setFilters((prev) => {
        const next = { ...prev };
        delete next[col];
        return next;
      });
      setPage(1);
    }
  }, [externalFilter]);

  const filterBtnRefs = useRef<Partial<Record<ColKey, React.MutableRefObject<HTMLButtonElement | null>>>>({});
  COLUMNS.forEach(({ key }) => {
    if (!filterBtnRefs.current[key])
      filterBtnRefs.current[key] = { current: null } as React.MutableRefObject<HTMLButtonElement | null>;
  });

  function toggleSort(key: SortKey) {
    if (sortKey === key) setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    else { setSortKey(key); setSortDir('asc'); }
    setPage(1);
  }

  function applyFilter(col: ColKey, vals: string[] | undefined) {
    setFilters((prev) => {
      const next = { ...prev };
      if (vals === undefined) delete next[col];
      else next[col] = vals;
      return next;
    });
    // If the user manually clears a filter that was set by the bar, deselect the bar too
    if (vals === undefined && col === lastExternalCol.current) {
      lastExternalCol.current = null;
      onExternalFilterClear?.();
    }
    setPage(1);
  }

  function clearAllFilters() {
    setFilters({});
    if (lastExternalCol.current) {
      lastExternalCol.current = null;
      onExternalFilterClear?.();
    }
    setPage(1);
  }

  // Rows that pass ALL column filters
  const filtered = useMemo(() => {
    const entries = Object.entries(filters) as [ColKey, string[]][];
    if (entries.length === 0) return rows;
    return rows.filter((r) =>
      entries.every(([col, vals]) => rowMatchesFilter(r, col, vals, cells)),
    );
  }, [rows, filters, cells]);

  const sorted = useMemo(() => {
    return [...filtered].sort((a, b) => {
      const av = sortValue(a, sortKey);
      const bv = sortValue(b, sortKey);
      const cmp = typeof av === 'number'
        ? av - (bv as number)
        : (av as string).localeCompare(bv as string);
      return sortDir === 'asc' ? cmp : -cmp;
    });
  }, [filtered, sortKey, sortDir]);

  // For the open dropdown: unique values of that column from rows filtered by ALL OTHER columns
  const dropdownValues = useMemo((): string[] => {
    if (!openFilter) return [];
    const entries = Object.entries(filters) as [ColKey, string[]][];
    const rowsExcept = rows.filter((r) =>
      entries.every(([col, vals]) =>
        col === openFilter || rowMatchesFilter(r, col, vals, cells),
      ),
    );
    return availableValuesForCol(rowsExcept, openFilter, cells);
  }, [openFilter, rows, filters, cells]);

  const totalPages = Math.max(1, Math.ceil(sorted.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pageStart = (safePage - 1) * pageSize;
  const pageRows = sorted.slice(pageStart, pageStart + pageSize);

  const hasFilters = Object.keys(filters).length > 0;

  return (
    <div className="flex flex-col gap-3">
      {/* Active filter banner */}
      {hasFilters && (
        <div className="flex items-center gap-2 rounded border border-primary/30 bg-primary/5 px-3 py-1.5 text-xs text-muted-foreground">
          <ListFilter className="h-3 w-3 shrink-0" />
          <span>{t('rowsShown', { shown: sorted.length, total: rows.length })}</span>
          <button onClick={clearAllFilters} className="ms-auto underline hover:text-foreground">
            {tCommon('clearAllFilters')}
          </button>
        </div>
      )}

      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-xs">
          <thead>
            <tr className="bg-primary/10 text-muted-foreground">
              {COLUMNS.map(({ key, align }) => {
                const isActiveSort = sortKey === key;
                const isActiveFilter = key in filters;
                return (
                  <th
                    key={key}
                    className="border border-border px-0 py-0 text-start"
                  >
                    {/* Always: [sort label flex-1] [filter icon on the right] */}
                    <div className="flex items-stretch">
                      <button
                        onClick={() => toggleSort(key as SortKey)}
                        className={cn(
                          'flex flex-1 items-center gap-1 px-2 py-2 font-semibold uppercase tracking-wide select-none transition-colors hover:bg-primary/10',
                          align === 'right' ? 'justify-end' : 'justify-start',
                          isActiveSort && 'text-foreground',
                        )}
                      >
                        {t(`columns.${key}`)}
                        {isActiveSort && (
                          sortDir === 'asc'
                            ? <ArrowUp className="h-3 w-3 shrink-0" />
                            : <ArrowDown className="h-3 w-3 shrink-0" />
                        )}
                      </button>

                      {/* Filter icon — always pinned to the right */}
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
                          'flex shrink-0 items-center border-s border-border px-1.5 py-2 transition-colors hover:bg-primary/10',
                          isActiveFilter
                            ? 'text-primary bg-primary/5'
                            : 'text-muted-foreground hover:text-foreground',
                        )}
                        title={isActiveFilter
                          ? t('filterActive', { count: (filters[key] ?? []).length })
                          : tCommon('filter')}
                      >
                        <ListFilter className={cn('h-3 w-3', isActiveFilter && 'fill-primary/20')} />
                      </button>

                      {openFilter === key && (
                        <FilterDropdown
                          availableValues={dropdownValues}
                          selectedValues={filters[key]}
                          onChange={(vals) => applyFilter(key, vals)}
                          onClose={() => setOpenFilter(null)}
                          anchorRef={filterBtnRefs.current[key] as React.MutableRefObject<HTMLButtonElement | null>}
                        />
                      )}
                    </div>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {pageRows.map((c) => (
              <tr
                key={c.conversation_id}
                className={cn('bg-card transition-colors hover:bg-muted/40', onRowClick && 'cursor-pointer')}
                onClick={onRowClick ? () => onRowClick(c.conversation_id) : undefined}
              >
                <td className="border border-border px-2 py-1.5">
                  <div className="flex flex-col min-w-0">
                    <span dir="auto" className="font-medium truncate max-w-[220px] text-foreground [text-align:-webkit-match-parent]">
                      {c.title || c.conversation_id}
                    </span>
                    <span dir="ltr" className="font-mono text-[10px] text-muted-foreground truncate max-w-[220px] [text-align:-webkit-match-parent]">
                      {c.conversation_id}
                    </span>
                  </div>
                </td>
                <td className="border border-border px-2 py-1.5">
                  {c.user_email && onUserClick && (canPickUser?.(c.user_email) ?? true) ? (
                    <button
                      onClick={(e) => { e.stopPropagation(); onUserClick(c.user_email as string); }}
                      className="flex items-center gap-1.5 hover:underline"
                    >
                      <Avatar email={c.user_email} size={18} />
                      <span dir="ltr" className="truncate max-w-[160px]">{c.user_email}</span>
                    </button>
                  ) : c.user_email ? (
                    <span className="flex items-center gap-1.5">
                      <Avatar email={c.user_email} size={18} />
                      <span dir="ltr" className="truncate max-w-[160px]">{c.user_email}</span>
                    </span>
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                </td>
                <td className="border border-border px-2 py-1.5">
                  {(c.agents ?? []).length > 0 ? (
                    <div className="flex flex-wrap gap-0.5">
                      {(c.agents ?? []).map((a) => (
                        <span
                          key={a}
                          className="inline-block rounded bg-muted px-1 py-0.5 text-[10px] text-muted-foreground leading-tight"
                        >
                          {a}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                </td>
                <td className="border border-border px-2 py-1.5">
                  {(c.tools ?? []).length > 0 ? (
                    <div className="flex flex-wrap gap-0.5">
                      {(c.tools ?? []).map((t) => (
                        <span
                          key={t}
                          className="inline-block rounded bg-muted px-1 py-0.5 text-[10px] text-muted-foreground leading-tight"
                        >
                          {t}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                </td>
                <td className="border border-border px-2 py-1.5 text-end tabular-nums font-medium">
                  {c.message_count}
                </td>
                <td className="border border-border px-2 py-1.5 text-end tabular-nums">
                  {c.likes > 0 ? c.likes : <span className="text-muted-foreground">—</span>}
                </td>
                <td className="border border-border px-2 py-1.5 text-end tabular-nums text-destructive">
                  {c.dislikes > 0 ? c.dislikes : <span className="text-muted-foreground">—</span>}
                </td>
                <td className="border border-border px-2 py-1.5 text-end text-muted-foreground">
                  {c.last_message_at ? formatDateTime(c.last_message_at) : '—'}
                </td>
              </tr>
            ))}

            {pageRows.length === 0 && (
              <tr>
                <td
                  colSpan={COLUMNS.length}
                  className="border border-border px-5 py-10 text-center text-sm text-muted-foreground"
                >
                  {t('noMatch')}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {/* Pagination footer */}
      <div className="flex items-center justify-between gap-4 pt-1 text-xs text-muted-foreground">
        <span>
          {sorted.length === 0
            ? tCommon('noResults')
            : t('range', {
                from: pageStart + 1,
                to: Math.min(pageStart + pageSize, sorted.length),
                count: sorted.length,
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
                      ? 'bg-primary text-primary-foreground font-semibold'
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
            <Ltr className="tabular-nums">{safePage} / {totalPages}</Ltr>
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
