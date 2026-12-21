/**
 * Features › Agents, Apps and Orchestrations of an organization and of the platform (#1982): a
 * view of the level's Access › Modules on its kinds, the module items alone (what a workspace
 * builds itself is a workspace's own). Its columns (search, sort, filter, export, as Settings ›
 * Users) and its links. Pure: the view is `module-items-page.tsx`.
 */
import { PLATFORM_ACCESS_PATH } from '@/components/access/access-paths';
import { enabledLabel, type ModuleItem } from '@/components/settings/module-items-model';
import { OFFER_KINDS, type OfferKind } from '@/lib/access-model/workspace-offer';
import { orgIdOf } from '@/lib/access-model/target';

export type ModuleItemsPageId = 'agents' | 'apps' | 'orchestrations';

/** A page's words (its title, its noun, the name column's heading) are its messages,
 *  `settings.workspace.shared.moduleItemsPage.pages.<id>`. */
export type ModuleItemsPageSpec = {
  /** The kinds it lists, as Access › Modules names them. */
  kinds: readonly OfferKind[];
};

/** Each page and its kinds: Agents `agents`, Apps `apps`, Orchestrations `workflows`, `pipelines`
 *  and `jobs`, as a workspace's pages. */
export const MODULE_ITEMS_PAGES: Readonly<Record<ModuleItemsPageId, ModuleItemsPageSpec>> = {
  agents: { kinds: ['agents'] },
  apps: { kinds: ['apps'] },
  orchestrations: { kinds: ['workflows', 'pipelines', 'jobs'] },
};

/** What a row's Type says: `agent`, `app`, `workflow`, `pipeline` or `job`. */
export const itemType = (kind: OfferKind): string => OFFER_KINDS.find((k) => k.kind === kind)?.type ?? kind;

export type ModuleItemColumnId = 'name' | 'type' | 'module' | 'enabled';

/** The columns, headed by `label`: a Type column only where the page lists more than one kind
 *  (Orchestrations). */
export function moduleItemColumns(
  spec: ModuleItemsPageSpec,
  label: (id: ModuleItemColumnId) => string
): { id: ModuleItemColumnId; label: string }[] {
  const ids: ModuleItemColumnId[] = ['name', ...(spec.kinds.length > 1 ? (['type'] as const) : []), 'module', 'enabled'];
  return ids.map((id) => ({ id, label: label(id) }));
}

/** What the Enabled column says of an item, in the page's words. */
export type EnabledText = (item: ModuleItem) => string;

/** What a column filter sees of a row. */
export function moduleItemCellValues(
  item: ModuleItem,
  column: ModuleItemColumnId,
  enabled: EnabledText = enabledLabel
): string[] {
  if (column === 'name') return [item.label];
  if (column === 'type') return [itemType(item.kind)];
  if (column === 'enabled') return [enabled(item)];
  return [item.module];
}

/** What the search bar reads of a row: its label, its name and its module. */
export function moduleItemSearchTexts(item: ModuleItem): string[] {
  return [item.label, item.name, item.module];
}

/** The export's columns, headed in the page's words. */
export const MODULE_ITEM_EXPORT_COLUMNS = ['name', 'key', 'type', 'module', 'enabled'] as const;

/** A row of the CSV / Excel export. */
export function moduleItemExportRow(item: ModuleItem, enabled: EnabledText = enabledLabel): string[] {
  return [item.label, item.name, itemType(item.kind), item.module, enabled(item)];
}

/** The rows by module then label: the order rows that tie on the sorted column keep. */
export function sortedModuleItems(items: readonly ModuleItem[]): ModuleItem[] {
  return [...items].sort(
    (a, b) => a.module.localeCompare(b.module) || a.label.toLowerCase().localeCompare(b.label.toLowerCase()),
  );
}

/** A module's row in the organization's Access › Modules ("<O> access"). */
export function orgModulesHref(orgId: string, module: string): string {
  const page = `/organizations/${encodeURIComponent(orgId)}/settings/modules`;
  return module ? `${page}?${new URLSearchParams({ module }).toString()}` : page;
}

/** A module's row in Platform settings › Access › Modules, the organization (or New
 *  organizations) picked there too. */
export function platformModulesHref(target: string, module: string): string {
  const query = new URLSearchParams({ org: orgIdOf(target) ?? target });
  if (module) query.set('module', module);
  return `${PLATFORM_ACCESS_PATH}/modules?${query.toString()}`;
}
