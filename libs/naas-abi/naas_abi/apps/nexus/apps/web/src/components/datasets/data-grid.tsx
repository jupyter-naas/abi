'use client';

/** Rows and typed columns: a table's data, a query's results, any tabular view of the data browser. */
import { useCallback } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import './data-grid.css';

/** A cell as the grids show it: null, numbers, booleans, text (long text in its tooltip). */
export function DataGridCell({ value }: { value: unknown }) {
  // Cell values may be negative or fractional (not a count): as the data browser shows them.
  const format = useFormatter();
  if (value === null || value === undefined || value === '') {
    return <span className="data-grid-null">null</span>;
  }
  if (typeof value === 'number') return <span dir="ltr" className="data-grid-number">{format.number(value)}</span>;
  if (typeof value === 'boolean') return <span className="data-grid-boolean">{String(value)}</span>;
  const text = typeof value === 'string' ? value : JSON.stringify(value);
  return (
    <span dir="auto" className="data-grid-text own-direction" title={text.length > 60 ? text : undefined}>
      {text}
    </span>
  );
}

export type GridT = ReturnType<typeof useTranslations<'datasets.grid'>>;

/** "100 of 320,000 rows" when the table holds more than shown, else "12 rows". */
export function gridFooter(t: GridT, shown: number, total?: number | null): string {
  return total !== null && total !== undefined && total > shown ? t('someRows', { shown, total }) : t('rows', { count: shown });
}

/** `gridFooter` in the page's language. */
export function useGridFooter(): (shown: number, total?: number | null) => string {
  const t = useTranslations('datasets.grid');
  return useCallback((shown: number, total?: number | null) => gridFooter(t, shown, total), [t]);
}

export function DataGrid({
  columns,
  rows,
  total,
}: {
  columns: { name: string; type?: string }[];
  rows: unknown[][];
  /** Rows in the whole table, when known: the footer says "100 of N rows". */
  total?: number | null;
}) {
  const t = useTranslations('datasets.grid');
  const gridFooter = useGridFooter();
  return (
    <div className="data-grid">
      <div className="data-grid-scroll">
        <table className="data-grid-table">
          <thead>
            <tr>
              <th className="data-grid-rownum" aria-label={t('row')} />
              {columns.map((c) => (
                <th key={c.name}>
                  <span className="data-grid-col-name">{c.name}</span>
                  {c.type && <span className="data-grid-col-type">{c.type}</span>}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i}>
                <td className="data-grid-rownum">{i + 1}</td>
                {columns.map((c, j) => (
                  <td key={c.name} className={typeof row[j] === 'number' ? 'data-grid-cell-number' : undefined}>
                    <DataGridCell value={row[j]} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="data-grid-footer">{gridFooter(rows.length, total)}</p>
    </div>
  );
}
