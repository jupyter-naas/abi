'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useText, type Text } from '@/i18n/message';
import {
  AlertCircle,
  Ban,
  ChevronDown,
  ChevronUp,
  Crown,
  Filter,
  Pencil,
  Play,
  Plus,
  Trash2,
  UserCircle,
} from 'lucide-react';
import { authFetch, useAuthStore } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import { usePlatformSettingsAccess } from '@/hooks/use-platform-settings-access';
import { ColumnFilterPopover } from '@/components/graph/explore/ColumnFilterPopover';
import { isBlank, type ColumnFilterState } from '@/lib/graph-query/filters';
import type { FacetBucket } from '@/lib/graph-query/types';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';
import { rowMatchesColumnFilter } from '@/components/settings/users-table/users-table-filter';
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
import { matchesSearch } from '../lib/search';
import { countFacets } from '../lib/page-helpers';
import {
  deactivateUser,
  deleteUser,
  deletionOf,
  listUsers,
  reactivateUser,
  updateUser,
  USERS_API,
  type Fetcher,
} from './users-api';
import {
  cellValues,
  COLUMNS,
  createdDay,
  deleteConfirmed,
  EXPORT_COLUMNS,
  exportRow,
  isSelf,
  NEW_USER_PATH,
  personHref,
  searchTexts,
  sortUsers,
  statusLabel,
  USER_ACTIONS,
  type AdminUser,
  type ColumnId,
  type Deletion,
  type SortDir,
  type UserWords,
} from './users-model';
import { PlatformHolders } from './platform-holders';
import { RoleChips } from '@/components/people/role-chips';
import { useConfirm } from '@/components/ui/dialogs';
import './users.css';
import { SearchBox } from '@/components/ui/search-box';

type Can = (action: string) => boolean;

type Panel =
  | { mode: 'none' }
  | { mode: 'rename'; name: string }
  | { mode: 'delete'; deletion: Deletion | null; loadError: Text | null; typed: string };

/** The cells' words in the page's language: what the filters, the search and the export see. */
function useUserWords(): UserWords {
  const t = useTranslations('settings.platform.users.words');
  const tc = useTranslations('common');
  return useMemo(
    () => ({
      signedIn: t('signedIn'),
      invited: t('invited'),
      deactivated: t('deactivated'),
      active: tc('active'),
      noRole: tc('noRole'),
      noOrganization: t('noOrganization'),
      noDate: t('noDate'),
      noIamId: t('noIamId'),
      yes: tc('yes').toLowerCase(),
      no: tc('no').toLowerCase(),
    }),
    [t, tc]
  );
}

function avatarUrl(avatar: string | null): string {
  if (!avatar) return '';
  return avatar.startsWith('/') ? `${getApiUrl()}${avatar}` : avatar;
}

/** What deleting takes away and what it leaves, from `GET /deletion`. */
function DeletionSummary({ deletion }: { deletion: Deletion }) {
  const t = useTranslations('settings.platform.users.deletion');
  const { goes, stays } = deletion;
  const provider = goes.provider_account;
  return (
    <div className="platform-users-deletion" data-deletion="">
      <p className="platform-users-deletion-heading">{t('heading', { email: deletion.user.email })}</p>
      <ul data-list="goes">
        {provider &&
          (provider.managed_in_provider ? (
            <li>{t('providerManaged', { provider: provider.display_name })}</li>
          ) : (
            <li>{t('providerAccount', { provider: provider.display_name })}</li>
          ))}
        {goes.iam_user && (
          <li>
            {t.rich('iamUser', {
              user: goes.iam_user,
              attachments: goes.attachments,
              groups: goes.groups,
              code: (chunks) => <code>{chunks}</code>,
            })}
          </li>
        )}
        {goes.memberships.length > 0 ? (
          <li>
            {t('memberships')}
            <ul>
              {goes.memberships.map((m) => (
                <li key={`${m.scope}:${m.role}`}>{t('membership', { role: m.role, label: m.label })}</li>
              ))}
            </ul>
          </li>
        ) : (
          <li>{t('noMembership')}</li>
        )}
        <li>{t('sessions', { sessions: goes.sessions, keys: goes.api_keys })}</li>
        {goes.invitations > 0 && <li>{t('invitations', { count: goes.invitations })}</li>}
      </ul>
      <p className="platform-users-deletion-heading">{t('staysHeading')}</p>
      {stays.workspaces.length > 0 ? (
        <ul data-list="stays">
          <li>
            {t('staysIn')}
            <ul>
              {stays.workspaces.map((w) => (
                <li key={w.id}>{w.name || w.id}</li>
              ))}
            </ul>
          </li>
        </ul>
      ) : (
        <p data-list="stays">{t('staysAnywhere')}</p>
      )}
      {deletion.warning && (
        <p className="platform-users-notice" role="note" data-field="deletion-warning">
          {deletion.warning}
        </p>
      )}
    </div>
  );
}

