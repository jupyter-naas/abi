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

export type ModuleItemsPageSpec = {
  title: string;
  /** The kinds it lists, as Access › Modules names them. */
  kinds: readonly OfferKind[];
  noun: string;
  plural: string;
  /** The heading of the name column. */
  nameLabel: string;
};

/** Each page and its kinds: Agents `agents`, Apps `apps`, Orchestrations `workflows`, `pipelines`
 *  and `jobs`, as a workspace's pages. */
export const MODULE_ITEMS_PAGES: Readonly<Record<ModuleItemsPageId, ModuleItemsPageSpec>> = {
  agents: { title: 'Agents', kinds: ['agents'], noun: 'agent', plural: 'agents', nameLabel: 'Agent' },
  apps: { title: 'Apps', kinds: ['apps'], noun: 'app', plural: 'apps', nameLabel: 'App' },
  orchestrations: {
    title: 'Orchestrations',
    kinds: ['workflows', 'pipelines', 'jobs'],
    noun: 'orchestration',
    plural: 'orchestrations',
    nameLabel: 'Name',
  },
};

/** What a row's Type says: `agent`, `app`, `workflow`, `pipeline` or `job`. */
export const itemType = (kind: OfferKind): string => OFFER_KINDS.find((k) => k.kind === kind)?.type ?? kind;

export type ModuleItemColumnId = 'name' | 'type' | 'module' | 'enabled';

/** The columns: a Type column only where the page lists more than one kind (Orchestrations). */
export function moduleItemColumns(spec: ModuleItemsPageSpec): { id: ModuleItemColumnId; label: string }[] {
  return [
    { id: 'name', label: spec.nameLabel },
    ...(spec.kinds.length > 1 ? [{ id: 'type' as const, label: 'Type' }] : []),
    { id: 'module', label: 'Module' },
    { id: 'enabled', label: 'Enabled' },
  ];
}

/** What a column filter sees of a row. */
export function moduleItemCellValues(item: ModuleItem, column: ModuleItemColumnId): string[] {
  if (column === 'name') return [item.label];
  if (column === 'type') return [itemType(item.kind)];
  if (column === 'enabled') return [enabledLabel(item)];
  return [item.module];
}

/** What the search bar reads of a row: its label, its name and its module. */
export function moduleItemSearchTexts(item: ModuleItem): string[] {
  return [item.label, item.name, item.module];
}

export const MODULE_ITEM_EXPORT_HEADERS = ['Name', 'Key', 'Type', 'Module', 'Enabled'];

/** A row of the CSV / Excel export. */
export function moduleItemExportRow(item: ModuleItem): string[] {
  return [item.label, item.name, itemType(item.kind), item.module, enabledLabel(item)];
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
