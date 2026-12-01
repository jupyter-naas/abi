/** The dataset shapes shared by the workspace feature and Platform Settings › Data › Datasets. */

/** Where the datasets come from: Platform Settings (every namespace) or a workspace (what IAM lets through). */
export type DatasetsScope = 'platform' | 'workspace';

export interface DatasetColumn {
  name: string;
  type: string;
}

export interface DatasetPartition {
  column: string;
  transform: string;
}

export interface DatasetInfo {
  name: string;
  namespace: string;
  columns: DatasetColumn[];
  partitions: DatasetPartition[];
  primary_key: string[];
  snapshot_id: number;
  location: string;
  /** Rows in the table, from the list only, best effort: null or missing when not counted. */
  rows?: number | null;
  /** Bytes in the table's data files (#1687): null or missing when unknown. */
  size_bytes?: number | null;
}

export interface DatasetQueryResult {
  columns: string[];
  rows: Record<string, unknown>[];
  truncated: boolean;
  limit: number;
}

/** The sidebar's filters: the namespaces picked (none: every one) and the search. */
export interface DatasetsFilters {
  namespaces: readonly string[];
  query: string;
}
