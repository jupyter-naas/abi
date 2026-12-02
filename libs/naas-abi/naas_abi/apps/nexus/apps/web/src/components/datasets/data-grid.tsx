'use client';

/** Rows and typed columns: a table's data, a query's results, any tabular view of the data browser. */
import { formatRows } from './datasets-model';
import './data-grid.css';

// Cell values may be negative or fractional (not a count): as the data browser shows them.
const NUMBER = new Intl.NumberFormat('en-US');

/** A cell as the grids show it: null, numbers, booleans, text (long text in its tooltip). */
export function DataGridCell({ value }: { value: unknown }) {
  if (value === null || value === undefined || value === '') {
    return <span className="data-grid-null">null</span>;
  }
  if (typeof value === 'number') return <span className="data-grid-number">{NUMBER.format(value)}</span>;
  if (typeof value === 'boolean') return <span className="data-grid-boolean">{String(value)}</span>;
  const text = typeof value === 'string' ? value : JSON.stringify(value);
  return <span title={text.length > 60 ? text : undefined}>{text}</span>;
}

/** "100 of 320,000 rows" when the table holds more than shown, else "12 rows". */
export function gridFooter(shown: number, total?: number | null): string {
  if (total !== null && total !== undefined && total > shown) return `${formatRows(shown)} of ${formatRows(total)} rows`;
  return `${formatRows(shown)} ${shown === 1 ? 'row' : 'rows'}`;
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
  return (
    <div className="data-grid">
      <div className="data-grid-scroll">
        <table className="data-grid-table">
          <thead>
            <tr>
              <th className="data-grid-rownum" aria-label="Row" />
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
