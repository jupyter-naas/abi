import { describe, expect, it } from 'vitest';
import { msg } from '@/i18n/message';
import { testTranslator } from '@/i18n/testing';
import {
  cellValues,
  deleteConfirmed,
  errorText,
  EXPORT_COLUMNS,
  exportRow,
  inviteSummary,
  isSelf,
  personHref,
  searchTexts,
  sortUsers,
  type AdminUser,
  type UserWords,
} from './users-model';

// The cells' words in English, as the page under the English catalog passes them.
const t = testTranslator('en');
const W: UserWords = {
  signedIn: t('settings.platform.users.words.signedIn'),
  invited: t('settings.platform.users.words.invited'),
  deactivated: t('settings.platform.users.words.deactivated'),
  active: t('settings.platform.users.words.active'),
  noRole: t('settings.platform.users.words.noRole'),
  noOrganization: t('settings.platform.users.words.noOrganization'),
  noDate: t('settings.platform.users.words.noDate'),
  noIamId: t('settings.platform.users.words.noIamId'),
  yes: t('common.yes').toLowerCase(),
  no: t('common.no').toLowerCase(),
};
import { rowMatchesColumnFilter } from '@/components/settings/users-table/users-table-filter';

const user = (over: Partial<AdminUser> = {}): AdminUser => ({
  id: 'usr_a',
  kind: 'account',
  email: 'alice@example.com',
  name: 'Alice',
  avatar: null,
  principal_id: 'usr_a',
  status: 'signed_in',
  deactivated: false,
  is_superadmin: false,
  created_at: '2026-10-01T09:30:00',
  organizations: [],
  provider: 'builtin',
  ...over,
});

describe('cells', () => {
  it('say the status, deactivated or not, as the filter sees it', () => {
    expect(cellValues(user(), 'status', W)).toEqual(['Signed in', 'Active']);
    // The API's status since people are created at once: active, or invited.
    expect(cellValues(user({ status: 'active' }), 'status', W)).toEqual(['Signed in', 'Active']);
    expect(cellValues(user({ status: 'invited', deactivated: true }), 'status', W)).toEqual([
      'Invited, not yet',
      'Deactivated',
    ]);
    expect(rowMatchesColumnFilter(cellValues(user({ deactivated: true }), 'status', W), { selected: ['Deactivated'] })).toBe(
      true
    );
    expect(rowMatchesColumnFilter(cellValues(user(), 'status', W), { selected: ['Deactivated'] })).toBe(false);
  });

  it('name each organization once, sorted, or none', () => {
    expect(cellValues(user(), 'organizations', W)).toEqual(['No organization']);
    expect(
      cellValues(
        user({
          organizations: [
            { id: 'o2', name: 'Zeta', role: 'member' },
            { id: 'o1', name: 'Acme', role: 'owner' },
          ],
        }),
        'organizations',
        W
      )
    ).toEqual(['Acme', 'Zeta']);
  });

  it('say their Role, the IAM id or that there is none, and the day created', () => {
    expect(cellValues(user({ roles: [{ kind: 'group', id: 'grp_pa', name: 'Platform admins' }] }), 'role', W)).toEqual([
      'Platform admins',
    ]);
    expect(cellValues(user(), 'role', W)).toEqual(['No role']);
    expect(cellValues(user({ principal_id: null }), 'iam', W)).toEqual(['None yet']);
    expect(cellValues(user(), 'created', W)).toEqual([new Date('2026-10-01T09:30:00').toISOString().slice(0, 10)]);
  });

  it('are what the search looks in, with the provider and the roles', () => {
    expect(searchTexts(user({ organizations: [{ id: 'o', name: 'Acme', role: 'admin' }] }), W)).toEqual(
      expect.arrayContaining(['Alice', 'alice@example.com', 'usr_a', 'Acme', 'admin', 'builtin'])
    );
  });
});

