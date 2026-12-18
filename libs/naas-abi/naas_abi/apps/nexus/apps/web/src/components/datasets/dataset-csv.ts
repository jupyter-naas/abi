/**
 * CSV checks and names for writing a dataset table, shared by Platform's data browser
 * (`settings/system/data/services/dataset.tsx`) and a workspace's Datasets. They mirror what
 * the API refuses (`services/datasets/csv_tables.py`), so the dialog says it first.
 */

/** The dataset port's identifiers: a letter, then letters, digits or "_". */
export const IDENTIFIER = /^[A-Za-z][A-Za-z0-9_]*$/;

/** The largest CSV one upload takes (the API's `MAX_CSV_BYTES`). */
export const MAX_CSV_BYTES = 8 * 1024 * 1024;

/** An error for CSV the API would refuse, or null. Comment lines (#) are skipped. */
export function csvProblem(text: string): string | null {
  const lines = text.split(/\r?\n/).filter((line) => !line.startsWith('#'));
  const header = lines.find((line) => line.trim() !== '');
  if (!header) return 'Start with a header row naming the columns, e.g. id,name.';
  const columns = header.split(',').map((c) => c.trim().replace(/^"|"$/g, ''));
  if (columns.some((c) => c === '')) return 'The header row has an empty column name.';
  const seen = new Set<string>();
  for (const column of columns) {
    if (seen.has(column)) return `The column "${column}" appears twice in the header.`;
    seen.add(column);
  }
  return null;
}

/** A new table's CSV: `csvProblem`, and header names the table can take as columns. */
export function newTableCsvProblem(text: string): string | null {
  const problem = csvProblem(text);
  if (problem) return problem;
  const header = text.split(/\r?\n/).find((line) => !line.startsWith('#') && line.trim() !== '') ?? '';
  const bad = header
    .split(',')
    .map((c) => c.trim().replace(/^"|"$/g, ''))
    .find((c) => !IDENTIFIER.test(c));
  return bad === undefined
    ? null
    : `The column "${bad}" must start with a letter, then letters, digits or "_".`;
}

/** An error for a table or namespace name, or null. */
export function nameProblem(name: string, what: 'table' | 'namespace' = 'table'): string | null {
  const trimmed = name.trim();
  if (!trimmed) return `Name the ${what}.`;
  return IDENTIFIER.test(trimmed) ? null : 'Letters, digits and "_", starting with a letter.';
}

/** The table a dropped file is named after (`orders.csv` → `orders`), or null. */
export function csvDropName(file: { name: string }): string | null {
  const match = file.name.match(/^([A-Za-z][A-Za-z0-9_]*)\.csv$/i);
  return match ? match[1] : null;
}
