import { describe, expect, it } from 'vitest';

import { parseOrgSettingsRoute } from './org-settings-route';

describe('parseOrgSettingsRoute', () => {
  it('shows the settings list on the bare settings route', () => {
    expect(parseOrgSettingsRoute('/organizations/org-1/settings')).toEqual({
      isOrgSettingsRoute: true,
      orgId: 'org-1',
      isDetail: false,
      section: null,
      knownSection: null,
    });
  });

  it('opens a detail section for a settings slug', () => {
    expect(parseOrgSettingsRoute('/organizations/org-1/settings/branding')).toEqual({
      isOrgSettingsRoute: true,
      orgId: 'org-1',
      isDetail: true,
      section: 'branding',
      knownSection: 'branding',
    });
  });

  it('labels the general section', () => {
    expect(parseOrgSettingsRoute('/organizations/abc/settings/general')).toEqual({
      isOrgSettingsRoute: true,
      orgId: 'abc',
      isDetail: true,
      section: 'general',
      knownSection: 'general',
    });
  });

  it('labels the users section (not admins)', () => {
    expect(parseOrgSettingsRoute('/organizations/org-1/settings/users')).toEqual({
      isOrgSettingsRoute: true,
      orgId: 'org-1',
      isDetail: true,
      section: 'users',
      knownSection: 'users',
    });
  });

  it('keeps the users section on a member profile page', () => {
    expect(
      parseOrgSettingsRoute('/organizations/org-1/settings/users/user-abc')
    ).toMatchObject({
      isOrgSettingsRoute: true,
      orgId: 'org-1',
      isDetail: true,
      section: 'users',
      knownSection: 'users',
    });
  });

  it('labels the Access sections, a policy’s and a group’s page too', () => {
    expect(parseOrgSettingsRoute('/organizations/org-1/settings/policies')).toEqual({
      isOrgSettingsRoute: true,
      orgId: 'org-1',
      isDetail: true,
      section: 'policies',
      knownSection: 'policies',
    });
    expect(parseOrgSettingsRoute('/organizations/org-1/settings/policies/builtin.owner')).toMatchObject({
      section: 'policies',
      knownSection: 'policies',
    });
    expect(parseOrgSettingsRoute('/organizations/org-1/settings/groups/grp_1')).toMatchObject({
      section: 'groups',
      knownSection: 'groups',
    });
  });

  it('ignores a trailing slash on the index', () => {
    expect(parseOrgSettingsRoute('/organizations/org-1/settings/')).toEqual({
      isOrgSettingsRoute: true,
      orgId: 'org-1',
      isDetail: false,
      section: null,
      knownSection: null,
    });
  });

  it('stops at a query string or fragment', () => {
    expect(parseOrgSettingsRoute('/organizations/org-1/settings/billing?tab=plans').section).toBe(
      'billing'
    );
    expect(
      parseOrgSettingsRoute('/organizations/org-1/settings/workspaces#list').knownSection
    ).toBe('workspaces');
  });

  it('still labels hidden sections for deep links', () => {
    expect(parseOrgSettingsRoute('/organizations/org-1/settings/domains').knownSection).toBe('domains');
    expect(parseOrgSettingsRoute('/organizations/org-1/settings/services').knownSection).toBe('services');
    expect(parseOrgSettingsRoute('/organizations/org-1/settings/billing').knownSection).toBe('billing');
  });

  it('does not claim the organizations picker or tenant portal', () => {
    expect(parseOrgSettingsRoute('/organizations').isOrgSettingsRoute).toBe(false);
    expect(parseOrgSettingsRoute('/org/acme/auth/login').isOrgSettingsRoute).toBe(false);
  });

  it('treats a missing pathname as no route at all', () => {
    expect(parseOrgSettingsRoute(null).isOrgSettingsRoute).toBe(false);
    expect(parseOrgSettingsRoute(undefined).isOrgSettingsRoute).toBe(false);
  });
});