function UserRow({
  user,
  can,
  self,
  rolesPending = false,
  fetcher,
  navigate,
  onChanged,
  onReplaced,
}: {
  user: AdminUser;
  can: Can;
  self: boolean;
  /** Their Role is still being read: a placeholder stands in. */
  rolesPending?: boolean;
  fetcher?: Fetcher;
  navigate: (href: string) => void;
  /** The list changed; `notice` is what the provider could not follow, to show above it. */
  onChanged: (notice?: string | null) => void;
  onReplaced: (user: AdminUser) => void;
}) {
  const t = useTranslations('settings.platform.users');
  const tc = useTranslations('common');
  const text = useText();
  const words = useUserWords();
  const [panel, setPanel] = useState<Panel>({ mode: 'none' });
  const [error, setError] = useState<Text | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // What changes who may do everything, or who may sign in, is asked first (UX-01).
  const { confirm, dialog: confirmDialog } = useConfirm();
  const href = personHref(user);

  const run = async (work: () => Promise<{ ok: true; data: AdminUser } | { ok: false; error: Text }>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    const answer = await work();
    setBusy(false);
    if (!answer.ok) {
      setError(answer.error);
      return false;
    }
    setNotice(answer.data.warning ?? null);
    onReplaced(answer.data);
    return true;
  };

  const rename = async () => {
    if (panel.mode !== 'rename' || !panel.name.trim()) return;
    const name = panel.name.trim();
    if (await run(() => updateUser(user.id, { name }, fetcher))) setPanel({ mode: 'none' });
  };

  const openDelete = async () => {
    setError(null);
    setNotice(null);
    setPanel({ mode: 'delete', deletion: null, loadError: null, typed: '' });
    const answer = await deletionOf(user.id, fetcher);
    setPanel((current) =>
      current.mode !== 'delete'
        ? current
        : answer.ok
          ? { ...current, deletion: answer.data }
          : { ...current, loadError: answer.error }
    );
  };

  const remove = async () => {
    if (panel.mode !== 'delete' || !panel.deletion || panel.deletion.blocked) return;
    if (!deleteConfirmed(user, panel.typed)) return;
    setBusy(true);
    setError(null);
    const answer = await deleteUser(user.id, panel.typed.trim(), fetcher);
    setBusy(false);
    if (!answer.ok) {
      setError(answer.error);
      return;
    }
    setPanel({ mode: 'none' });
    // The row is gone: what the provider kept is said above the table.
    onChanged(answer.data.warning ? `${user.email}: ${answer.data.warning}` : null);
  };

  const actions = !self && (
    <span className="org-settings-users-row-actions platform-users-actions">
      {can(USER_ACTIONS.update) && (
        <button
          type="button"
          className="org-settings-users-edit"
          data-action="rename"
          title={t('editName')}
          aria-label={t('editNameOf', { email: user.email })}
          onClick={() => {
            setError(null);
            setPanel({ mode: 'rename', name: user.name });
          }}
        >
          <Pencil size={16} />
        </button>
      )}
      {can(USER_ACTIONS.update) && user.kind === 'account' && (
        <button
          type="button"
          className="org-settings-users-edit"
          data-action="superadmin"
          disabled={busy}
          title={user.is_superadmin ? t('removeAdmin') : t('makeAdmin')}
          aria-label={user.is_superadmin ? t('removeAdminFrom', { email: user.email }) : t('makeAdminOf', { email: user.email })}
          onClick={() =>
            void (async () => {
              const ok = await confirm(
                user.is_superadmin
                  ? {
                      title: t('removeAdminConfirm', { email: user.email }),
                      description: t('removeAdminDetail'),
                      confirmLabel: t('removeAdmin'),
                    }
                  : {
                      title: t('makeAdminConfirm', { email: user.email }),
                      description: t('makeAdminDetail'),
                      confirmLabel: t('makeAdmin'),
                      destructive: false,
                    },
              );
              if (ok) await run(() => updateUser(user.id, { is_superadmin: !user.is_superadmin }, fetcher));
            })()
          }
        >
          <Crown size={16} />
        </button>
      )}
      {confirmDialog}
      {user.deactivated
        ? can(USER_ACTIONS.resume) && (
            <button
              type="button"
              className="org-settings-users-edit"
              data-action="reactivate"
              disabled={busy}
              title={t('reactivate')}
              aria-label={t('reactivateOf', { email: user.email })}
              onClick={() => void run(() => reactivateUser(user.id, fetcher))}
            >
              <Play size={16} />
            </button>
          )
        : can(USER_ACTIONS.suspend) && (
            <button
              type="button"
              className="org-settings-users-edit"
              data-action="deactivate"
              disabled={busy}
              title={t('deactivateTitle')}
              aria-label={t('deactivateOf', { email: user.email })}
              onClick={() =>
                void (async () => {
                  const ok = await confirm({
                    title: t('deactivateConfirm', { email: user.email }),
                    description: t('deactivateDetail'),
                    confirmLabel: t('deactivate'),
                  });
                  if (ok) await run(() => deactivateUser(user.id, fetcher));
                })()
              }
            >
              <Ban size={16} />
            </button>
          )}
      {can(USER_ACTIONS.remove) && (
        <button
          type="button"
          className="org-settings-users-remove"
          data-action="delete"
          title={tc('delete')}
          aria-label={t('deleteOf', { email: user.email })}
          onClick={() => void openDelete()}
        >
          <Trash2 size={16} />
        </button>
      )}
    </span>
  );

  const organizations = cellValues(user, 'organizations', words);
  return (
    <>
      <tr
        data-user={user.id}
        className={href ? 'org-settings-users-row-link' : undefined}
        title={href ? t('openPerson') : t('noIamUser')}
        onClick={(event) => {
          if (!href) return;
          // The row's own buttons and forms keep their action.
          if ((event.target as HTMLElement).closest('button, a, input, select, label, form')) return;
          navigate(href);
        }}
      >
        <td>
          <div className="org-settings-users-row-start">
            {avatarUrl(user.avatar) ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={avatarUrl(user.avatar)} alt="" className="org-settings-users-avatar-image" />
            ) : (
              <div className="org-settings-users-avatar">{(user.name || user.email || '?').charAt(0).toUpperCase()}</div>
            )}
            <div className="org-settings-users-identity">
              <p className="org-settings-users-name">
                {user.name || user.email}
                {self && <span className="platform-users-badge">{t('you')}</span>}
              </p>
              <p className="org-settings-users-email">{user.email}</p>
            </div>
          </div>
        </td>
        <td>
          <span className={`platform-users-status is-${user.status}`} data-field="status">
            {statusLabel(user, words)}
          </span>
          {user.deactivated && (
            <span className="platform-users-badge is-deactivated" data-field="deactivated">
              {words.deactivated}
            </span>
          )}
        </td>
        <td data-field="organizations">
          {user.organizations.length > 0 ? (
            organizations.join(', ')
          ) : (
            <span className="platform-users-muted">{words.noOrganization}</span>
          )}
        </td>
        <td>
          {rolesPending ? <RolesPending /> : <RoleChips roles={user.roles ?? []} />}
        </td>
        <td>{createdDay(user)}</td>
        <td className="platform-users-actions-cell">{actions}</td>
      </tr>
      {(panel.mode !== 'none' || error || notice) && (
        <tr className="platform-users-panel-row" data-panel={user.id}>
          <td colSpan={COLUMNS.length + 1}>
            {panel.mode === 'rename' && (
              <form
                className="platform-users-inline"
                onSubmit={(event) => {
                  event.preventDefault();
                  void rename();
                }}
              >
                <input
                  className="platform-users-input"
                  data-field="rename"
                  aria-label={t('newNameOf', { email: user.email })}
                  value={panel.name}
                  onChange={(event) => setPanel({ mode: 'rename', name: event.target.value })}
                />
                <button type="submit" className="platform-users-button" data-action="save" disabled={busy || !panel.name.trim()}>
                  {tc('save')}
                </button>
                <button type="button" className="platform-users-button" onClick={() => setPanel({ mode: 'none' })}>
                  {tc('cancel')}
                </button>
              </form>
            )}
            {panel.mode === 'delete' && (
              <div className="platform-users-delete">
                {!panel.deletion && !panel.loadError && <p className="platform-users-muted">{t('readingDeletion')}</p>}
                {panel.loadError && (
                  <p className="platform-users-error" role="alert">
                    {text(panel.loadError)}
                  </p>
                )}
                {panel.deletion && <DeletionSummary deletion={panel.deletion} />}
                {panel.deletion?.blocked && (
                  <p className="platform-users-error" role="alert" data-field="blocked">
                    {panel.deletion.blocked}
                  </p>
                )}
                <form
                  className="platform-users-inline"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void remove();
                  }}
                >
                  {panel.deletion && !panel.deletion.blocked && (
                    <>
                      <span className="platform-users-confirm-text">
                        {t.rich('deleteConfirm', { email: user.email, strong: (chunks) => <strong>{chunks}</strong> })}
                      </span>
                      <input
                        className="platform-users-input"
                        data-field="confirm"
                        aria-label={t('typeToConfirm', { email: user.email })}
                        value={panel.typed}
                        onChange={(event) => setPanel({ ...panel, typed: event.target.value })}
                      />
                      <button
                        type="submit"
                        className="platform-users-button platform-users-button-danger"
                        data-action="confirm-delete"
                        disabled={busy || !deleteConfirmed(user, panel.typed)}
                      >
                        {t('deleteAccount')}
                      </button>
                    </>
                  )}
                  <button type="button" className="platform-users-button" onClick={() => setPanel({ mode: 'none' })}>
                    {tc('cancel')}
                  </button>
                </form>
              </div>
            )}
            {error && (
              <p className="platform-users-error" role="alert">
                {text(error)}
              </p>
            )}
            {notice && (
              <p className="platform-users-notice" role="status">
                {notice}
              </p>
            )}
          </td>
        </tr>
      )}
    </>
  );
}

