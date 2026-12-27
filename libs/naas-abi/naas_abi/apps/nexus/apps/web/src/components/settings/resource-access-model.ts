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
  /** Ontologies: the platform ontology, every workspace's (#2234): always on, never switched. */
  platform?: boolean;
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
    const enabled = (kind === 'ontologies' && (!!item.platform || !!draft.every)) || !!draft.enabled?.includes(item.id);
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

/** The words the table says of a row, in the page's language (`useResourceText`). */
export type ResourceText = {
  access: (access: ResourceAccess) => string;
  yesNo: (value: boolean) => string;
  availability: (available: boolean) => string;
};

export type ResourceColumnId = 'name' | 'enabled' | 'read' | 'edit' | 'availability';
/** A column's heading, by what it is: the name column names the kind (Ontology, Named graph). */
export type ResourceHeading = 'ontology' | 'namedGraph' | 'id' | 'description' | 'enabled' | 'read' | 'edit' | 'availability';
const CHECK_COLUMN = 'w-24';

const ONTOLOGY_COLUMNS: (Omit<SettingsColumn<ResourceColumnId>, 'label'> & { heading: ResourceHeading })[] = [
  { id: 'name', heading: 'ontology' },
  { id: 'enabled', heading: 'enabled', className: CHECK_COLUMN },
  { id: 'availability', heading: 'availability', className: 'w-36' },
];
const GRAPH_COLUMNS: (Omit<SettingsColumn<ResourceColumnId>, 'label'> & { heading: ResourceHeading })[] = [
  { id: 'name', heading: 'namedGraph' },
  { id: 'read', heading: 'read', className: CHECK_COLUMN },
  { id: 'edit', heading: 'edit', className: CHECK_COLUMN },
  { id: 'availability', heading: 'availability', className: 'w-36' },
];

/** The table's columns, headed by `label`. */
export const resourceColumns = (
  kind: ResourceKind,
  label: (heading: ResourceHeading) => string
): SettingsColumn<ResourceColumnId>[] =>
  (kind === 'ontologies' ? ONTOLOGY_COLUMNS : GRAPH_COLUMNS).map(({ heading, ...column }) => ({
    ...column,
    label: label(heading),
  }));

/** What a column filter sees of a row: what the draft gives it. */
export function resourceCellValues(row: ResourceRow, column: ResourceColumnId, text: ResourceText): string[] {
  if (column === 'name') return [row.name];
  if (column === 'enabled') return [text.access(row.enabled ? 'enabled' : 'disabled')];
  if (column === 'read') return [text.yesNo(row.readable)];
  if (column === 'edit') return [text.yesNo(row.editable)];
  return [text.availability(row.available)];
}

/** What the search bar reads of a row: its name, description, access and availability. */
export function resourceSearchTexts(row: ResourceRow, text: ResourceText): string[] {
  return [row.name, row.description, text.access(row.access), text.availability(row.available)];
}

/** The export's columns, headed by `label`. */
export function resourceExportHeaders(kind: ResourceKind, label: (heading: ResourceHeading) => string): string[] {
  const headings: ResourceHeading[] =
    kind === 'ontologies'
      ? ['ontology', 'id', 'description', 'enabled', 'availability']
      : ['namedGraph', 'id', 'description', 'read', 'edit', 'availability'];
  return headings.map(label);
}

export function resourceExportRow(kind: ResourceKind, row: ResourceRow, text: ResourceText): string[] {
  const access = kind === 'ontologies' ? [text.yesNo(row.enabled)] : [text.yesNo(row.readable), text.yesNo(row.editable)];
  return [row.name, row.id, row.description, ...access, text.availability(row.available)];
}

/** What a graph is given: to read, to read and edit, or nothing. Its name is
 *  `settings.workspace.shared.resourceAccess.graphLevels.<level>`. */
export type GraphLevel = 'read' | 'edit' | 'none';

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
