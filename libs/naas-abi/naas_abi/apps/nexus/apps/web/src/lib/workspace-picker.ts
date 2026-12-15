export type NamedWorkspace = {
  id: string;
  name: string;
  /** Workspace group (Settings → General); empty means "Others". */
  group?: string | null;
  /** The organization it belongs to; none for a personal workspace. */
  organizationId?: string | null;
  organizationName?: string | null;
};

export const OTHERS_GROUP = 'Others';
/** Heading of the workspaces that belong to no organization. */
export const PERSONAL_ORGANIZATION = 'Personal';

export function filterWorkspaces<T extends NamedWorkspace>(
  workspaces: readonly T[],
  query: string,
): T[] {
  const q = query.trim().toLowerCase();
  if (!q) return [...workspaces];
  return workspaces.filter(
    (w) =>
      w.name.toLowerCase().includes(q)
      || (w.group ?? '').toLowerCase().includes(q)
      || (w.organizationName ?? '').toLowerCase().includes(q)
  );
}

/** One alphabetical catalog. Current is highlighted in the UI; it does not change order. */
export function listWorkspaces<T extends NamedWorkspace>(
  workspaces: readonly T[],
  query: string,
): T[] {
  return filterWorkspaces(workspaces, query).sort((a, b) => a.name.localeCompare(b.name));
}

export interface WorkspaceGroup<T> {
  group: string;
  workspaces: T[];
}

/**
 * Workspaces by group: named groups alphabetically, then "Others" (no group).
 * Each group keeps the alphabetical order of ``listWorkspaces``.
 */
export function groupWorkspaces<T extends NamedWorkspace>(
  workspaces: readonly T[],
): WorkspaceGroup<T>[] {
  const byGroup = new Map<string, T[]>();
  for (const workspace of workspaces) {
    const group = workspace.group?.trim() || OTHERS_GROUP;
    byGroup.set(group, [...(byGroup.get(group) ?? []), workspace]);
  }
  return [...byGroup.entries()]
    .sort(([a], [b]) =>
      a === OTHERS_GROUP ? 1 : b === OTHERS_GROUP ? -1 : a.localeCompare(b)
    )
    .map(([group, items]) => ({ group, workspaces: items }));
}

export interface OrganizationSection<T> {
  /** The organization's id; null for the workspaces in none ("Personal"). */
  organizationId: string | null;
  /** Its name, or ``PERSONAL_ORGANIZATION``. */
  name: string;
  /** Its workspaces, by workspace group (``groupWorkspaces``). */
  groups: WorkspaceGroup<T>[];
}

/**
 * Whether the list needs organization headings: only when the user's workspaces
 * belong to more than one organization (personal workspaces counting as one).
 * Decided on every workspace, not a search's matches, so headings do not come
 * and go while typing.
 */
export function spansOrganizations(workspaces: readonly NamedWorkspace[]): boolean {
  return new Set(workspaces.map((w) => w.organizationId || null)).size > 1;
}

/**
 * Workspaces by organization, then by workspace group: two organizations' groups of
 * the same name stay apart. The current workspace's organization comes first, the
 * others alphabetically, then "Personal" (no organization). Each organization's
 * workspaces keep the order of ``listWorkspaces``.
 */
export function groupByOrganization<T extends NamedWorkspace>(
  workspaces: readonly T[],
  currentOrganizationId?: string | null,
): OrganizationSection<T>[] {
  const byOrganization = new Map<string | null, T[]>();
  for (const workspace of workspaces) {
    const key = workspace.organizationId || null;
    byOrganization.set(key, [...(byOrganization.get(key) ?? []), workspace]);
  }
  const current = currentOrganizationId || null;
  const rank = (id: string | null) => (id === null ? 2 : id === current ? 0 : 1);
  return [...byOrganization.entries()]
    .map(([organizationId, items]) => ({
      organizationId,
      name:
        organizationId === null
          ? PERSONAL_ORGANIZATION
          : items.find((w) => w.organizationName?.trim())?.organizationName?.trim()
            || organizationId,
      groups: groupWorkspaces(items),
    }))
    .sort(
      (a, b) =>
        rank(a.organizationId) - rank(b.organizationId)
        || a.name.localeCompare(b.name)
        || (a.organizationId ?? '').localeCompare(b.organizationId ?? '')
    );
}

/** The key a folded organization is remembered by, for the workspaces in none ("Personal"). */
export const PERSONAL_ORGANIZATION_KEY = 'personal';

/** The key an organization's fold is remembered by: its id, or ``PERSONAL_ORGANIZATION_KEY``. */
export function organizationKey(section: Pick<OrganizationSection<unknown>, 'organizationId'>): string {
  return section.organizationId ?? PERSONAL_ORGANIZATION_KEY;
}

export interface OrganizationView<T> {
  /** Whether its workspaces show (the heading's ``aria-expanded``). */
  open: boolean;
  /** The groups it shows. */
  groups: WorkspaceGroup<T>[];
}

/**
 * What an organization shows in the list. Open unless folded (``organizationKey`` in
 * ``collapsedOrganizations``), new organizations too; a search opens every organization
 * it finds workspaces in. A folded organization shows none of its workspaces but the
 * current one, alone (an "Others" group, which lists without a subheading).
 */
export function organizationView<T extends NamedWorkspace>(
  section: OrganizationSection<T>,
  collapsedOrganizations: readonly string[],
  { searching, currentWorkspaceId }: { searching: boolean; currentWorkspaceId: string | null },
): OrganizationView<T> {
  if (searching || !collapsedOrganizations.includes(organizationKey(section))) {
    return { open: true, groups: section.groups };
  }
  const current = section.groups
    .flatMap((group) => group.workspaces)
    .find((workspace) => workspace.id === currentWorkspaceId);
  return { open: false, groups: current ? [{ group: OTHERS_GROUP, workspaces: [current] }] : [] };
}

export function pushRecentWorkspaceId(
  recentIds: readonly string[],
  previousId: string | null,
  nextId: string,
  limit = 8,
): string[] {
  const next = recentIds.filter((id) => id !== nextId && id !== previousId);
  if (previousId && previousId !== nextId) next.unshift(previousId);
  return next.slice(0, limit);
}
