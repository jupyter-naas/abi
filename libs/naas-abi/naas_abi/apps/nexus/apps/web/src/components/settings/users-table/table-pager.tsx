'use client';

import { useMemo, useState } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { pageWindow, type PageWindow } from '@/app/settings/lib/pagination';
import './table-pager.css';

/** How many rows a settings table shows at once; the first is the default. */
export const PAGE_SIZES = [20, 50, 100] as const;
export type PageSize = (typeof PAGE_SIZES)[number];

export type PagedRows<T> = {
  /** The rows of the page shown. */
  pageRows: T[];
  window: PageWindow;
  size: PageSize;
  setSize: (size: PageSize) => void;
  setPage: (page: number) => void;
};

/**
 * A page of `rows`, which the caller has already searched, filtered and sorted (all of them,
 * not only a page). `resetKey` names what made them (the search, the filters, the sort): when
 * it changes, the table goes back to its first page. A smaller page size keeps the first row
 * shown in view.
 */
export function usePagedRows<T>(
  rows: readonly T[],
  resetKey: string,
  initialSize: PageSize = PAGE_SIZES[0],
): PagedRows<T> {
  const [state, setState] = useState<{ page: number; key: string }>({ page: 0, key: resetKey });
  const [size, setSizeState] = useState<PageSize>(initialSize);
  // Kept, not only derived: a search typed then cleared finds the first page, not the one
  // shown before it (React re-renders at once with the new state).
  if (state.key !== resetKey) setState({ page: 0, key: resetKey });
  const page = state.key === resetKey ? state.page : 0;
  const window = pageWindow(rows.length, page, size);
  const pageRows = useMemo(() => rows.slice(window.start, window.end), [rows, window.start, window.end]);
  return {
    pageRows,
    window,
    size,
    setSize: (next) => {
      setSizeState(next);
      setState({ page: Math.floor(window.start / next), key: resetKey });
    },
    setPage: (next) => setState({ page: next, key: resetKey }),
  };
}

/** The pager's markup, the same for rows paged here and rows the server pages. */
function PagerNav({
  rowsShown,
  size,
  onSize,
  pageLabel,
  canPrevious,
  canNext,
  onPrevious,
  onNext,
  busy = false,
}: {
  rowsShown: string;
  size: PageSize;
  onSize: (size: PageSize) => void;
  pageLabel: string;
  canPrevious: boolean;
  canNext: boolean;
  onPrevious: () => void;
  onNext: () => void;
  busy?: boolean;
}) {
  const t = useTranslations('access.kit.tablePager');
  const tc = useTranslations('common');
  return (
    <nav className="settings-table-pager" aria-label={t('nav')} aria-busy={busy || undefined} data-pager="">
      <span data-field="rows-shown">{rowsShown}</span>
      <span className="settings-table-pager-controls">
        <label className="settings-table-pager-size">
          {tc('rowsPerPage')}
          <select
            value={size}
            onChange={(event) => onSize(Number(event.target.value) as PageSize)}
            aria-label={tc('rowsPerPage')}
            data-field="page-size"
            disabled={busy}
          >
            {PAGE_SIZES.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="settings-table-pager-button"
          onClick={onPrevious}
          disabled={busy || !canPrevious}
          aria-label={tc('previousPage')}
          data-action="previous-page"
        >
          <ChevronLeft size={14} className="rtl-mirror" />
          {tc('previous')}
        </button>
        <span>{pageLabel}</span>
        <button
          type="button"
          className="settings-table-pager-button"
          onClick={onNext}
          disabled={busy || !canNext}
          aria-label={tc('nextPage')}
          data-action="next-page"
        >
          {tc('next')}
          <ChevronRight size={14} className="rtl-mirror" />
        </button>
      </span>
    </nav>
  );
}

/**
 * Under a settings table: which rows show ("Rows 21–40 of 141"), how many a page holds (20, 50
 * or 100) and Previous / Next. Shown once the rows are more than the smallest page.
 */
export function TablePager<T>({ total, paged }: { total: number; paged: PagedRows<T> }) {
  const t = useTranslations('access.kit.tablePager');
  const format = useFormatter();
  if (total <= PAGE_SIZES[0]) return null;
  const { window, size, setSize, setPage } = paged;
  return (
    <PagerNav
      rowsShown={t('rows', {
        start: format.number(window.start + 1),
        end: format.number(window.end),
        total: format.number(total),
      })}
      size={size}
      onSize={setSize}
      pageLabel={t('page', { page: window.page + 1, count: window.pageCount })}
      canPrevious={window.page > 0}
      canNext={window.page < window.pageCount - 1}
      onPrevious={() => setPage(window.page - 1)}
      onNext={() => setPage(window.page + 1)}
    />
  );
}

/**
 * The same pager over rows the server pages (an offset and a limit, then `has_more`): `page`
 * and `size` are what the server is asked for (offset = page × size), `rows` what that page
 * holds. The total is not known: "Rows 51–100", "Page 2". A new page size keeps the first row
 * shown in view. The table shows the server's page whole: it pages nothing itself.
 */
export function ServerTablePager({
  page,
  size,
  rows,
  hasMore,
  busy = false,
  onChange,
}: {
  page: number;
  size: PageSize;
  rows: number;
  hasMore: boolean;
  /** A page is being read: the controls wait. */
  busy?: boolean;
  onChange: (next: { page: number; size: PageSize }) => void;
}) {
  const t = useTranslations('access.kit.tablePager');
  const format = useFormatter();
  if (page === 0 && !hasMore && rows <= PAGE_SIZES[0]) return null;
  const start = page * size;
  return (
    <PagerNav
      rowsShown={
        busy
          ? t('loading')
          : rows > 0
            ? t('rowsOpen', { start: format.number(start + 1), end: format.number(start + rows) })
            : t('empty')
      }
      size={size}
      onSize={(next) => onChange({ page: Math.floor(start / next), size: next })}
      pageLabel={t('pageOpen', { page: page + 1 })}
      canPrevious={page > 0}
      canNext={hasMore}
      onPrevious={() => onChange({ page: page - 1, size })}
      onNext={() => onChange({ page: page + 1, size })}
      busy={busy}
    />
  );
}
