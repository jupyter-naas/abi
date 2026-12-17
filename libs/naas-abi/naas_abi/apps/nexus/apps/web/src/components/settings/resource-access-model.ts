/**
 * Settings › Ontologies and Settings › Graphs (`/api/workspaces/{id}/resource-access/{kind}`): what
 * each row may do under the draft being edited, and the table's columns (search, sort, filter,
 * export, as Settings › Users). Pure: the view is `resource-access.tsx`.
 */
import type { SettingsColumn } from '@/components/settings/users-table/settings-table';

export type ResourceKind = 'ontologies' | 'graphs';
export type ResourcePolicy = {
  enabled?: string[];
  /** Ontologies: every file, the ones added later too (#2016), saved as one ref. */
  every?: boolean;
  read?: string[];
  write?: string[];
  /** Graphs: the ones the organization shares with all its workspaces (read; its admins'). */
  organization?: string[];
  read_all?: boolean;
  /** Graphs: every graph `read_all` reads is edited too (the schema graph excepted). */
  write_all?: boolean;
  include_owned?: boolean;
  allow_create?: boolean;
};
export type ResourceEntry = {
  id: string;
  name: string;
  description: string;
  available: boolean;
  owned?: boolean;
  read_only?: boolean;
};

export type ResourceAccess = 'enabled' | 'disabled' | 'edit' | 'read' | 'none';

/** A catalog entry and what the draft gives it. */
export type ResourceRow = ResourceEntry & {
  access: ResourceAccess;
  /** Ontologies: enabled. */
  enabled: boolean;
  /** Graphs: included as a graph created in this workspace. */
  ownedIncluded: boolean;
  /** Graphs: read because the organization shares it with all its workspaces. */
  organizationShared: boolean;
  readable: boolean;
  editable: boolean;
};

/** Each catalog entry under the current (unsaved) draft. */
export function resourceRows(kind: ResourceKind, catalog: readonly ResourceEntry[], draft: ResourcePolicy): ResourceRow[] {
  return catalog.map((item) => {
    const enabled = (kind === 'ontologies' && !!draft.every) || !!draft.enabled?.includes(item.id);
    const ownedIncluded = !!draft.include_owned && !!item.owned;
    const organizationShared = !!draft.organization?.includes(item.id);
    const editable =
      !item.read_only && (ownedIncluded || (!!draft.read_all && !!draft.write_all) || !!draft.write?.includes(item.id));
    const readable =
      !!draft.read_all ||
      ownedIncluded ||
      organizationShared ||
      !!draft.read?.includes(item.id) ||
      !!draft.write?.includes(item.id);
    const access: ResourceAccess =
      kind === 'ontologies'
        ? enabled
          ? 'enabled'
          : 'disabled'
        : editable
          ? 'edit'
          : draft.read_all || ownedIncluded || organizationShared || draft.read?.includes(item.id)
            ? 'read'
            : 'none';
    return { ...item, access, enabled, ownedIncluded, organizationShared, readable, editable };
  });
}

export const ACCESS_LABELS: Record<ResourceAccess, string> = {
  enabled: 'Enabled',
  disabled: 'Disabled',
  edit: 'Read & edit',
  read: 'Read only',
  none: 'No access',
};

export type ResourceColumnId = 'name' | 'enabled' | 'read' | 'edit' | 'availability';
const CHECK_COLUMN = 'w-24';

export const ONTOLOGY_COLUMNS: SettingsColumn<ResourceColumnId>[] = [
  { id: 'name', label: 'Ontology' },
  { id: 'enabled', label: 'Enabled', className: CHECK_COLUMN },
  { id: 'availability', label: 'Availability', className: 'w-36' },
];
export const GRAPH_COLUMNS: SettingsColumn<ResourceColumnId>[] = [
  { id: 'name', label: 'Named graph' },
  { id: 'read', label: 'Read', className: CHECK_COLUMN },
  { id: 'edit', label: 'Edit', className: CHECK_COLUMN },
  { id: 'availability', label: 'Availability', className: 'w-36' },
];

export const resourceColumns = (kind: ResourceKind) => (kind === 'ontologies' ? ONTOLOGY_COLUMNS : GRAPH_COLUMNS);

const yesNo = (value: boolean) => (value ? 'Yes' : 'No');
const availabilityLabel = (row: ResourceRow) => (row.available ? 'Available' : 'Unavailable');

/** What a column filter sees of a row: what the draft gives it. */
export function resourceCellValues(row: ResourceRow, column: ResourceColumnId): string[] {
  if (column === 'name') return [row.name];
  if (column === 'enabled') return [ACCESS_LABELS[row.enabled ? 'enabled' : 'disabled']];
  if (column === 'read') return [yesNo(row.readable)];
  if (column === 'edit') return [yesNo(row.editable)];
  return [availabilityLabel(row)];
}

/** What the search bar reads of a row: its name, description, access and availability. */
export function resourceSearchTexts(row: ResourceRow): string[] {
  return [row.name, row.description, ACCESS_LABELS[row.access], availabilityLabel(row)];
}

export function resourceExportHeaders(kind: ResourceKind): string[] {
  return kind === 'ontologies'
    ? ['Ontology', 'Id', 'Description', 'Enabled', 'Availability']
    : ['Named graph', 'Id', 'Description', 'Read', 'Edit', 'Availability'];
}

export function resourceExportRow(kind: ResourceKind, row: ResourceRow): string[] {
  const access = kind === 'ontologies' ? [yesNo(row.enabled)] : [yesNo(row.readable), yesNo(row.editable)];
  return [row.name, row.id, row.description, ...access, availabilityLabel(row)];
}

/** What a graph is given: to read, to read and edit, or nothing. */
export type GraphLevel = 'read' | 'edit' | 'none';
export const GRAPH_LEVEL_LABELS: Record<GraphLevel, string> = {
  read: 'Read',
  edit: 'Read and edit',
  none: 'No access',
};

/** The policy with each of `ids` enabled (or not): Settings › Ontologies. Taking one back from
 *  every file names the others (`enabled` holds each file then, as the editor reads it). */
export function withOntologies(policy: ResourcePolicy, ids: readonly string[], on: boolean): ResourcePolicy {
  const enabled = new Set(policy.enabled ?? []);
  for (const id of ids) {
    if (on) enabled.add(id);
    else enabled.delete(id);
  }
  return { ...policy, ...(policy.every ? { every: on } : {}), enabled: [...enabled] };
}

/** The policy with each of `ids` given `level`: editing reads too, and reading no more stops editing. */
export function withGraphLevel(policy: ResourcePolicy, ids: readonly string[], level: GraphLevel): ResourcePolicy {
  const read = new Set(policy.read ?? []);
  const write = new Set(policy.write ?? []);
  for (const id of ids) {
    if (level === 'none') {
      read.delete(id);
      write.delete(id);
    } else {
      read.add(id);
      if (level === 'edit') write.add(id);
      else write.delete(id);
    }
  }
  return { ...policy, read: [...read], write: [...write] };
}

/** Whether a row can take `level` here: a graph read through "every graph", as the
 *  workspace's own or as the organization's shared one is not given (read) one by one, and
 *  the schema graph is never edited. */
export function graphLevelFits(row: ResourceRow, level: GraphLevel, policy: ResourcePolicy): boolean {
  if (row.ownedIncluded) return false;
  if (level === 'edit') return !row.read_only && !(policy.read_all && policy.write_all);
  // Shared by the organization: read whatever this workspace gives it.
  if (row.organizationShared) return false;
  return !policy.read_all;
}
