import type { RoleChip } from '@/components/people/role-chips';
import { msg, type Text } from '@/i18n/message';
/**
 * Platform Settings › Users: the pure part (the rows' cells, filters, sort and
 * export, the person's page, the delete confirmation, the API's words).
 */

/** Platform Settings › Users (no React: the middleware reads it too). */
export const PLATFORM_USERS_PATH = '/settings/users';

/** The page that creates a user. */
export const NEW_USER_PATH = `${PLATFORM_USERS_PATH}/new`;

export interface AdminUserOrganization {
  id: string;
  name: string;
  role: string;
}

export interface AdminUser {
  /** The Nexus user id; an invitation from before people were created at once: `invited:<email>`. */
  id: string;
  kind: 'account' | 'invitation';
  email: string;
  name: string;
  avatar: string | null;
  /** Their IAM id, which the person's page opens on (null: IAM has none yet). */
  principal_id: string | null;
  /** Invited: created, has not signed in yet. Active (older API: `signed_in`): signed in once. */
  status: 'active' | 'signed_in' | 'invited';
  deactivated: boolean;
  is_superadmin: boolean;
  /** Null for an invitation the API knows no date of. */
  created_at: string | null;
  organizations: AdminUserOrganization[];
  provider: string | null;
  /** What the identity provider could not follow, after a change. */
  warning?: string | null;
  /** Their Role at the platform (groups, then policies attached to them). */
  roles?: RoleChip[];
}

export interface InviteOutcome {
  user: AdminUser;
  user_created: boolean;
  sign_in_email_sent: boolean;
  provisioning_skipped: boolean;
  renewed: boolean;
  warning: string | null;
}

export interface Deletion {
  user: AdminUser;
  /** Why the account cannot be deleted (it alone owns an organization...), else null. */
  blocked: string | null;
  /** What deleting leaves behind (a provider that keeps their account), else null. */
  warning?: string | null;
  goes: {
    provider_account: { provider: string; display_name: string; managed_in_provider: boolean } | null;
    iam_user: string | null;
    attachments: number;
    memberships: { scope: string; label: string; role: string }[];
    groups: number;
    sessions: number;
    api_keys: number;
    invitations: number;
  };
  stays: { workspaces: { id: string; name: string }[] };
}

export interface InvitationProvider {
  name: string;
  display_name: string;
  provisioning: string;
  managed_in_provider: boolean;
}

export interface InvitationProviders {
  enabled: boolean;
  default_provider: string | null;
  providers: InvitationProvider[];
}

/** The lifecycle actions, as `GET /api/iam/admin/access` names them at the platform. */
export const USER_ACTIONS = {
  list: 'nexus:ListUsers',
  invite: 'nexus:InviteUser',
  update: 'nexus:UpdateUser',
  suspend: 'nexus:SuspendUser',
  resume: 'nexus:ResumeUser',
  remove: 'nexus:DeleteUser',
} as const;

/** `GET /api/admin/users/{id}/access`: what their groups give them (#1589). */
export type UserAccess = {
  user_id: string;
  principal_id: string;
  /** Who it is, from their account (their IAM principal may carry no name or email). */
  name?: string | null;
  email?: string | null;
  avatar?: string | null;
  level: 'member' | 'viewer' | 'external_viewer' | null;
  platform_admin: boolean;
  organizations: { id: string; name: string; org_admin: boolean }[];
  workspaces: { id: string; name: string; organization_id: string | null; admin: boolean }[];
  capabilities: { id: string; name: string; owner_scope: string }[];
};

export type ColumnId = 'user' | 'iam' | 'status' | 'organizations' | 'role' | 'created';

/** The table's columns, by id: the page names each (`settings.platform.users.columns`). */
export const COLUMNS: { id: ColumnId }[] = [
  { id: 'user' },
  // The IAM id is not a column: it stays in the search, the export and the person's page.
  { id: 'status' },
  { id: 'organizations' },
  { id: 'role' },
  { id: 'created' },
];

/**
 * The words of the cells (what the filters and the search see), in the page's language: the page
 * passes them (`settings.platform.users.words`).
 */
export type UserWords = {
  signedIn: string;
  invited: string;
  deactivated: string;
  active: string;
  noRole: string;
  noOrganization: string;
  /** The Created column's value for an invitation with no date. */
  noDate: string;
  noIamId: string;
  yes: string;
  no: string;
};

/** Anything but invited has signed in: `active`, or the older `signed_in`. */
export function statusLabel(user: AdminUser, words: UserWords): string {
  return user.status === 'invited' ? words.invited : words.signedIn;
}

/** `YYYY-MM-DD`, or the text as it came when it is not a date. */
export function createdDay(user: AdminUser): string {
  // No date is no date: never `new Date(null)`, the epoch (1970-01-01).
  if (!user.created_at) return '';
  const at = new Date(user.created_at);
  return Number.isNaN(at.getTime()) ? user.created_at : at.toISOString().slice(0, 10);
}

