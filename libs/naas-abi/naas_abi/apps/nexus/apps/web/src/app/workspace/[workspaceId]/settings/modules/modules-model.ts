/**
 * Settings › Access › Modules: what the workspace offers of each module, one row per module (its
 * contents, agents, apps, workflows or pipelines, unfolded under it, each kind then item by item),
 * as the Users table shows it. Pure: the view is
 * `modules.tsx`; the offer is "<W> access" (`GET /api/workspaces/{id}/offer`), each change one
 * write of it as the caller (`PUT …/offer`).
 */
import { draftKey, modulesOf, ceilingWhole, type OfferCeiling } from '@/components/access/offer/offer-model';
import {
  OFFER_KINDS,
  WHOLE_MODULE,
  type OfferKind,
  type OfferState,
} from '@/lib/access-model/workspace-offer';
import type { PublishersView } from '@/lib/iam-admin/types';

/**
 * Access › Modules on a module's row (its search set to the module): where the pages under
 * Features (Agents, Apps, Workflows) send for what the workspace offers of a module.
 */
export function moduleRowHref(workspaceId: string, module: string): string {
  const page = `/workspace/${encodeURIComponent(workspaceId)}/settings/modules`;
  return module ? `${page}?module=${encodeURIComponent(module)}` : page;
}

/** The action that uses each kind, the one an offer grants (`module_scopes.USE_ACTION` of the
 *  engine): what a kind's row shows the events of (#1869). */
export const MODULE_USE_ACTION: Record<OfferKind, string> = {
  agents: 'module:UseAgent',
  apps: 'module:OpenApp',
  workflows: 'module:RunWorkflow',
  pipelines: 'module:RunPipeline',
  jobs: 'module:RunJob',
};

/** The catalog the Modules page reads what its actions emit of. */
export const MODULE_EMITS_SERVICES = ['module'];

export type ModuleOffer = 'whole' | 'items' | 'none';
export const MODULE_OFFER_LABELS: Record<ModuleOffer, string> = {
  whole: 'Whole module',
  items: 'Item by item',
  none: 'Not offered',
};

export type ModuleRow = {
  /** `${kind}|${module}`. */
  key: string;
  module: string;
  kind: OfferKind;
  kindLabel: string;
  offer: ModuleOffer;
  /** The items offered by name (not with the whole module). */
  items: string[];
  /** IAM lets the caller give something of it here. */
  grantable: boolean;
  /** The ceiling (the organization's offer) lets it be offered whole (#1690). */
  wholeAllowed: boolean;
};

const KIND_LABELS = Object.fromEntries(OFFER_KINDS.map((k) => [k.kind, k.label])) as Record<OfferKind, string>;

/** One row per module and kind: those IAM lets the caller give here, and those already offered. */
export function moduleRows(
  publishers: PublishersView | null,
  offered: OfferState['offered'],
  ceiling: OfferCeiling = null,
): ModuleRow[] {
  return modulesOf(publishers, offered, ceiling).flatMap(({ module, kinds, grantable }) =>
    kinds.map((kind) => {
      const listed = (offered[kind] ?? []).filter((item) => item.module === module);
      const whole = listed.some((item) => item.name === WHOLE_MODULE);
      const items = listed.filter((item) => item.name !== WHOLE_MODULE).map((item) => item.name).sort();
      return {
        key: `${kind}|${module}`,
        module,
        kind,
        kindLabel: KIND_LABELS[kind],
        offer: whole ? 'whole' : items.length ? 'items' : 'none',
        items,
        grantable,
        wholeAllowed: ceilingWhole(ceiling, kind, module),
      } satisfies ModuleRow;
    })
  );
}

export type ModuleColumnId = 'module' | 'kind' | 'offer';
export const MODULE_COLUMNS: { id: ModuleColumnId; label: string }[] = [
  { id: 'module', label: 'Module' },
  { id: 'kind', label: 'Contents' },
  { id: 'offer', label: 'Offered' },
];

export function moduleCellValues(row: ModuleRow, column: ModuleColumnId): string[] {
  if (column === 'module') return [row.module];
  if (column === 'kind') return [row.kindLabel];
  return [MODULE_OFFER_LABELS[row.offer]];
}

