'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { useFormatter, useTranslations } from 'next-intl';
import { parseDate } from '@/i18n/format';
import {
  ChevronDown,
  ChevronUp,
  Download,
  ExternalLink,
  Filter,
  FolderKanban,
  Pencil,
  Plus,
  SlidersHorizontal,
} from 'lucide-react';
import { getApiUrl } from '@/lib/config';
import { authFetch } from '@/stores/auth';
import { readOrganization } from '@/lib/organization-resource';
import { useOrganizationStore } from '@/stores/organization';
import { useWorkspaceStore } from '@/stores/workspace';
import { getWorkspaceHomePath } from '@/lib/feature-access';
import { Ltr } from '@/components/ui/ltr';
import { Checkbox } from '@/components/ui/checkbox';
import { ColumnFilterPopover, filterAnchor, type FilterAnchor } from '@/components/ui/column-filter-popover';
import { isBlank, type ColumnFilterState } from '@/lib/graph-query/filters';
import type { FacetBucket } from '@/lib/graph-query/types';
import { matchesSearch } from '@/app/settings/lib/search';
import { OTHERS_GROUP } from '@/lib/workspace-picker';
import { OrgSettingsPageHeader } from '../components/org-settings-page-header';
import { rowMatchesColumnFilter } from '@/components/settings/users-table/users-table-filter';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import { isOrgAdminRole, orgSettingsSectionPath } from '../lib/nav';
import { featureLabel } from '@/lib/feature-labels';
import { useText } from '@/i18n/message';
import { BulkEditModal } from './bulk-edit-modal';
import { DefaultFeaturesDialog } from './default-features-dialog';
import '../components/org-settings-components.css';
import '../users/users.css';
import './workspaces.css';
import { SearchBox } from '@/components/ui/search-box';
import { LoadError } from '@/components/ui/notice';
import { listStatus } from '@/lib/list-status';

interface OrgWorkspace {
  id: string;
  name: string;
  slug: string;
  owner_id: string;
  organization_id: string;
  created_at: string;
  logo_url?: string | null;
  logo_emoji?: string | null;
  workspace_group?: string | null;
  organization_logo_url?: string | null;
  organization_logo_rectangle_url?: string | null;
  /** The features the workspace offers its people. */
  features?: string[];
}

type ColumnId = 'workspace' | 'group' | 'owner' | 'members' | 'features' | 'created';
type SortDir = 'asc' | 'desc';

/** The table's columns, each named by `settings.organization.workspaces.columns.<id>`. */
const COLUMNS: { id: ColumnId; filterable: boolean }[] = [
  { id: 'workspace', filterable: true },
  { id: 'group', filterable: true },
  { id: 'owner', filterable: true },
  { id: 'members', filterable: false },
  { id: 'features', filterable: true },
  { id: 'created', filterable: false },
];

function groupOf(workspace: OrgWorkspace): string {
  return workspace.workspace_group?.trim() || OTHERS_GROUP;
}

function assetUrl(url?: string | null): string {
  if (!url) return '';
  return url.startsWith('/') ? `${getApiUrl()}${url}` : url;
}

/** Feature chips shown in a row; the rest collapses into "+N" (all in the tooltip). */
const FEATURES_SHOWN = 3;

/** Workspace logo, else the org logo, else the emoji or initial (also when an image fails). */
function WorkspaceLogo({ workspace }: { workspace: OrgWorkspace }) {
  const candidates = [
    assetUrl(workspace.logo_url),
    assetUrl(workspace.organization_logo_url),
    assetUrl(workspace.organization_logo_rectangle_url),
  ].filter(Boolean);
  const [failed, setFailed] = useState(0);
  const src = candidates[failed];
  if (src) {
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img
        src={src}
        alt=""
        className="org-settings-users-avatar-image org-workspaces-logo"
        onError={() => setFailed((count) => count + 1)}
      />
    );
  }
  return (
    <div className="org-settings-users-avatar org-workspaces-logo">
      {workspace.logo_emoji || workspace.name.charAt(0).toUpperCase()}
    </div>
  );
}

