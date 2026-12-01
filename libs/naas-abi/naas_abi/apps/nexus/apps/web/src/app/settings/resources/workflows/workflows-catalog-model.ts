/**
 * Platform settings › Resources › Workflows, pure: every workflow and pipeline the modules bring
 * (`GET /api/admin/system/workflows`), read only, as a Settings table reads it.
 */
import { authFetch } from '@/stores/auth';
import type { SettingsColumn } from '@/components/settings/users-table/settings-table';

export { PLATFORM_WORKFLOWS_PATH } from './workflows-path';

export interface CatalogWorkflow {
  type: 'workflow' | 'pipeline';
  module_id: string;
  name: string;
  display_name: string;
  description: string;
  /** The jobs runtime runs it: it shows in Orchestrations. */
  orchestration: boolean;
}

export type CatalogColumn = 'name' | 'type' | 'module' | 'orchestration';
export const CATALOG_COLUMNS: SettingsColumn<CatalogColumn>[] = [
  { id: 'name', label: 'Name' },
  { id: 'type', label: 'Type' },
  { id: 'module', label: 'Module' },
  { id: 'orchestration', label: 'Orchestrations' },
];

/** What the Orchestrations column says: shown there (it runs and is followed) or not. */
export const orchestrationLabel = (row: Pick<CatalogWorkflow, 'orchestration'>) =>
  row.orchestration ? 'Shown' : 'Agents and API only';

export function catalogCellValues(row: CatalogWorkflow, column: CatalogColumn): string[] {
  if (column === 'name') return [row.display_name];
  if (column === 'type') return [row.type];
  if (column === 'module') return [row.module_id];
  return [orchestrationLabel(row)];
}

export const catalogSearchTexts = (row: CatalogWorkflow) => [row.display_name, row.name, row.module_id, row.description];

export const catalogKey = (row: Pick<CatalogWorkflow, 'type' | 'module_id' | 'name'>) =>
  `${row.type}/${row.module_id}/${row.name}`;

export const CATALOG_EXPORT_HEADERS = ['Name', 'Key', 'Type', 'Module', 'Description', 'Orchestrations'];

export function catalogExportRow(row: CatalogWorkflow): string[] {
  return [row.display_name, row.name, row.type, row.module_id, row.description, orchestrationLabel(row)];
}

type Fetcher = (url: string, init?: RequestInit) => Promise<Response>;

export async function fetchWorkflowCatalog(fetcher: Fetcher = authFetch): Promise<CatalogWorkflow[]> {
  const response = await fetcher('/api/admin/system/workflows');
  if (!response.ok) {
    let reason = `Could not load the workflows (HTTP ${response.status}).`;
    try {
      const detail = (await response.json())?.detail;
      if (typeof detail === 'string') reason = detail;
      else if (detail?.reason) reason = String(detail.reason);
    } catch {
      // no JSON body
    }
    throw new Error(reason);
  }
  return ((await response.json()) as { workflows?: CatalogWorkflow[] }).workflows ?? [];
}