/**
 * Every account of the platform, and the people invited who have none yet: search,
 * column filters, sort, export, and the lifecycle (invite, edit the name, platform admin,
 * deactivate, reactivate, delete), each button shown for the access action IAM gives.
 * A row opens the person's page in Roles & permissions; access is never shown here.
 */
export function PlatformUsers({
  can,
  selfId,
  fetcher,
  nonce = 0,
  navigate,
}: {
  can: Can;
  selfId: string | null;
  fetcher?: Fetcher;
  nonce?: number;
  navigate: (href: string) => void;
}) {
  const t = useTranslations('settings.platform.users');
  const tc = useTranslations('common');
  const tTables = useTranslations('settings.platform.tables');
  const text = useText();
  const words = useUserWords();
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  const [loadError, setLoadError] = useState<Text | null>(null);
  const [reloads, setReloads] = useState(0);
  const [search, setSearch] = useState('');
  const [filters, setFilters] = useState<Partial<Record<ColumnId, ColumnFilterState>>>({});
  const [sortKey, setSortKey] = useState<ColumnId>('user');
  const [sortDir, setSortDir] = useState<SortDir>('asc');
  const [openFilter, setOpenFilter] = useState<{ id: ColumnId; left: number; top: number } | null>(null);

  const [pageNotice, setPageNotice] = useState<string | null>(null);
  const reload = useCallback((notice?: string | null) => {
    setPageNotice(notice ?? null);
    setReloads((n) => n + 1);
  }, []);

  useEffect(() => {
    let live = true;
    void listUsers(fetcher, { roles: false }).then((answer) => {
      if (!live) return;
      if (answer.ok) {
        setUsers(answer.data ?? []);
        setLoadError(null);
      } else {
        setLoadError(answer.error);
      }
    });
    return () => {
      live = false;
    };
  }, [fetcher, nonce, reloads]);

  const replace = useCallback(
    (changed: AdminUser) => setUsers((current) => current?.map((u) => (u.id === changed.id ? changed : u)) ?? null),
    []
  );

  // The list comes alone; each one's Role follows, the page shown first.
  const fetchRoles = useMemo(() => rolesBatchFrom(`${USERS_API}/roles`, fetcher ?? authFetch), [fetcher]);
  const roles = useProgressiveRoles(
    useMemo(() => (users ?? []).map((u) => u.principal_id), [users]),
    fetchRoles,
    nonce + reloads
  );
  const all = useMemo(
    () => (users ?? []).map((u) => ({ ...u, roles: (u.principal_id ? roles.found[u.principal_id] : undefined) ?? [] })),
    [users, roles.found]
  );
  const visible = useMemo(
    () =>
      sortUsers(
        all.filter(
          (user) =>
            matchesSearch(searchTexts(user, words), search) &&
            COLUMNS.every((column) => rowMatchesColumnFilter(cellValues(user, column.id, words), filters[column.id]))
        ),
        sortKey,
        sortDir,
        words
      ),
    [all, search, filters, sortKey, sortDir, words]
  );
  // A page of them; the search, the filters and the sort reach every row.
  const paged = usePagedRows(visible, JSON.stringify([search, filters, sortKey, sortDir]));
  roles.show(paged.pageRows.map((u) => u.principal_id));

  const loadFacets = useCallback(
    async (columnId: string, query: string): Promise<FacetBucket[]> => {
      const needle = query.trim().toLowerCase();
      return countFacets(all.flatMap((user) => cellValues(user, columnId as ColumnId, words))).filter((bucket) =>
        bucket.value.toLowerCase().includes(needle)
      );
    },
    [all, words]
  );

  const toggleSort = (column: ColumnId) => {
    if (sortKey === column) {
      setSortDir((dir) => (dir === 'asc' ? 'desc' : 'asc'));
      return;
    }
    setSortKey(column);
    setSortDir('asc');
  };

  const exportVisible = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(
      EXPORT_COLUMNS.map((id) => t(`exportColumns.${id}`)),
      visible.map((user) => exportRow(user, words)),
      format,
      `users_${date}`,
      tc('users')
    );
  };

  const filtered = search.trim() !== '' || COLUMNS.some((column) => !isBlank(filters[column.id]));

  return (
    <div className="org-settings-users-page platform-users-page">
      <div className="org-settings-users-main">
        <OrgSettingsPageHeader
          title={tc('users')}
          badge={users ? t('count', { count: users.length }) : undefined}
          subtitle={t('subtitle')}
          actions={
            <>
              <UsersReloadButton onReload={() => reload()} />
              <UsersExportMenu
                onExport={exportVisible}
                disabled={visible.length === 0 || !roles.done}
                title={roles.done ? undefined : t('exportWaitsForRoles')}
              />
              {can(USER_ACTIONS.invite) && (
                <Link href={NEW_USER_PATH} className="org-settings-primary-button" data-action="invite">
                  <Plus size={16} />
                  {t('create')}
                </Link>
              )}
            </>
          }
        />

        {pageNotice && (
          <p className="platform-users-notice" role="status" data-field="page-notice">
            {pageNotice}
          </p>
        )}

        {loadError && (
          <div className="org-settings-users-alert" role="alert">
            <AlertCircle size={16} />
            <span>{text(loadError)}</span>
          </div>
        )}

        <SearchBox
          value={search}
          onChange={setSearch}
          placeholder={t('searchPlaceholder')}
          label={t('searchLabel')}
        />
        <RolesLoadingNote roles={roles} />

        {filtered && (
          <p className="org-settings-users-filter-meta">
            {t('filteredCount', { shown: visible.length, total: all.length })}
            <button
              type="button"
              className="org-settings-users-filter-clear"
              onClick={() => {
                setSearch('');
                setFilters({});
              }}
            >
              {tc('clearSearchAndFilters')}
            </button>
          </p>
        )}

        <div className="org-settings-users-table-wrap">
          {users === null && !loadError ? (
            <div className="org-settings-loading">{t('loading')}</div>
          ) : users !== null && users.length === 0 ? (
            <div className="org-settings-empty">
              <div className="org-settings-empty-icon">
                <UserCircle size={24} />
              </div>
              <p className="org-settings-empty-title">{t('empty')}</p>
            </div>
          ) : users !== null ? (
            <table className="org-settings-users-table">
              <thead>
                <tr>
                  {COLUMNS.map((column) => {
                    const sorted = sortKey === column.id;
                    const active = !isBlank(filters[column.id]);
                    return (
                      <th key={column.id}>
                        <div className="org-settings-users-th">
                          <button
                            type="button"
                            className="org-settings-users-sort"
                            data-sort={column.id}
                            onClick={() => toggleSort(column.id)}
                            title={tc('sort')}
                          >
                            <span>{t(`columns.${column.id}`)}</span>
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
                              setOpenFilter({ id: column.id, left: rect.left, top: rect.bottom + 4 });
                            }}
                          >
                            <Filter size={11} />
                          </button>
                        </div>
                        {openFilter?.id === column.id && (
                          <ColumnFilterPopover
                            columnId={column.id}
                            label={t(`columns.${column.id}`)}
                            datatype="string"
                            facetable
                            anchor={{ left: openFilter.left, top: openFilter.top }}
                            state={filters[column.id]}
                            onChange={(next) => setFilters((current) => ({ ...current, [column.id]: next }))}
                            onClear={() =>
                              setFilters((current) => {
                                const next = { ...current };
                                delete next[column.id];
                                return next;
                              })
                            }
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
                {visible.length === 0 && (
                  <tr>
                    <td colSpan={COLUMNS.length + 1} className="org-settings-users-no-match">
                      {t('noMatch')}
                    </td>
                  </tr>
                )}
                {paged.pageRows.map((user) => (
                  <UserRow
                    key={user.id}
                    user={user}
                    can={can}
                    self={isSelf(user, selfId)}
                    rolesPending={!!user.principal_id && roles.of(user.principal_id) === undefined}
                    fetcher={fetcher}
                    navigate={navigate}
                    onChanged={reload}
                    onReplaced={replace}
                  />
                ))}
              </tbody>
            </table>
          ) : null}
        </div>
        <TablePager total={visible.length} paged={paged} />

        <p className="org-settings-footnote">
          {t('footnote')}
        </p>
      </div>
    </div>
  );
}

export default function PlatformUsersPage() {
  const router = useRouter();
  const selfId = useAuthStore((s) => s.user?.id ?? null);
  const { actions } = usePlatformSettingsAccess();
  const can = useCallback((action: string) => actions?.[action] === true, [actions]);
  const navigate = useCallback((href: string) => router.push(href), [router]);
  // Users opens to whoever may list the attachments too: without the accounts, the holders.
  if (actions && !can('nexus:ListUsers') && can('iam:ListAttachments')) {
    return <PlatformHolders can={can} navigate={navigate} />;
  }
  return <PlatformUsers can={can} selfId={selfId} navigate={navigate} />;
}