function countFacets(values: string[]): FacetBucket[] {
  const counts = new Map<string, number>();
  for (const value of values) counts.set(value, (counts.get(value) || 0) + 1);
  return [...counts.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([value, count]) => ({ value, count }));
}

/**
 * Organization Settings > Workspaces: every workspace of the organization in a
 * table (search, sort, filters, export), like Organization Settings > Users.
 * Click a row to open the workspace's settings. Admins can select rows to
 * bulk edit their group, and choose the features a new workspace starts with. Who uses which module or feature in a workspace is
 * decided by policies, on Roles & permissions.
 */
export default function OrganizationWorkspacesPage() {
  const params = useParams();
  const router = useRouter();
  // Opens a workspace as the sidebar's switcher does: made current first, so the page does not
  // render a frame (or stay) on the workspace left; one not yet in the caller's list is read anew.
  const openWorkspace = useCallback(
    async (workspaceId: string, path: string) => {
      const store = useWorkspaceStore.getState();
      if (!store.workspaces.some((w) => w.id === workspaceId)) await store.fetchWorkspaces();
      useWorkspaceStore.getState().setCurrentWorkspace(workspaceId);
      router.push(path);
    },
    [router]
  );
  const orgId = params.orgId as string;
  const t = useTranslations('settings.organization.workspaces');
  const tc = useTranslations('common');
  const text = useText();
  const featuresOf = useCallback(
    (workspace: OrgWorkspace): string[] => (workspace.features ?? []).map((feature) => text(featureLabel(feature))),
    [text]
  );
  const format = useFormatter();
  const { fetchMembers, membersCache } = useOrganizationStore();

  const [workspaces, setWorkspaces] = useState<OrgWorkspace[]>([]);
  const [memberCounts, setMemberCounts] = useState<Record<string, number> | null>(null);
  const [viewerRole, setViewerRole] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [search, setSearch] = useState('');
  const [sortKey, setSortKey] = useState<ColumnId>('workspace');
  const [sortDir, setSortDir] = useState<SortDir>('asc');
  const [columnFilters, setColumnFilters] = useState<Partial<Record<ColumnId, ColumnFilterState>>>(
    {}
  );
  const [openFilter, setOpenFilter] = useState<({ id: ColumnId } & FilterAnchor) | null>(
    null
  );
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulkOpen, setBulkOpen] = useState(false);
  const [defaultsOpen, setDefaultsOpen] = useState(false);
  // Try again after a failed read: the effect below reads again.
  const [retry, setRetry] = useState(0);
  const canManage = isOrgAdminRole(viewerRole);

  useEffect(() => {
    if (!orgId) return;
    let cancelled = false;
    setLoading(true);
    setLoadError('');
    (async () => {
      try {
        const [wsRes, orgRes] = await Promise.all([
          authFetch(`/api/organizations/${orgId}/workspaces`),
          readOrganization(orgId),
        ]);
        if (cancelled) return;
        if (!wsRes.ok) {
          setLoadError(t('loadFailedStatus', { status: wsRes.status }));
          return;
        }
        setWorkspaces(await wsRes.json());
        const role = orgRes.ok ? ((await orgRes.json()).current_user_role ?? null) : null;
        setViewerRole(role);
        // The table shows once the workspaces are read; members' counts follow ("—" until then).
        setLoading(false);
        if (isOrgAdminRole(role)) {
          void fetchMembers(orgId);
          // The list is read and shown: a failed member count leaves its column at "—" (#2064).
          try {
            const membersRes = await authFetch(`/api/organizations/${orgId}/member-workspaces`);
            if (membersRes.ok && !cancelled) {
              const data: { memberships: { workspace_id: string }[] } = await membersRes.json();
              const counts: Record<string, number> = {};
              for (const row of data.memberships) {
                counts[row.workspace_id] = (counts[row.workspace_id] || 0) + 1;
              }
              setMemberCounts(counts);
            }
          } catch {
            // Counts stay unknown.
          }
        }
      } catch {
        if (!cancelled) setLoadError(t('loadFailed'));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [orgId, fetchMembers, retry, t]);
  // Never "No workspaces yet" while reading or after a failed read, nor a count before the list (#2064).
  const status = listStatus({ loading, error: loadError, count: workspaces.length });

  const ownerNames = useMemo(() => {
    const names: Record<string, string> = {};
    for (const member of membersCache[orgId] || []) {
      names[member.userId] = member.name || member.email || member.userId;
    }
    return names;
  }, [membersCache, orgId]);

  const ownerName = useCallback(
    (workspace: OrgWorkspace) => ownerNames[workspace.owner_id] || '—',
    [ownerNames]
  );

  const cellValues = useCallback(
    (workspace: OrgWorkspace, columnId: ColumnId): string[] => {
      if (columnId === 'workspace') return [workspace.name, workspace.slug];
      if (columnId === 'group') return [groupOf(workspace)];
      if (columnId === 'features') {
        const features = featuresOf(workspace);
        return features.length ? features : [tc('none')];
      }
      if (columnId === 'owner') return [ownerName(workspace)];
      if (columnId === 'members') {
        return [memberCounts ? String(memberCounts[workspace.id] || 0) : '—'];
      }
      const created = parseDate(workspace.created_at);
      return [created ? format.dateTime(created, { year: 'numeric', month: 'numeric', day: 'numeric' }) : ''];
    },
    [ownerName, memberCounts, tc, format, featuresOf]
  );

  const visibleWorkspaces = useMemo(() => {
    const rows = workspaces.filter(
      (workspace) =>
        matchesSearch(
          COLUMNS.flatMap((column) => cellValues(workspace, column.id)),
          search
        ) &&
        COLUMNS.every((column) =>
          rowMatchesColumnFilter(cellValues(workspace, column.id), columnFilters[column.id])
        )
    );
    rows.sort((a, b) => {
      let cmp = 0;
      if (sortKey === 'workspace') cmp = a.name.localeCompare(b.name);
      else if (sortKey === 'group') {
        // Others last, whichever the direction of the other groups.
        const ga = groupOf(a);
        const gb = groupOf(b);
        if (ga === OTHERS_GROUP || gb === OTHERS_GROUP) {
          if (ga !== gb) return ga === OTHERS_GROUP ? 1 : -1;
        }
        cmp = ga.localeCompare(gb) || a.name.localeCompare(b.name);
      }
      else if (sortKey === 'features')
        cmp = featuresOf(a).length - featuresOf(b).length || a.name.localeCompare(b.name);
      else if (sortKey === 'owner') cmp = ownerName(a).localeCompare(ownerName(b));
      else if (sortKey === 'members')
        cmp = (memberCounts?.[a.id] || 0) - (memberCounts?.[b.id] || 0);
      else cmp = a.created_at.localeCompare(b.created_at);
      return sortDir === 'asc' ? cmp : -cmp;
    });
    return rows;
  }, [workspaces, search, columnFilters, cellValues, sortKey, sortDir, ownerName, memberCounts, featuresOf]);

  const loadFacets = useCallback(
    async (columnId: string, query: string): Promise<FacetBucket[]> => {
      const needle = query.trim().toLowerCase();
      // Every value counts (a workspace has several features).
      const values = workspaces.flatMap((workspace) => cellValues(workspace, columnId as ColumnId));
      return countFacets(values).filter((bucket) => bucket.value.toLowerCase().includes(needle));
    },
    [workspaces, cellValues]
  );

  const toggleSort = (columnId: ColumnId) => {
    if (sortKey === columnId) {
      setSortDir((current) => (current === 'asc' ? 'desc' : 'asc'));
      return;
    }
    setSortKey(columnId);
    setSortDir(columnId === 'members' || columnId === 'created' ? 'desc' : 'asc');
  };

  const clearFilter = (columnId: ColumnId) =>
    setColumnFilters((current) => {
      const next = { ...current };
      delete next[columnId];
      return next;
    });

  const hasActiveFilters = COLUMNS.some((column) => !isBlank(columnFilters[column.id]));

  const exportVisible = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(
      [
        tc('name'),
        t('export.slug'),
        tc('group'),
        tc('owner'),
        tc('members'),
        tc('features'),
        tc('created'),
      ],
      visibleWorkspaces.map((workspace) => [
        workspace.name,
        workspace.slug,
        groupOf(workspace),
        ownerName(workspace),
        cellValues(workspace, 'members')[0],
        featuresOf(workspace).join(', '),
        cellValues(workspace, 'created')[0],
      ]),
      format,
      `workspaces_${date}`,
      tc('workspaces')
    );
  };

  const createHref = `${orgSettingsSectionPath(orgId, 'workspaces')}/new`;

  // Selection is of visible rows: filtering hides a row, so it leaves the selection.
  const visibleIds = useMemo(() => visibleWorkspaces.map((w) => w.id), [visibleWorkspaces]);
  const selectedVisible = visibleIds.filter((id) => selected.has(id));
  const allSelected = visibleIds.length > 0 && selectedVisible.length === visibleIds.length;
  const someSelected = selectedVisible.length > 0 && !allSelected;

  const toggleAll = () =>
    setSelected(allSelected ? new Set() : new Set(visibleIds));

  const toggleOne = (workspaceId: string, checked: boolean) =>
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(workspaceId);
      else next.delete(workspaceId);
      return next;
    });

  const mergeWorkspaces = (updated: OrgWorkspace[]) => {
    const byId = new Map(updated.map((workspace) => [workspace.id, workspace]));
    setWorkspaces((current) => current.map((workspace) => byId.get(workspace.id) ?? workspace));
  };

  const existingGroups = useMemo(
    () =>
      [...new Set(workspaces.map((w) => w.workspace_group?.trim()).filter(Boolean) as string[])].sort(
        (a, b) => a.localeCompare(b)
      ),
    [workspaces]
  );

  const applyBulkEdit = async (_property: 'workspace_group', value: string) => {
    const res = await authFetch(`/api/organizations/${orgId}/workspaces/bulk-update`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ workspace_ids: selectedVisible, workspace_group: value }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => null);
      throw new Error(typeof data?.detail === 'string' ? data.detail : t('bulkFailed', { status: res.status }));
    }
    const data: { workspaces: OrgWorkspace[] } = await res.json();
    mergeWorkspaces(data.workspaces);
    setSelected(new Set());
    setBulkOpen(false);
  };

  return (
    <div className="org-settings-users-page">
      <div className="org-settings-users-main">
        <OrgSettingsPageHeader
          title={tc('workspaces')}
          badge={status === 'ready' || status === 'empty' ? t('badge', { count: workspaces.length }) : undefined}
          subtitle={t('subtitle')}
          actions={
            <>
              {/* Bulk edit: only shown once rows are selected with the checkboxes. */}
              {canManage && selectedVisible.length > 0 && (
                <button
                  type="button"
                  className="org-settings-users-secondary-button"
                  onClick={() => setBulkOpen(true)}
                >
                  <Pencil size={16} />
                  {t('edit', { count: selectedVisible.length })}
                </button>
              )}
              {/* Gives its place to the bulk edit; its icon alone where the header is short of room. */}
              {canManage && selectedVisible.length === 0 && (
                <button
                  type="button"
                  className="org-settings-users-secondary-button"
                  onClick={() => setDefaultsOpen(true)}
                  title={t('defaultFeatures.title')}
                >
                  <SlidersHorizontal size={16} />
                  <span className="max-xl:sr-only">{t('defaultFeatures.title')}</span>
                </button>
              )}
              <DropdownMenu.Root>
                <DropdownMenu.Trigger asChild>
                  <button
                    type="button"
                    className="org-settings-users-secondary-button"
                    disabled={visibleWorkspaces.length === 0}
                  >
                    <Download size={16} />
                    {tc('export')}
                    <ChevronDown size={14} />
                  </button>
                </DropdownMenu.Trigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.Content
                    align="end"
                    sideOffset={4}
                    className="org-settings-users-export-menu"
                  >
                    <DropdownMenu.Item
                      className="org-settings-users-export-item"
                      onSelect={() => exportVisible('csv')}
                    >
                      CSV
                    </DropdownMenu.Item>
                    <DropdownMenu.Item
                      className="org-settings-users-export-item"
                      onSelect={() => exportVisible('xlsx')}
                    >
                      {t('export.excel')}
                    </DropdownMenu.Item>
                  </DropdownMenu.Content>
                </DropdownMenu.Portal>
              </DropdownMenu.Root>
              <button
                type="button"
                className="org-settings-primary-button"
                onClick={() => router.push(createHref)}
                disabled={!canManage}
                title={
                  canManage ? undefined : t('createForbidden')
                }
              >
                <Plus size={16} />
                {t('create')}
              </button>
            </>
          }
        />

        {status === 'error' && <LoadError onRetry={() => setRetry((n) => n + 1)}>{loadError}</LoadError>}

        <SearchBox
          value={search}
          onChange={setSearch}
          placeholder={t('searchPlaceholder')}
          label={t('searchLabel')}
        />

        {(hasActiveFilters || search.trim()) && (
          <p className="org-settings-users-filter-meta">
            {t('filtered', { shown: visibleWorkspaces.length, count: workspaces.length })}
            <button
              type="button"
              className="org-settings-users-filter-clear"
              onClick={() => {
                setSearch('');
                setColumnFilters({});
              }}
            >
              {tc('clearSearchAndFilters')}
            </button>
          </p>
        )}

        <div className="org-settings-users-table-wrap">
          {status === 'error' ? null : status === 'loading' ? (
            <div className="org-settings-loading">{t('loading')}</div>
          ) : status === 'empty' ? (
            <div className="org-settings-empty">
              <div className="org-settings-empty-icon">
                <FolderKanban size={24} />
              </div>
              <p className="org-settings-empty-title">{t('emptyTitle')}</p>
              <p className="org-settings-empty-body">
                {t('emptyBody')}
              </p>
            </div>
          ) : (
            <table className="org-settings-users-table">
              <thead>
                <tr>
                  {canManage && (
                    <th className="org-workspaces-select">
                      <Checkbox
                        checked={allSelected}
                        ref={(element) => {
                          if (element) element.indeterminate = someSelected;
                        }}
                        onCheckedChange={toggleAll}
                        disabled={visibleIds.length === 0}
                        aria-label={allSelected ? t('deselectAll') : tc('selectAll')}
                        title={allSelected ? t('deselectAll') : tc('selectAll')}
                      />
                    </th>
                  )}
                  {COLUMNS.map((column) => {
                    const sorted = sortKey === column.id;
                    const active = !isBlank(columnFilters[column.id]);
                    return (
                      <th key={column.id}>
                        <div className="org-settings-users-th">
                          <button
                            type="button"
                            className="org-settings-users-sort"
                            onClick={() => toggleSort(column.id)}
                            title={tc('sort')}
                          >
                            <span>{t(`columns.${column.id}`)}</span>
                            {sorted && sortDir === 'asc' && <ChevronUp size={12} />}
                            {sorted && sortDir === 'desc' && <ChevronDown size={12} />}
                          </button>
                          {column.filterable && (
                            <button
                              type="button"
                              className={`org-settings-users-filter${active ? ' is-active' : ''}`}
                              data-filter-trigger=""
                              title={tc('filter')}
                              onClick={(event) => {
                                if (openFilter?.id === column.id) {
                                  setOpenFilter(null);
                                  return;
                                }
                                setOpenFilter({ id: column.id, ...filterAnchor(event.currentTarget) });
                              }}
                            >
                              <Filter size={11} />
                            </button>
                          )}
                        </div>
                        {openFilter?.id === column.id && (
                          <ColumnFilterPopover
                            columnId={column.id}
                            label={t(`columns.${column.id}`)}
                            datatype="string"
                            facetable
                            anchor={openFilter}
                            state={columnFilters[column.id]}
                            onChange={(next) =>
                              setColumnFilters((current) => ({ ...current, [column.id]: next }))
                            }
                            onClear={() => clearFilter(column.id)}
                            loadFacets={loadFacets}
                            onClose={() => setOpenFilter(null)}
                          />
                        )}
                      </th>
                    );
                  })}
                  <th aria-label={tc('actions')} />
                </tr>
              </thead>
              <tbody>
                {visibleWorkspaces.length === 0 && (
                  <tr>
                    <td
                      colSpan={COLUMNS.length + (canManage ? 2 : 1)}
                      className="org-settings-users-no-match"
                    >
                      {t('noMatch')}
                    </td>
                  </tr>
                )}
                {visibleWorkspaces.map((workspace) => {
                  const features = featuresOf(workspace);
                  const homePath = getWorkspaceHomePath(workspace.id);
                  const prefetchHome = () => router.prefetch(homePath);
                  return (
                    <tr
                      key={workspace.id}
                      className={`org-settings-users-row-link${
                        selected.has(workspace.id) ? ' org-workspaces-row-selected' : ''
                      }`}
                      onClick={(event) => {
                        if ((event.target as HTMLElement).closest('a, button, input, label')) return;
                        void openWorkspace(workspace.id, `/workspace/${workspace.id}/settings`);
                      }}
                    >
                      {canManage && (
                        <td className="org-workspaces-select">
                          <Checkbox
                            checked={selected.has(workspace.id)}
                            onCheckedChange={(checked) => toggleOne(workspace.id, checked)}
                            aria-label={tc('selectNamed', { name: workspace.name })}
                          />
                        </td>
                      )}
                      <td>
                        <div className="org-settings-users-row-start">
                          <WorkspaceLogo workspace={workspace} />
                          <div className="org-settings-users-identity">
                            <p className="org-settings-users-name">{workspace.name}</p>
                            <p className="org-settings-users-email"><Ltr>/{workspace.slug}</Ltr></p>
                          </div>
                        </div>
                      </td>
                      <td>
                        <span
                          className={
                            groupOf(workspace) === OTHERS_GROUP
                              ? 'org-settings-users-email'
                              : undefined
                          }
                        >
                          {groupOf(workspace)}
                        </span>
                      </td>
                      <td>{ownerName(workspace)}</td>
                      <td>{cellValues(workspace, 'members')[0]}</td>
                      <td>
                        <span
                          className="org-workspaces-features"
                          title={features.join(', ') || t('noFeatures')}
                        >
                          {features.length ? (
                            <>
                              {features.slice(0, FEATURES_SHOWN).map((feature) => (
                                <span key={feature} className="org-workspaces-feature">
                                  {feature}
                                </span>
                              ))}
                              {features.length > FEATURES_SHOWN && (
                                <span className="org-workspaces-feature org-workspaces-feature-more">
                                  <Ltr>+{features.length - FEATURES_SHOWN}</Ltr>
                                </span>
                              )}
                            </>
                          ) : (
                            <span className="org-settings-users-email">{tc('none')}</span>
                          )}
                        </span>
                      </td>
                      <td>
                        <span className="org-settings-users-email">
                          {cellValues(workspace, 'created')[0]}
                        </span>
                      </td>
                      <td>
                        <div className="org-workspaces-actions">
                          {/* On intent only (#2066): a long table must not warm every workspace it lists. */}
                          <Link
                            href={homePath}
                            prefetch={false}
                            onMouseEnter={prefetchHome}
                            onFocus={prefetchHome}
                            onTouchStart={prefetchHome}
                            className="org-settings-users-secondary-button org-workspaces-open"
                            data-action="open"
                            onClick={(event) => {
                              // A new tab (Cmd/Ctrl/Shift, middle click) reads the workspace from its URL.
                              if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
                              event.preventDefault();
                              void openWorkspace(workspace.id, homePath);
                            }}
                          >
                            <ExternalLink size={14} />
                            {tc('open')}
                          </Link>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        <p className="org-settings-footnote">
          {t('footnote')}
        </p>

        <BulkEditModal
          open={bulkOpen}
          count={selectedVisible.length}
          groups={existingGroups}
          onClose={() => setBulkOpen(false)}
          onApply={applyBulkEdit}
        />
        {defaultsOpen && <DefaultFeaturesDialog orgId={orgId} onClose={() => setDefaultsOpen(false)} />}
      </div>
    </div>
  );
}
