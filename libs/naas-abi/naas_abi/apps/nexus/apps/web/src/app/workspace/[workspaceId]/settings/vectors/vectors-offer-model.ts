/**
 * Settings › Vectors (`GET` / `PUT /api/workspaces/{id}/offer/vectors`, or an organization's): the
 * vector collections of no workspace the caller lists (the platform's), and whether the workspace
 * uses each (#1935). A workspace uses one "<W> access" gives (`GivenVectors`) and neither it nor
 * "<O> access" above it closes (`OfferVectorsDeny`). On a workspace's own page (`gives`), checking
 * gives a collection, which only who holds it does (the platform admin; `givable`), and unchecking
 * takes it back. Elsewhere, unchecking closes and checking reopens. A workspace's own collections
 * are no row: always its own. Reopening lifts a Deny of its bound, which only the platform admin
 * does (IAM says so on save). Pure: the view is `vectors-offer.tsx`.
 */

export type PolicyRef = { id: string; name: string; owner_scope: string };

export type VectorOfferRow = {
  collection: string;
  /** Still in the vector store (false: closed here, then gone from it). */
  available: boolean;
  /** Given by the workspace's offer (a workspace's own page only). */
  given?: boolean;
  /** The caller may give it (they hold it: the platform admin). */
  givable?: boolean;
  /** Used here: given, and closed neither by this policy nor by the one above. */
  offered: boolean;
  /** Closed by the organization ("<O> access"): no workspace reopens it. */
  closed_above: boolean;
  editable: boolean;
  reason: string | null;
};

export type VectorsOfferState = {
  workspace_id: string;
  scope: string;
  access_policy: PolicyRef | null;
  /** The policy read: "<W> access" by default, or another policy of the workspace. */
  policy?: PolicyRef | null;
  ceiling: PolicyRef | null;
  editable: boolean;
  /** A workspace's own page: checking gives, unchecking takes back. */
  gives?: boolean;
  rows: VectorOfferRow[];
  error: string | null;
};

/** Whether a row's switch may change: unchecking an editable row; checking one given already
 *  (closed), or one the caller may give (`givable` says nothing elsewhere: reopening). */
export function rowSwitchable(row: VectorOfferRow): boolean {
  return row.editable && (row.offered || row.given === true || row.givable !== false);
}

/** What a batch change sends: each row of `keys` that may change, not yet `on` (`{collection: on}`). */
export function bulkChanges(rows: VectorOfferRow[], keys: Iterable<string>, on: boolean): Record<string, boolean> {
  const picked = new Set(keys);
  return Object.fromEntries(
    rows
      .filter((row) => picked.has(row.collection) && rowSwitchable(row) && row.offered !== on)
      .map((row) => [row.collection, on])
  );
}

/** What a row says under its switch: why it cannot change, or that the store lost it. */
export function rowNote(row: VectorOfferRow): string | null {
  if (row.reason) return row.reason;
  if (!row.available) return row.given ? 'No longer in the vector store: given here only.' : 'No longer in the vector store: closed here only.';
  if (row.editable && !rowSwitchable(row)) return 'Only who holds it gives it (the platform admin).';
  return null;
}

/** The columns of the table: each sorts and filters, as Settings › Users. */
export type VectorOfferColumnId = 'collection' | 'offered';
export const VECTOR_OFFER_COLUMNS: { id: VectorOfferColumnId; label: string }[] = [
  { id: 'collection', label: 'Collection' },
  { id: 'offered', label: 'Offered' },
];

/** What a column filter sees of a row (what it holds, not an unsaved change). */
export function vectorOfferCellValues(row: VectorOfferRow, column: VectorOfferColumnId): string[] {
  if (column === 'collection') return [row.collection];
  return [row.offered ? 'Offered' : 'Not offered'];
}

/** What the search bar reads of a row. */
export function vectorOfferSearchTexts(row: VectorOfferRow): string[] {
  return [
    row.collection,
    row.offered ? 'offered' : 'not offered',
    row.closed_above ? 'closed by the organization' : '',
    row.available ? '' : 'gone',
  ];
}

export const VECTOR_OFFER_EXPORT_HEADERS = ['Collection', 'Offered', 'Closed by the organization'];

export function vectorOfferExportRow(row: VectorOfferRow): string[] {
  return [row.collection, row.offered ? 'Yes' : 'No', row.closed_above ? 'Yes' : 'No'];
}
