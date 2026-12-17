/**
 * The "Access" section of a create form (a graph; an ontology next), its pure part: who a new
 * resource may be given to, and the targets picked. The server offers the choices
 * (`GET /api/workspaces/{id}/resource-access/{kind}/targets`) and decides each target again
 * when the resource is made: this model only keeps the form's draft within what it offered.
 */

/** What a target is given: to read, or to read and edit. */
export type AccessLevel = 'read' | 'write';
export type AccessTargetKind = 'workspace' | 'organization';

/** One target picked, as the create routes take it (`access: [...]`). */
export type AccessTarget = { kind: AccessTargetKind; id: string; access: AccessLevel };

/** A workspace or an organization the form names. */
export type AccessOption = { id: string; name: string; detail?: string };

/** What the caller may give a new resource to, in the workspace it is made in. */
export type AccessOptions = {
  /** The creating workspace: always included, never removed. */
  workspace: AccessOption;
  /** The other workspaces the caller administers (they may give access there). */
  workspaces: AccessOption[];
  /** The organization, when the caller is one of its admins; null otherwise. */
  organization: AccessOption | null;
};

/** The levels offered to each kind of target (a resource kind may give the organization
 *  read access only, as graphs do). The first is the one a target gets when ticked. */
export type AccessLevels = Record<AccessTargetKind, readonly AccessLevel[]>;

export const DEFAULT_LEVELS: AccessLevels = { workspace: ['read', 'write'], organization: ['read'] };

export const ACCESS_LEVEL_LABELS: Record<AccessLevel, string> = {
  read: 'Read',
  write: 'Read and edit',
};

type ApiTargets = {
  workspace?: { id?: string; name?: string } | null;
  workspaces?: { id?: string; name?: string; organization_name?: string | null }[] | null;
  organization?: { id?: string; name?: string } | null;
};

/** The targets answer of the API as the picker's options. */
export function accessOptionsOf(payload: unknown, workspaceId: string): AccessOptions {
  const data = (payload ?? {}) as ApiTargets;
  const own = data.workspace;
  return {
    workspace: { id: own?.id || workspaceId, name: own?.name || workspaceId },
    workspaces: (data.workspaces ?? [])
      .filter((w): w is { id: string; name?: string; organization_name?: string | null } => !!w?.id)
      .filter((w) => w.id !== workspaceId)
      .map((w) => ({ id: w.id, name: w.name || w.id, detail: w.organization_name || undefined })),
    organization: data.organization?.id
      ? { id: data.organization.id, name: data.organization.name || data.organization.id }
      : null,
  };
}

/** The level picked for a target, or null when it is not picked. */
export function accessOf(value: readonly AccessTarget[], kind: AccessTargetKind, id: string): AccessLevel | null {
  return value.find((t) => t.kind === kind && t.id === id)?.access ?? null;
}

/** `value` with the target given `access` (null: taken out). Order kept, one entry per target. */
export function withAccess(
  value: readonly AccessTarget[],
  kind: AccessTargetKind,
  id: string,
  access: AccessLevel | null,
): AccessTarget[] {
  const same = (t: AccessTarget) => t.kind === kind && t.id === id;
  if (access === null) return value.filter((t) => !same(t));
  if (!value.some(same)) return [...value, { kind, id, access }];
  return value.map((t) => (same(t) ? { kind, id, access } : t));
}

/** The targets of `value` the options still offer, each at a level offered: what is sent.
 *  The creating workspace is never one (it holds the resource). */
export function offeredTargets(
  value: readonly AccessTarget[],
  options: AccessOptions | null,
  levels: AccessLevels = DEFAULT_LEVELS,
): AccessTarget[] {
  if (!options) return [];
  const workspaces = new Set(options.workspaces.map((w) => w.id));
  return value.filter((t) => {
    if (!levels[t.kind].includes(t.access)) return false;
    if (t.kind === 'organization') return options.organization?.id === t.id;
    return t.id !== options.workspace.id && workspaces.has(t.id);
  });
}