describe('sortUsers', () => {
  it('sorts by a column, both ways, then by email', () => {
    const rows = [user({ id: 'b', name: 'Bob', email: 'b@x' }), user({ id: 'a', name: 'alice', email: 'a@x' })];
    expect(sortUsers(rows, 'user', 'asc', W).map((u) => u.id)).toEqual(['a', 'b']);
    expect(sortUsers(rows, 'user', 'desc', W).map((u) => u.id)).toEqual(['b', 'a']);
    const same = [user({ id: 'z', email: 'z@x' }), user({ id: 'y', email: 'y@x' })];
    expect(sortUsers(same, 'status', 'asc', W).map((u) => u.id)).toEqual(['y', 'z']);
  });

  it('shows an invitation with no date as none, never 1970, and sorts it last either way', () => {
    const undated = user({ id: 'i', kind: 'invitation', email: 'i@x', created_at: null });
    const dated = [user({ id: 'old', email: 'o@x', created_at: '2026-01-01T00:00:00' }), user({ id: 'new', email: 'n@x' })];
    expect(cellValues(undated, 'created', W)).toEqual(['No date']);
    expect(exportRow(undated, W)[EXPORT_COLUMNS.indexOf('created')]).toBe('');
    expect(sortUsers([undated, ...dated], 'created', 'asc', W).map((u) => u.id)).toEqual(['old', 'new', 'i']);
    expect(sortUsers([undated, ...dated], 'created', 'desc', W).map((u) => u.id)).toEqual(['new', 'old', 'i']);
  });
});

describe('export', () => {
  it('has every column, the organizations with their role', () => {
    expect(EXPORT_COLUMNS).toHaveLength(exportRow(user(), W).length);
    expect(
      exportRow(
        user({
          deactivated: true,
          organizations: [{ id: 'o', name: 'Acme', role: 'owner' }],
          roles: [{ kind: 'group', id: 'grp_pa', name: 'Platform admins' }],
        }),
        W
      )
    ).toEqual(['Alice', 'alice@example.com', 'usr_a', 'Signed in', 'yes', 'Acme (owner)', 'Platform admins', expect.any(String), 'builtin']);
  });
});

describe('the person, oneself and the delete confirmation', () => {
  it('opens the person page on the IAM id, nothing without one', () => {
    expect(personHref(user({ principal_id: 'usr_x/y' }))).toBe('/settings/users/usr_x%2Fy');
    expect(personHref(user({ principal_id: null }))).toBeNull();
  });

  it('knows oneself by the Nexus id or the IAM id', () => {
    expect(isSelf(user({ id: 'old-1', principal_id: 'usr_a' }), 'old-1')).toBe(true);
    expect(isSelf(user({ id: 'old-1', principal_id: 'usr_a' }), 'usr_a')).toBe(true);
    expect(isSelf(user(), 'usr_b')).toBe(false);
    expect(isSelf(user(), null)).toBe(false);
  });

  it('deletes once the email is typed back', () => {
    expect(deleteConfirmed(user(), 'alice')).toBe(false);
    expect(deleteConfirmed(user(), ' Alice@Example.com ')).toBe(true);
    expect(deleteConfirmed(user({ email: '' }), '')).toBe(false);
  });
});

describe('words', () => {
  it('give the API detail, else the status', () => {
    expect(errorText(400, { detail: 'You cannot deactivate yourself' })).toBe('You cannot deactivate yourself');
    expect(errorText(422, { detail: [{ msg: 'bad email' }] })).toBe('bad email');
    expect(errorText(404, null)).toEqual(msg('settings.platform.users.notFound'));
    expect(errorText(500, null)).toEqual(msg('settings.platform.api.answered', { status: 500 }));
  });

  it('say what an invitation did', () => {
    const said = inviteSummary({
      user: user({ email: 'new@example.com', status: 'invited' }),
      user_created: true,
      sign_in_email_sent: false,
      provisioning_skipped: false,
      renewed: false,
      warning: 'The provider could not mail them',
    });
    expect(said.map((text) => (typeof text === 'string' ? text : t(text.key, text.values)))).toEqual([
      'new@example.com invited.',
      'Their account was made at the identity provider.',
      'No email could be sent: send them the sign-in link yourself.',
      'The provider could not mail them',
    ]);
  });

  it('say when no account was made at the provider', () => {
    const said = inviteSummary({
      user: user({ email: 'new@example.com', status: 'invited' }),
      user_created: false,
      sign_in_email_sent: true,
      provisioning_skipped: true,
      renewed: false,
      warning: null,
    });
    expect(said.map((text) => (typeof text === 'string' ? text : t(text.key, text.values)))).toEqual([
      'new@example.com invited.',
      'No account was made at the identity provider (you may not create one there). ' +
        'The email tells them to sign in with an account they have there, or to ask an administrator to create one.',
      'A sign-in link was emailed to them.',
    ]);
  });
});