/** The texts of a cell, as the column filters and their facets see them. */
export function cellValues(user: AdminUser, column: ColumnId, words: UserWords): string[] {
  switch (column) {
    case 'user':
      return [user.name || user.email, user.email].filter((v, i, all) => v && all.indexOf(v) === i);
    case 'iam':
      return [user.principal_id || words.noIamId];
    case 'status':
      return [statusLabel(user, words), user.deactivated ? words.deactivated : words.active];
    case 'role':
      return user.roles && user.roles.length > 0 ? [...new Set(user.roles.map((r) => r.name))] : [words.noRole];
    case 'organizations':
      return user.organizations.length > 0
        ? [...new Set(user.organizations.map((o) => o.name || o.id))].sort((a, b) => a.localeCompare(b))
        : [words.noOrganization];
    case 'created':
      return [createdDay(user) || words.noDate];
  }
}

/** Everything the global search looks in: every column, the ids and the provider. */
export function searchTexts(user: AdminUser, words: UserWords): string[] {
  return [
    ...COLUMNS.flatMap((column) => cellValues(user, column.id, words)),
    user.id,
    user.provider ?? '',
    ...user.organizations.map((o) => o.role),
  ];
}

export type SortDir = 'asc' | 'desc';

function sortText(user: AdminUser, column: ColumnId, words: UserWords): string {
  if (column === 'created') return user.created_at || '';
  if (column === 'user') return (user.name || user.email).toLowerCase();
  return cellValues(user, column, words).join(' ').toLowerCase();
}

/** The rows sorted by a column, then by email, so equal cells keep one order. A row with no
 *  creation date sorts last, either way. */
export function sortUsers(users: AdminUser[], column: ColumnId, dir: SortDir, words: UserWords): AdminUser[] {
  const sign = dir === 'asc' ? 1 : -1;
  const undated = (user: AdminUser) => (column === 'created' && !user.created_at ? 1 : 0);
  return [...users].sort(
    (a, b) =>
      undated(a) - undated(b) ||
      sign * sortText(a, column, words).localeCompare(sortText(b, column, words)) ||
      a.email.localeCompare(b.email)
  );
}

/** The export: every column of the visible rows, by id (the page names each). */
export const EXPORT_COLUMNS = [
  'name',
  'email',
  'iamId',
  'status',
  'deactivated',
  'organizations',
  'role',
  'created',
  'provider',
] as const;

export function exportRow(user: AdminUser, words: UserWords): string[] {
  return [
    user.name,
    user.email,
    user.principal_id ?? '',
    statusLabel(user, words),
    user.deactivated ? words.yes : words.no,
    user.organizations.map((o) => `${o.name || o.id} (${o.role})`).join('; '),
    (user.roles ?? []).map((r) => r.name).join('; '),
    createdDay(user),
    user.provider ?? '',
  ];
}

/** The person's page under Users (`/settings/users/<IAM id>`), where their access is seen and
 *  changed. */
export function personHref(user: AdminUser): string | null {
  if (!user.principal_id) return null;
  return `${PLATFORM_USERS_PATH}/${encodeURIComponent(user.principal_id)}`;
}

export function isSelf(user: AdminUser, selfId: string | null | undefined): boolean {
  return !!selfId && (user.id === selfId || user.principal_id === selfId);
}

/** Delete is sent only once the email is typed back exactly (case aside). */
export function deleteConfirmed(user: AdminUser, typed: string): boolean {
  const email = user.email.trim().toLowerCase();
  return email !== '' && typed.trim().toLowerCase() === email;
}

/** What the API said about a refusal: its `detail` when it is text (as received), else the status. */
export function errorText(status: number, body: unknown): Text {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: unknown };
    if (typeof first?.msg === 'string') return first.msg;
  }
  if (status === 403) return msg('settings.platform.api.forbidden');
  if (status === 404) return msg('settings.platform.users.notFound');
  if (status === 0) return msg('settings.platform.api.noAnswer');
  return msg('settings.platform.api.answered', { status });
}

/** What an invitation did, for the admin who sent it: messages, and the API's warning as received. */
export function inviteSummary(outcome: InviteOutcome): Text[] {
  const email = outcome.user.email;
  const said: Text[] = [];
  said.push(
    outcome.renewed
      ? msg('settings.platform.users.invite.renewed', { email })
      : msg('settings.platform.users.invite.invited', { email })
  );
  if (outcome.user_created) said.push(msg('settings.platform.users.invite.accountMade'));
  // Only this page's invite can skip it: an organization's or a workspace's invitation
  // makes the account once IAM authorized it.
  if (outcome.provisioning_skipped) said.push(msg('settings.platform.users.invite.provisioningSkipped'));
  said.push(
    outcome.sign_in_email_sent
      ? msg('settings.platform.users.invite.emailSent')
      : msg('settings.platform.users.invite.emailNotSent')
  );
  if (outcome.warning) said.push(outcome.warning);
  return said;
}
