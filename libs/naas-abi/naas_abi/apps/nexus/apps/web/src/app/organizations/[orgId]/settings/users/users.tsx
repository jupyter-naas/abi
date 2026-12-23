'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useParams, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import {
  Plus,
  UserCircle,
  AlertCircle,
  Trash2,
  X,
  Filter,
  ChevronUp,
  ChevronDown,
  Search,
  Pencil,
  Mail,
} from 'lucide-react';
import { getApiUrl } from '@/lib/config';
import { startPanelDelta } from '@/i18n/bidi';
import { useText } from '@/i18n/message';
import { authFetch, useAuthStore } from '@/stores/auth';
import { useOrganizationStore, type OrganizationMember } from '@/stores/organization';
import { RoleChips } from '@/components/people/role-chips';
import { InvitedBadge, ResendButton } from '@/components/people/member-status';
import { createPeopleApi } from '@/lib/people';
import {
  removableFromOrganization,
  removalConfirmation,
  workspacesBody,
} from './users-model';
import { OrgSettingsPageHeader } from '../components/org-settings-page-header';
import { isOrgAdminRole } from '../lib/nav';
import { readOrganization } from '@/lib/organization-resource';
import { Ltr } from '@/components/ui/ltr';
import { Checkbox } from '@/components/ui/checkbox';
import { useConfirm } from '@/components/ui/dialogs';
import { PendingInvitations } from '@/components/invitations/pending-invitations';
import { ColumnResizeHandle } from '@/components/ui/split-pane';
import { ColumnFilterPopover } from '@/components/ui/column-filter-popover';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { isBlank, type ColumnFilterState } from '@/lib/graph-query/filters';
import type { FacetBucket } from '@/lib/graph-query/types';
import { rowMatchesColumnFilter } from '@/components/settings/users-table/users-table-filter';
import { matchesSearch } from '@/app/settings/lib/search';
import {
  downloadTableExport,
  type UsersExportFormat,
} from '@/components/settings/users-table/users-table-export';
import { UsersExportMenu, UsersReloadButton } from '@/components/settings/users-table/users-table-actions';
import { TablePager, usePagedRows } from '@/components/settings/users-table/table-pager';
import {
  RolesLoadingNote,
  RolesPending,
  rolesBatchFrom,
  useProgressiveRoles,
} from '@/components/settings/users-table/use-progressive-roles';
import '../components/org-settings-components.css';
import './users.css';
import { SearchBox } from '@/components/ui/search-box';

const PANE_WIDTH_DEFAULT = 440;
const PANE_WIDTH_MIN = 320;
const PANE_WIDTH_MAX = 560;

type SortKey = 'user' | 'workspaces' | 'role';
type SortDir = 'asc' | 'desc';
type ColumnId = SortKey;

type OrgWorkspace = {
  id: string;
  name: string;
  slug: string;
  owner_id: string;
};

type WorkspaceMembership = {
  user_id: string;
  workspace_id: string;
  role: string;
};

const peopleApi = createPeopleApi();

/** `label` null: none (the page says "No workspaces"). */
function summarizeWorkspaces(names: string[], visible = 2) {
  if (names.length === 0) {
    return { label: null, extra: 0, count: 0 };
  }
  return {
    label: names.slice(0, visible).join(', '),
    extra: Math.max(0, names.length - visible),
    count: names.length,
  };
}


function memberPhotoUrl(avatar?: string) {
  if (!avatar) return '';
  return avatar.startsWith('/') ? `${getApiUrl()}${avatar}` : avatar;
}

function countFacets(values: string[]): FacetBucket[] {
  const counts = new Map<string, number>();
  for (const value of values) {
    counts.set(value, (counts.get(value) || 0) + 1);
  }
  return [...counts.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([value, count]) => ({ value, count }));
}

