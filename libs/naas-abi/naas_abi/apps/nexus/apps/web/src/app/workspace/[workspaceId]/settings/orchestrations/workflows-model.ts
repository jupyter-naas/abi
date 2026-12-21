import { authFetch } from '@/stores/auth';
import { ceilingAllows, isOffered, type OfferCeiling } from '@/components/access/offer/offer-model';
import type { ModuleItem } from '@/components/settings/module-items-model';
import { msg, UserError } from '@/i18n/message';
import { OFFER_KINDS, type OfferKind, type OfferState } from '@/lib/access-model/workspace-offer';

/** A workflow, pipeline or job of the workspace's modules, as Settings › Workflows lists it. */
export interface WorkflowSetting {
  type: 'workflow' | 'pipeline' | 'job';
  module_id: string;
  name: string;
  display_name: string;
  description: string;
}

export function workflowKey(item: Pick<WorkflowSetting, 'type' | 'module_id' | 'name'>): string {
  return `${item.type}/${item.module_id}/${item.name}`;
}

/**
 * A row of the table: a workflow or pipeline the caller may run (`listed`), or a module's one they
 * may not (disabled, or not usable by them), with what the catalog says of it; its module item
 * (`item`, the Enabled checkbox).
 */
export type WorkflowRow = WorkflowSetting & { item?: ModuleItem | null; listed?: boolean };

/** The offer kind of a row's type. */
export const workflowKind = (type: WorkflowSetting['type']): OfferKind =>
  type === 'pipeline' ? 'pipelines' : type === 'job' ? 'jobs' : 'workflows';

const TYPE_OF_KIND: Partial<Record<OfferKind, WorkflowSetting['type']>> = {
  workflows: 'workflow',
  pipelines: 'pipeline',
  jobs: 'job',
};

/**
 * The rows, by module then name: each orchestration the jobs catalogs declare (`items`), with its
 * module item (`catalog`, the Enabled checkbox). A module item that is no orchestration (a workflow
 * an agent runs as a tool alone) is Settings › Workflows', not listed here.
 */
export function workflowRows(items: WorkflowSetting[], catalog: readonly ModuleItem[] = []): WorkflowRow[] {
  const byKey = new Map(
    catalog
      .filter((item) => item.kind in TYPE_OF_KIND)
      .map((item) => [`${item.kind}|${item.module}|${item.name}`, item]),
  );
  const listed: WorkflowRow[] = items.map((setting) => {
    const key = `${workflowKind(setting.type)}|${setting.module_id}|${setting.name}`;
    const item = byKey.get(key) ?? null;
    byKey.delete(key);
    return { ...setting, item, listed: true };
  });
  return sortedWorkflows(listed);
}

/** The rows by module then name: the order rows that tie on the sorted column keep. */
export function sortedWorkflows<T extends WorkflowSetting>(items: T[]): T[] {
  return [...items].sort(
    (a, b) =>
      a.module_id.localeCompare(b.module_id) ||
      a.display_name.toLowerCase().localeCompare(b.display_name.toLowerCase())
  );
}

/** The columns of the table: each sorts and filters, as Settings › Users. */
export type WorkflowColumnId = 'name' | 'type' | 'module' | 'enabled';
export const WORKFLOW_COLUMN_IDS: readonly WorkflowColumnId[] = ['name', 'type', 'module', 'enabled'];

/** What the Enabled column says of a row's item (none: always enabled), in the page's words. */
export type WorkflowEnabledText = (item: ModuleItem | null) => string;

/** What a column filter sees of a row. */
export function workflowCellValues(item: WorkflowRow, column: WorkflowColumnId, enabled: WorkflowEnabledText): string[] {
  if (column === 'name') return [item.display_name];
  if (column === 'type') return [item.type];
  if (column === 'enabled') return [enabled(item.item ?? null)];
  return [item.module_id];
}

/** What the search bar reads of a row: its names, module and description. */
export function workflowSearchTexts(item: WorkflowSetting): string[] {
  return [item.display_name, item.name, item.module_id, item.description];
}

/** The export's columns, headed in the page's words. */
export const WORKFLOW_EXPORT_COLUMNS = ['name', 'key', 'type', 'module', 'description', 'enabled'] as const;

/** A row of the CSV / Excel export. */
export function workflowExportRow(item: WorkflowRow, enabled: WorkflowEnabledText): string[] {
  return [item.display_name, item.name, item.type, item.module_id, item.description, enabled(item.item ?? null)];
}

type Fetcher = (url: string, init?: RequestInit) => Promise<Response>;

const settingsUrl = (workspaceId: string) =>
  `/api/workspaces/${encodeURIComponent(workspaceId)}/orchestrations/settings`;

/** The API's `detail` (D6: shown as received), else ours. */
async function errorOf(response: Response, fallback: UserError): Promise<Error> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === 'string') return new Error(body.detail);
  } catch {
    // not JSON
  }
  return fallback;
}

export async function fetchWorkflowSettings(
  workspaceId: string,
  fetcher: Fetcher = authFetch
): Promise<WorkflowSetting[]> {
  const response = await fetcher(settingsUrl(workspaceId));
  if (!response.ok) {
    throw await errorOf(
      response,
      new UserError(msg('settings.workspace.orchestrations.errors.load', { status: response.status }))
    );
  }
  const body = (await response.json()) as { orchestrations?: WorkflowSetting[] };
  return body.orchestrations ?? [];
}

/**
 * The modules the workspace offers something of (Settings › Modules: a whole module, or some of
 * its items, of any kind): the orchestrations listed are theirs alone. Null while the offer is
 * not read (nothing is filtered then).
 */
export function offeredModules(offered: OfferState['offered'] | null | undefined): Set<string> | null {
  if (!offered) return null;
  const found = new Set<string>();
  for (const { kind } of OFFER_KINDS) {
    for (const item of offered[kind] ?? []) found.add(item.module);
  }
  return found;
}

/**
 * The rows the organization lets the workspace offer (`ceiling`, #1690), and those it offers
 * already (to be taken back): an orchestration above the ceiling is not shown, as a feature the
 * organization does not offer is not. All of them while nothing bounds it.
 */
export function rowsWithinCeiling<T extends Pick<WorkflowSetting, 'type' | 'module_id' | 'name'>>(
  rows: T[],
  ceiling: OfferCeiling,
  offered: OfferState['offered'] | null | undefined,
): T[] {
  if (!ceiling) return rows;
  return rows.filter((row) => {
    const kind = workflowKind(row.type);
    return (
      (offered ? isOffered(offered, kind, row.module_id, row.name) : false) ||
      ceilingAllows(ceiling, kind, row.module_id, row.name)
    );
  });
}

/** The rows of the modules offered (all of them while the offer is not read). */
export function rowsOfModules<T extends Pick<WorkflowSetting, 'module_id'>>(rows: T[], modules: Set<string> | null): T[] {
  return modules ? rows.filter((row) => modules.has(row.module_id)) : rows;
}
