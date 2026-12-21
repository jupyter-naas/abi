/**
 * Platform settings › Resources › Workflows, pure: every workflow and pipeline the modules bring
 * (`GET /api/admin/system/workflows`), read only, as a Settings table reads it.
 */
import { authFetch } from '@/stores/auth';
import { msg, UserError } from '@/i18n/message';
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
export const CATALOG_COLUMN_IDS: CatalogColumn[] = ['name', 'type', 'module', 'orchestration'];

/** The table's columns, named by the page (`label`, in its language). */
export function catalogColumns(label: (id: CatalogColumn) => string): SettingsColumn<CatalogColumn>[] {
  return CATALOG_COLUMN_IDS.map((id) => ({ id, label: label(id) }));
}

/** What the Orchestrations column says: shown there (it runs and is followed), or not. */
export type OrchestrationWords = { shown: string; apiOnly: string };

export const orchestrationLabel = (row: Pick<CatalogWorkflow, 'orchestration'>, words: OrchestrationWords) =>
  row.orchestration ? words.shown : words.apiOnly;

export function catalogCellValues(row: CatalogWorkflow, column: CatalogColumn, words: OrchestrationWords): string[] {
  if (column === 'name') return [row.display_name];
  if (column === 'type') return [row.type];
  if (column === 'module') return [row.module_id];
  return [orchestrationLabel(row, words)];
}

export const catalogSearchTexts = (row: CatalogWorkflow) => [row.display_name, row.name, row.module_id, row.description];

export const catalogKey = (row: Pick<CatalogWorkflow, 'type' | 'module_id' | 'name'>) =>
  `${row.type}/${row.module_id}/${row.name}`;

/** The export's columns, in order: the page names each (`label`). */
export const CATALOG_EXPORT_COLUMNS = ['name', 'key', 'type', 'module', 'description', 'orchestration'] as const;

export function catalogExportRow(row: CatalogWorkflow, words: OrchestrationWords): string[] {
  return [row.display_name, row.name, row.type, row.module_id, row.description, orchestrationLabel(row, words)];
}

type Fetcher = (url: string, init?: RequestInit) => Promise<Response>;

export async function fetchWorkflowCatalog(fetcher: Fetcher = authFetch): Promise<CatalogWorkflow[]> {
  const response = await fetcher('/api/admin/system/workflows');
  if (!response.ok) {
    // What the API says is shown as received; without it, the page's own words.
    let reason: string | null = null;
    try {
      const detail = (await response.json())?.detail;
      if (typeof detail === 'string') reason = detail;
      else if (detail?.reason) reason = String(detail.reason);
    } catch {
      // no JSON body
    }
    if (reason !== null) throw new Error(reason);
    throw new UserError(msg('settings.platform.workflows.loadFailedStatus', { status: response.status }));
  }
  return ((await response.json()) as { workflows?: CatalogWorkflow[] }).workflows ?? [];
}
