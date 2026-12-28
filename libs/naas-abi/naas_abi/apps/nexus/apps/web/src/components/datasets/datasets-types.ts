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
  /** Bytes of the table's live files (data + deletes); rows inlined in the catalog are not counted. Null or missing when unknown. */
  size_bytes?: number | null;
  /** ISO datetime (UTC) of the last snapshot that changed the table: null or missing when unknown. */
  updated_at?: string | null;
  /** What the deployment says of the table's namespace (`dataset_namespaces`): its label and
   *  description, put on each of its tables by the workspace's list. */
  namespace_label?: string | null;
  namespace_description?: string | null;
}

/** One entry of the list's `namespaces`: what the deployment says of a namespace. */
export interface DatasetNamespaceAbout {
  namespace: string;
  label?: string | null;
  description?: string | null;
}

/** One snapshot of `GET /api/datasets/{namespace}/{name}/history`, oldest first. */
export interface DatasetSnapshot {
  snapshot_id: number;
  created_at: string;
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