export function moduleSearchTexts(row: ModuleRow): string[] {
  return [row.module, row.kindLabel, MODULE_OFFER_LABELS[row.offer], ...row.items];
}

/** "Whole module", "2 items: Coach, Recruiter", "Not offered". */
export function offerSummary(row: ModuleRow): string {
  if (row.offer !== 'items') return MODULE_OFFER_LABELS[row.offer];
  return `${row.items.length} item${row.items.length === 1 ? '' : 's'}: ${row.items.join(', ')}`;
}

export const MODULE_EXPORT_HEADERS = ['Module', 'Contents', 'Offered', 'Items'];
export function moduleExportRow(row: ModuleRow): string[] {
  return [row.module, row.kindLabel, MODULE_OFFER_LABELS[row.offer], row.items.join('; ')];
}

// -- one row per module ----------------------------------------------------------------------

export type ModuleGroupOffer = 'whole' | 'partial' | 'none';
export const MODULE_GROUP_LABELS: Record<ModuleGroupOffer, string> = {
  whole: 'Whole module',
  partial: 'In part',
  none: 'Not offered',
};

/** A module and its contents: one row of the table, its kinds unfolded under it. */
export type ModuleGroup = {
  /** The module. */
  key: string;
  module: string;
  kinds: ModuleRow[];
  /** Every kind offered whole, some of it, or nothing. */
  offer: ModuleGroupOffer;
  /** IAM lets the caller give something of it here. */
  grantable: boolean;
  /** The ceiling lets every kind of it be offered whole (#1690). */
  wholeAllowed: boolean;
};

export function moduleGroups(
  publishers: PublishersView | null,
  offered: OfferState['offered'],
  ceiling: OfferCeiling = null,
): ModuleGroup[] {
  const groups = new Map<string, ModuleGroup>();
  for (const row of moduleRows(publishers, offered, ceiling)) {
    const group = groups.get(row.module) ?? {
      key: row.module,
      module: row.module,
      kinds: [],
      offer: 'none',
      grantable: false,
      wholeAllowed: true,
    };
    group.kinds.push(row);
    group.grantable = group.grantable || row.grantable;
    group.wholeAllowed = group.wholeAllowed && row.wholeAllowed;
    groups.set(row.module, group);
  }
  for (const group of groups.values()) {
    group.offer = group.kinds.every((k) => k.offer === 'whole')
      ? 'whole'
      : group.kinds.some((k) => k.offer !== 'none')
        ? 'partial'
        : 'none';
  }
  return [...groups.values()];
}

/** "Whole module", "Agents: whole · Apps: 2 items", "Not offered". */
export function groupSummary(group: ModuleGroup): string {
  if (group.offer !== 'partial') return MODULE_GROUP_LABELS[group.offer];
  return group.kinds
    .filter((k) => k.offer !== 'none')
    .map((k) => `${k.kindLabel}: ${k.offer === 'whole' ? 'whole' : `${k.items.length} item${k.items.length === 1 ? '' : 's'}`}`)
    .join(' · ');
}

/** What the module's switch writes: every kind whole (on), or nothing of it left (off). */
export function moduleDrafts(group: ModuleGroup, on: boolean): Record<string, boolean> {
  const drafts: Record<string, boolean> = {};
  for (const kind of group.kinds) {
    drafts[draftKey(kind.kind, group.module, WHOLE_MODULE)] = on;
    if (!on) for (const item of kind.items) drafts[draftKey(kind.kind, group.module, item)] = false;
  }
  return drafts;
}

export function groupCellValues(group: ModuleGroup, column: ModuleColumnId): string[] {
  if (column === 'module') return [group.module];
  if (column === 'kind') return group.kinds.map((k) => k.kindLabel);
  return [MODULE_GROUP_LABELS[group.offer]];
}

export function groupSearchTexts(group: ModuleGroup): string[] {
  return [group.module, MODULE_GROUP_LABELS[group.offer], ...group.kinds.flatMap(moduleSearchTexts)];
}