export default function OrgUsersPage() {
  const params = useParams();
  const router = useRouter();
  const orgId = params.orgId as string;
  const t = useTranslations('settings.organization.users');
  const tc = useTranslations('common');
  const text = useText();
  const authUser = useAuthStore((s) => s.user);
  const {
    fetchMembers,
    removeFromOrganization,
    membersCache,
    membersLoading,
  } = useOrganizationStore();

  // The list comes alone (`roles: false`); each one's Role follows, the page shown first.
  const listed = useMemo(() => membersCache[orgId] || [], [membersCache, orgId]);
  const fetchRoles = useMemo(
    () => rolesBatchFrom(`/api/organizations/${encodeURIComponent(orgId)}/members/roles`, authFetch),
    [orgId]
  );
  const [rolesGeneration, setRolesGeneration] = useState(0);
  const roles = useProgressiveRoles(
    useMemo(() => listed.map((m) => m.principalId ?? null), [listed]),
    fetchRoles,
    rolesGeneration
  );
  const members = useMemo(
    () => listed.map((m) => ({ ...m, roles: (m.principalId ? roles.found[m.principalId] : undefined) ?? [] })),
    [listed, roles.found]
  );
  const myMembership = members.find((m) => m.userId === authUser?.id);
  // Their role in the organization, as IAM gives it: a platform admin is its admin without
  // being one of its people (their platform role covers every organization).
  const [viewerRole, setViewerRole] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    void readOrganization(orgId)
      .then(async (response) => (response.ok ? ((await response.json()).current_user_role ?? null) : null))
      .then((role) => live && setViewerRole(role))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [orgId]);
  const canManage = !!myMembership?.orgAdmin || isOrgAdminRole(viewerRole);

  const [actionError, setActionError] = useState('');
  const [actionNotice, setActionNotice] = useState('');
  const { confirm: confirmAction, dialog: confirmDialog } = useConfirm();
  const [workspaces, setWorkspaces] = useState<OrgWorkspace[]>([]);
  const [memberships, setMemberships] = useState<WorkspaceMembership[]>([]);
  const [workspacesLoading, setWorkspacesLoading] = useState(false);
  const [openPickerUserId, setOpenPickerUserId] = useState<string | null>(null);
  const [draftWorkspaceIds, setDraftWorkspaceIds] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [reloading, setReloading] = useState(false);
  const [sheetQuery, setSheetQuery] = useState('');
  const [search, setSearch] = useState('');
  const [columnFilters, setColumnFilters] = useState<
    Partial<Record<ColumnId, ColumnFilterState>>
  >({});
  const [sortKey, setSortKey] = useState<SortKey>('user');
  const [sortDir, setSortDir] = useState<SortDir>('asc');
  const [openFilter, setOpenFilter] = useState<{
    id: ColumnId;
    left: number;
    top: number;
    right: number;
  } | null>(null);
  const isMobile = useIsMobile();
  const [paneHost, setPaneHost] = useState<HTMLElement | null>(null);
  const [paneWidth, setPaneWidth] = useState(PANE_WIDTH_DEFAULT);
  const [isDragging, setIsDragging] = useState(false);
  const dragStartX = useRef(0);
  const dragSign = useRef(-1);
  const dragStartWidth = useRef(0);
  const isDraggingRef = useRef(false);

  const membershipByUser = useMemo(() => {
    const map: Record<string, string[]> = {};
    for (const row of memberships) {
      if (!map[row.user_id]) map[row.user_id] = [];
      map[row.user_id].push(row.workspace_id);
    }
    return map;
  }, [memberships]);

  const workspaceById = useMemo(
    () => Object.fromEntries(workspaces.map((ws) => [ws.id, ws])),
    [workspaces]
  );

  const assignedNamesByUser = useMemo(() => {
    const map: Record<string, string[]> = {};
    for (const user of members) {
      const names = (membershipByUser[user.userId] || [])
        .map((workspaceId) => workspaceById[workspaceId]?.name || workspaceId)
        .sort((a, b) => a.localeCompare(b));
      map[user.userId] = names;
    }
    return map;
  }, [members, membershipByUser, workspaceById]);

  const sortedWorkspaces = useMemo(
    () => [...workspaces].sort((a, b) => a.name.localeCompare(b.name)),
    [workspaces]
  );

  const sheetWorkspaces = useMemo(() => {
    const query = sheetQuery.trim().toLowerCase();
    if (!query) return sortedWorkspaces;
    return sortedWorkspaces.filter((workspace) =>
      workspace.name.toLowerCase().includes(query)
    );
  }, [sortedWorkspaces, sheetQuery]);

  const pickerUser = members.find((user) => user.userId === openPickerUserId);

  const loadMemberWorkspaces = useCallback(async () => {
    if (!orgId) return;
    setWorkspacesLoading(true);
    try {
      const { authFetch } = await import('@/stores/auth');
      const response = await authFetch(
        `/api/organizations/${orgId}/member-workspaces`
      );
      if (!response.ok) {
        setActionError(t('loadMembershipsFailed'));
        return;
      }
      const data = await response.json();
      setWorkspaces(data.workspaces || []);
      setMemberships(data.memberships || []);
    } catch {
      setActionError(t('loadMembershipsFailed'));
    } finally {
      setWorkspacesLoading(false);
    }
  }, [orgId, t]);

  useEffect(() => {
    if (orgId) {
      void fetchMembers(orgId, { roles: false });
      void loadMemberWorkspaces();
    }
  }, [orgId, fetchMembers, loadMemberWorkspaces]);

  useEffect(() => {
    setPaneHost(document.querySelector<HTMLElement>('[data-org-settings-root]'));
  }, []);

  useEffect(() => {
    const onMove = (event: MouseEvent) => {
      if (!isDraggingRef.current) return;
      const delta = (event.clientX - dragStartX.current) * dragSign.current;
      setPaneWidth(
        Math.max(
          PANE_WIDTH_MIN,
          Math.min(PANE_WIDTH_MAX, Math.round(dragStartWidth.current + delta))
        )
      );
    };
    const onUp = () => {
      if (!isDraggingRef.current) return;
      isDraggingRef.current = false;
      setIsDragging(false);
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    return () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
    };
  }, []);

  const handlePaneDragStart = useCallback(
    (event: React.MouseEvent) => {
      event.preventDefault();
      isDraggingRef.current = true;
      setIsDragging(true);
      dragStartX.current = event.clientX;
      // The pane is at the end of the line: it grows as the pointer moves towards the start.
      dragSign.current = -startPanelDelta(1, event.currentTarget);
      dragStartWidth.current = paneWidth;
      document.body.style.cursor = 'col-resize';
      document.body.style.userSelect = 'none';
    },
    [paneWidth]
  );

  const closePane = useCallback(() => {
    setOpenPickerUserId(null);
    setDraftWorkspaceIds([]);
    setSheetQuery('');
  }, []);

  useEffect(() => {
    if (!openPickerUserId) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') closePane();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [openPickerUserId, closePane]);

  const putMemberWorkspaces = async (userId: string, workspaceIds: string[]) => {
    const { authFetch } = await import('@/stores/auth');
    const response = await authFetch(
      `/api/organizations/${orgId}/members/${userId}/workspaces`,
      {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        // Each workspace keeps "admin" where they have it; one added joins at their level.
        body: JSON.stringify(workspacesBody(workspaceIds, memberships, userId)),
      }
    );
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      // What the API says (D6), else ours.
      throw new Error(data.detail || t('updateWorkspacesFailed'));
    }
  };

  const openWorkspacePicker = (userId: string) => {
    if (!canManage) return;
    setSheetQuery('');
    setDraftWorkspaceIds([...(membershipByUser[userId] || [])]);
    setOpenPickerUserId(userId);
  };

  const handleRemove = async (user: OrganizationMember) => {
    if (!orgId || !canManage) return;
    const removal = removalConfirmation(user.name || user.email || t('thisUser'), assignedNamesByUser[user.userId] || []);
    if (
      !(await confirmAction({
        title: text(removal.title),
        description: text(removal.description),
        confirmLabel: text(removal.confirmLabel),
      }))
    ) {
      return;
    }
    setActionError('');
    setActionNotice('');
    try {
      // Every group of the organization; 409 for its last org admin, said as the API words it.
      await removeFromOrganization(orgId, user.userId);
      await Promise.all([fetchMembers(orgId, { roles: false }), loadMemberWorkspaces()]);
      setRolesGeneration((n) => n + 1);
    } catch (error: unknown) {
      setActionError(error instanceof Error && error.message ? error.message : t('removeFailed'));
    }
  };

  const toggleDraftWorkspace = (workspaceId: string) => {
    setDraftWorkspaceIds((current) =>
      current.includes(workspaceId)
        ? current.filter((id) => id !== workspaceId)
        : [...current, workspaceId]
    );
  };

  const saveWorkspaceAssignments = async (userId: string) => {
    if (!orgId || !canManage) return;
    const previous = new Set(membershipByUser[userId] || []);
    const next = new Set(draftWorkspaceIds);
    const removed = [...previous].filter((id) => !next.has(id));
    if (removed.length > 0) {
      const names = removed
        .map((id) => workspaceById[id]?.name || id)
        .join(', ');
      if (
        !(await confirmAction({
          title: t('removeFromWorkspaces', { count: removed.length, names }),
          confirmLabel: tc('remove'),
        }))
      ) {
        return;
      }
    }
    setSaving(true);
    setActionError('');
    try {
      await putMemberWorkspaces(userId, draftWorkspaceIds);
      await loadMemberWorkspaces();
      closePane();
    } catch (error: unknown) {
      setActionError(error instanceof Error && error.message ? error.message : t('updateWorkspacesFailed'));
    } finally {
      setSaving(false);
    }
  };

  const cellValues = useCallback(
    (userId: string, columnId: ColumnId): string[] => {
      const user = members.find((row) => row.userId === userId);
      if (!user) return [];
      if (columnId === 'user') {
        return [user.name || tc('unknown'), user.email || user.userId].filter(
          (value, index, all) => all.indexOf(value) === index
        );
      }
      if (columnId === 'role') {
        const names = [...new Set(user.roles.map((r) => r.name))];
        return names.length > 0 ? names : [tc('noRole')];
      }
      const names = assignedNamesByUser[user.userId] || [];
      return names.length > 0 ? names : [t('noWorkspaces')];
    },
    [members, assignedNamesByUser, t, tc]
  );

  const filteredMembers = useMemo(() => {
    return members.filter(
      (user) =>
        // Global search: every word must appear in a column or the member profile.
        matchesSearch(
          [
            ...(['user', 'workspaces', 'role'] as ColumnId[]).flatMap((columnId) =>
              cellValues(user.userId, columnId)
            ),
            user.organization ?? '',
            user.jobTitle ?? '',
            user.serviceLine ?? '',
            user.country ?? '',
            user.interest ?? '',
          ],
          search
        ) &&
        (['user', 'workspaces', 'role'] as ColumnId[]).every((columnId) =>
          rowMatchesColumnFilter(cellValues(user.userId, columnId), columnFilters[columnId])
        )
    );
  }, [members, search, columnFilters, cellValues]);

  const visibleMembers = useMemo(() => {
    const rows = [...filteredMembers];
    rows.sort((a, b) => {
      let cmp = 0;
      if (sortKey === 'user') {
        cmp = (a.name || a.email || '').localeCompare(b.name || b.email || '');
      } else if (sortKey === 'role') {
        cmp = a.roles.map((r) => r.name).join(' ').localeCompare(b.roles.map((r) => r.name).join(' '));
      } else {
        cmp =
          (assignedNamesByUser[a.userId]?.length || 0) -
          (assignedNamesByUser[b.userId]?.length || 0);
      }
      return sortDir === 'asc' ? cmp : -cmp;
    });
    return rows;
  }, [filteredMembers, sortKey, sortDir, assignedNamesByUser]);
  // A page of them; the search, the filters and the sort reach every row.
  const paged = usePagedRows(visibleMembers, JSON.stringify([search, columnFilters, sortKey, sortDir]));
  roles.show(paged.pageRows.map((m) => m.principalId ?? null));

  const loadFacets = useCallback(
    async (columnId: string, search: string): Promise<FacetBucket[]> => {
      const query = search.trim().toLowerCase();
      const values = members.flatMap((user) => cellValues(user.userId, columnId as ColumnId));
      return countFacets(values).filter((bucket) =>
        bucket.value.toLowerCase().includes(query)
      );
    },
    [members, cellValues]
  );

  const toggleSort = (columnId: ColumnId) => {
    if (sortKey === columnId) {
      setSortDir((current) => (current === 'asc' ? 'desc' : 'asc'));
      return;
    }
    setSortKey(columnId);
    setSortDir('asc');
  };

  const setFilter = (columnId: ColumnId, next: ColumnFilterState) => {
    setColumnFilters((current) => ({ ...current, [columnId]: next }));
  };

  const clearFilter = (columnId: ColumnId) => {
    setColumnFilters((current) => {
      const next = { ...current };
      delete next[columnId];
      return next;
    });
  };

  const columns: { id: ColumnId; label: string }[] = [
    { id: 'user', label: tc('user') },
    { id: 'workspaces', label: tc('workspaces') },
    { id: 'role', label: tc('role') },
  ];

  const hasActiveFilters = columns.some((column) => !isBlank(columnFilters[column.id]));

  // The table's columns: User (name, email), Workspaces, Role.
  const exportVisibleUsers = (format: UsersExportFormat) => {
    const rows = visibleMembers.map((user) => [
      user.name || tc('unknown'),
      user.email || user.userId,
      (assignedNamesByUser[user.userId] || []).join('; '),
      user.roles.map((r) => r.name).join('; '),
    ]);
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(
      [tc('name'), tc('email'), tc('workspaces'), tc('role')],
      rows,
      format,
      `users_${date}`,
      tc('users'),
    );
  };

  const reloadUsers = async () => {
    if (!orgId) return;
    setReloading(true);
    try {
      await Promise.all([fetchMembers(orgId, { roles: false }), loadMemberWorkspaces()]);
      setRolesGeneration((n) => n + 1);
    } finally {
      setReloading(false);
    }
  };

  return (
    <div className="org-settings-users-page">
      <div className="org-settings-users-main">
        <OrgSettingsPageHeader
          title={tc('users')}
          badge={t('badge', { count: members.length })}
          subtitle={t('subtitle')}
          actions={
            <>
              <UsersReloadButton onReload={() => void reloadUsers()} busy={reloading} />
              <UsersExportMenu
                onExport={exportVisibleUsers}
                disabled={visibleMembers.length === 0 || !roles.done}
                title={roles.done ? undefined : t('exportPending')}
              />
              {canManage ? (
                <button
                  type="button"
                  className="org-settings-primary-button"
                  onClick={() => router.push(`/organizations/${orgId}/settings/users/new`)}
                >
                  <Plus size={16} />
                  {t('create')}
                </button>
              ) : (
                <button
                  type="button"
                  className="org-settings-primary-button"
                  disabled
                  title={t('createForbidden')}
                >
                  <Plus size={16} />
                  {t('create')}
                </button>
              )}
            </>
          }
        />

        {actionError && (
          <div className="org-settings-users-alert" role="alert">
            <AlertCircle size={16} />
            <span>{actionError}</span>
          </div>
        )}

        {actionNotice && (
          <div className="org-settings-users-alert" role="status">
            <Mail size={16} />
            <span>{actionNotice}</span>
          </div>
        )}

        <SearchBox
          value={search}
          onChange={setSearch}
          placeholder={t('searchPlaceholder')}
          label={t('searchLabel')}
        />
        <RolesLoadingNote roles={roles} />

        {(hasActiveFilters || search.trim()) && (
          <p className="org-settings-users-filter-meta">
            {t('filtered', { shown: visibleMembers.length, count: members.length })}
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
          {membersLoading && members.length === 0 ? (
            <div className="org-settings-loading">{t('loading')}</div>
          ) : members.length === 0 ? (
            <div className="org-settings-empty">
              <div className="org-settings-empty-icon">
                <UserCircle size={24} />
              </div>
              <p className="org-settings-empty-title">{t('emptyTitle')}</p>
              <p className="org-settings-empty-body">
                {canManage ? t('emptyBodyAdmin') : t('emptyBody')}
              </p>
            </div>
          ) : (
            <table className="org-settings-users-table">
              <thead>
                <tr>
                  {columns.map((column) => {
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
                            <span>{column.label}</span>
                            {sorted && sortDir === 'asc' && <ChevronUp size={12} />}
                            {sorted && sortDir === 'desc' && <ChevronDown size={12} />}
                          </button>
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
                              const rect = event.currentTarget.getBoundingClientRect();
                              setOpenFilter({
                                id: column.id,
                                left: rect.left,
                                top: rect.bottom + 4,
                                right: rect.right,
                              });
                            }}
                          >
                            <Filter size={11} />
                          </button>
                        </div>
                        {openFilter?.id === column.id && (
                          <ColumnFilterPopover
                            columnId={column.id}
                            label={column.label}
                            datatype="string"
                            facetable
                            anchor={openFilter}
                            state={columnFilters[column.id]}
                            onChange={(next) => setFilter(column.id, next)}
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
                {visibleMembers.length === 0 && (
                  <tr>
                    <td colSpan={4} className="org-settings-users-no-match">
                      {t('noMatch')}
                    </td>
                  </tr>
                )}
                {paged.pageRows.map((user) => {
                  const assignedNames = assignedNamesByUser[user.userId] || [];
                  const summary = summarizeWorkspaces(assignedNames);
                  const isPickerOpen = openPickerUserId === user.userId;
                  const canRemove =
                    canManage && removableFromOrganization(user.userId, authUser?.id);
                  const summaryLabel =
                    workspacesLoading && assignedNames.length === 0
                      ? t('loadingShort')
                      : (summary.label ?? t('noWorkspaces'));
                  return (
                    <tr
                      key={user.id}
                      data-user={user.userId}
                      className={canManage ? 'org-settings-users-row-link' : undefined}
                      onClick={(event) => {
                        // Buttons and inputs in the row (workspaces, remove) keep their own action.
                        if (!canManage) return;
                        if ((event.target as HTMLElement).closest('button, a, input, select, label')) return;
                        router.push(`/organizations/${orgId}/settings/users/${user.userId}`);
                      }}
                    >
                      <td>
                        <div className="org-settings-users-row-start">
                          {memberPhotoUrl(user.avatar) ? (
                            // eslint-disable-next-line @next/next/no-img-element
                            <img
                              src={memberPhotoUrl(user.avatar)}
                              alt=""
                              className="org-settings-users-avatar-image"
                            />
                          ) : (
                            <div className="org-settings-users-avatar">
                              {(user.name || user.email || '?')
                                .charAt(0)
                                .toUpperCase()}
                            </div>
                          )}
                          <div className="org-settings-users-identity">
                            <p className="org-settings-users-name">
                              {user.name || 'Unknown'}
                              <InvitedBadge status={user.status} className="ms-2" />
                            </p>
                            <p className="org-settings-users-email">
                              {user.email || user.userId}
                              {canManage && user.status === 'invited' && user.email && (
                                <ResendButton
                                  className="ms-2"
                                  email={user.email}
                                  resend={() => peopleApi.resendOrganization(orgId, user.userId)}
                                  onDone={(message) => {
                                    setActionError('');
                                    setActionNotice(message);
                                  }}
                                  onError={(message) => {
                                    setActionNotice('');
                                    setActionError(message);
                                  }}
                                />
                              )}
                            </p>
                          </div>
                        </div>
                      </td>
                      <td>
                        {canManage ? (
                          <button
                            type="button"
                            className={`org-settings-users-workspace-summary${
                              isPickerOpen ? ' is-open' : ''
                            }`}
                            aria-expanded={isPickerOpen}
                            onClick={() =>
                              isPickerOpen
                                ? closePane()
                                : openWorkspacePicker(user.userId)
                            }
                          >
                            <span className="org-settings-users-workspace-summary-label">
                              {summaryLabel}
                            </span>
                            {summary.extra > 0 && (
                              <span className="org-settings-users-workspace-extra">
                                <Ltr>+{summary.extra}</Ltr>
                              </span>
                            )}
                          </button>
                        ) : (
                          <span className="org-settings-users-workspace-summary is-static">
                            <span className="org-settings-users-workspace-summary-label">
                              {summaryLabel}
                            </span>
                            {summary.extra > 0 && (
                              <span className="org-settings-users-workspace-extra">
                                <Ltr>+{summary.extra}</Ltr>
                              </span>
                            )}
                          </span>
                        )}
                      </td>
                      <td>
                        {user.principalId && roles.of(user.principalId) === undefined ? (
                          <RolesPending />
                        ) : (
                          <RoleChips roles={user.roles} />
                        )}
                      </td>
                      <td>
                        <div className="org-settings-users-row-end">
                          {canManage ? (
                            <span className="org-settings-users-row-actions">
                              <button
                                type="button"
                                className="org-settings-users-edit"
                                title={t('openUser')}
                                aria-label={t('editUser', { name: user.name || user.email || t('userFallback') })}
                                onClick={() =>
                                  router.push(
                                    `/organizations/${orgId}/settings/users/${user.userId}`
                                  )
                                }
                              >
                                <Pencil size={16} />
                              </button>
                              <span className="org-settings-users-remove-slot">
                                {canRemove ? (
                                  <button
                                    type="button"
                                    className="org-settings-users-remove"
                                    onClick={() => void handleRemove(user)}
                                    title={t('removeTitle')}
                                    aria-label={t('removeUser', { name: user.name || user.email || t('userFallback') })}
                                  >
                                    <Trash2 size={16} />
                                  </button>
                                ) : null}
                              </span>
                            </span>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
        <TablePager total={visibleMembers.length} paged={paged} />

        <p className="org-settings-footnote">
          {t('footnote')}
        </p>

        {/* Invitations made before people were created at once: listed until they are migrated. */}
        <PendingInvitations
          scope="organizations"
          id={orgId}
          canManage={canManage}
        />

      </div>

      {openPickerUserId &&
        paneHost &&
        createPortal(
          <>
            {isDragging && <div className="fixed inset-0 z-50 cursor-col-resize" />}
            {!isMobile && (
              <ColumnResizeHandle
                onMouseDown={handlePaneDragStart}
                label={t('pane.resize')}
                isActive={isDragging}
              />
            )}
            <aside
              className={
                isMobile
                  ? 'fixed inset-0 z-40 flex flex-col bg-background'
                  : 'flex h-full shrink-0 flex-col border-s border-border/50 bg-background'
              }
              style={isMobile ? undefined : { width: paneWidth }}
              role="complementary"
              aria-labelledby="org-assign-workspaces-title"
            >
              <div className="org-settings-users-pane-header">
                <h3
                  id="org-assign-workspaces-title"
                  className="min-w-0 flex-1 truncate text-xs font-medium text-foreground"
                >
                  {pickerUser?.name || pickerUser?.email || tc('workspaces')}
                </h3>
                <span className="me-1 shrink-0 text-[11px] text-muted-foreground">
                  {t('pane.selected', { count: draftWorkspaceIds.length })}
                </span>
                <button
                  type="button"
                  className="rounded p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                  style={{ borderRadius: 'var(--org-border-radius, 0px)' }}
                  title={t('pane.close')}
                  aria-label={t('pane.close')}
                  onClick={closePane}
                >
                  <X size={16} />
                </button>
              </div>
              <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
                <div className="flex items-center gap-2 border-b border-border/50 px-3 py-2">
                  <label className="relative min-w-0 flex-1">
                    <Search
                      size={12}
                      className="pointer-events-none absolute start-0 top-1/2 -translate-y-1/2 text-muted-foreground"
                    />
                    <input
                      type="text"
                      value={sheetQuery}
                      onChange={(event) => setSheetQuery(event.target.value)}
                      placeholder={t('pane.searchPlaceholder')}
                      className="org-settings-users-pane-search w-full bg-transparent py-1 ps-5 pe-2 text-xs placeholder:text-muted-foreground"
                      autoFocus
                    />
                  </label>
                  <button
                    type="button"
                    className="shrink-0 text-[11px] text-muted-foreground hover:text-foreground"
                    onClick={() =>
                      setDraftWorkspaceIds(sortedWorkspaces.map((ws) => ws.id))
                    }
                  >
                    {tc('all')}
                  </button>
                  <button
                    type="button"
                    className="shrink-0 text-[11px] text-muted-foreground hover:text-foreground"
                    onClick={() => setDraftWorkspaceIds([])}
                  >
                    {tc('none')}
                  </button>
                </div>
                <div className="min-h-0 flex-1 overflow-auto py-1">
                  {sortedWorkspaces.length === 0 ? (
                    <p className="px-3 py-2 text-xs text-muted-foreground">
                      {t('pane.empty')}
                    </p>
                  ) : sheetWorkspaces.length === 0 ? (
                    <p className="px-3 py-2 text-xs text-muted-foreground">
                      {t('pane.noMatch', { query: sheetQuery.trim() })}
                    </p>
                  ) : (
                    <ul className="m-0 list-none p-0">
                      {sheetWorkspaces.map((workspace) => {
                        const checked = draftWorkspaceIds.includes(workspace.id);
                        return (
                          <li key={workspace.id}>
                            <label className="flex w-full cursor-pointer items-center gap-2 px-3 py-2 text-start text-xs hover:bg-muted">
                              <Checkbox
                                checked={checked}
                                onCheckedChange={() =>
                                  toggleDraftWorkspace(workspace.id)
                                }
                              />
                              <span className="min-w-0 flex-1 truncate">
                                {workspace.name}
                              </span>
                            </label>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </div>
                <div className="flex h-10 shrink-0 items-center justify-end gap-1 border-t border-border/50 px-2">
                  <button
                    type="button"
                    className="px-2 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                    style={{ borderRadius: 'var(--org-border-radius, 0px)' }}
                    onClick={closePane}
                  >
                    {tc('cancel')}
                  </button>
                  <button
                    type="button"
                    className="px-2 py-1 text-xs font-medium text-foreground hover:bg-muted disabled:opacity-50"
                    style={{ borderRadius: 'var(--org-border-radius, 0px)' }}
                    disabled={saving}
                    onClick={() => void saveWorkspaceAssignments(openPickerUserId)}
                  >
                    {saving ? t('pane.saving') : tc('apply')}
                  </button>
                </div>
              </div>
            </aside>
          </>,
          paneHost
        )}
      {confirmDialog}
    </div>
  );
}
