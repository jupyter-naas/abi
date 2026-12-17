import { describe, expect, it } from 'vitest';

import { canDeleteSkill, canModifySkill, skillScopesFor } from './skill-permissions';
import { isWorkspaceAdminRole, workspaceAdministration } from './workspace-role';

const skill = (scope: 'user' | 'workspace' | 'organization', userId = 'author') => ({ scope, userId });
const member = { userId: 'author', workspaceAdmin: false, organizationAdmin: false };
const admin = { userId: 'admin', workspaceAdmin: true, organizationAdmin: false };
const orgAdmin = { userId: 'org', workspaceAdmin: true, organizationAdmin: true };

describe('workspace administration', () => {
  it('reads admins from the workspace role', () => {
    expect(isWorkspaceAdminRole('owner')).toBe(true);
    expect(isWorkspaceAdminRole('admin')).toBe(true);
    expect(isWorkspaceAdminRole('member')).toBe(false);
    expect(isWorkspaceAdminRole(undefined)).toBe(false);
  });

  it('counts the platform admin and the organization admins as workspace admins', () => {
    expect(workspaceAdministration({ workspaceRole: 'member' })).toEqual({
      workspaceAdmin: false,
      organizationAdmin: false,
    });
    expect(workspaceAdministration({ workspaceRole: 'admin', organizationRole: 'member' })).toEqual({
      workspaceAdmin: true,
      organizationAdmin: false,
    });
    expect(workspaceAdministration({ workspaceRole: null, organizationRole: 'admin' })).toEqual({
      workspaceAdmin: true,
      organizationAdmin: true,
    });
    expect(workspaceAdministration({ workspaceRole: 'viewer', platformAdmin: true })).toEqual({
      workspaceAdmin: true,
      organizationAdmin: true,
    });
  });
});

describe('skill permissions', () => {
  it('offers each scope to whoever administers it', () => {
    expect(skillScopesFor(member)).toEqual(['user']);
    expect(skillScopesFor(admin)).toEqual(['user', 'workspace']);
    expect(skillScopesFor(orgAdmin)).toEqual(['user', 'workspace', 'organization']);
  });

  it('never offers to narrow a shared skill to a personal one', () => {
    expect(skillScopesFor(orgAdmin, 'workspace')).toEqual(['workspace', 'organization']);
    expect(skillScopesFor(admin, 'organization')).toEqual(['workspace', 'organization']);
    expect(skillScopesFor(member, 'workspace')).toEqual(['workspace']);
    expect(skillScopesFor(member, 'user')).toEqual(['user']);
  });

  it('lets a member change only their personal skills', () => {
    expect(canModifySkill(skill('user'), member)).toBe(true);
    expect(canModifySkill(skill('user', 'other'), member)).toBe(false);
    // Even a shared skill they wrote before members lost the right.
    expect(canModifySkill(skill('workspace'), member)).toBe(false);
    expect(canModifySkill(skill('workspace', 'other'), admin)).toBe(true);
    expect(canModifySkill(skill('user', 'other'), admin)).toBe(false);
  });

  it('keeps organization skills to the organization admins', () => {
    expect(canModifySkill(skill('organization', 'other'), admin)).toBe(false);
    expect(canModifySkill(skill('organization', 'other'), orgAdmin)).toBe(true);
  });

  it('lets the author take a shared skill back', () => {
    expect(canDeleteSkill(skill('workspace'), member)).toBe(true);
    expect(canDeleteSkill(skill('workspace', 'other'), member)).toBe(false);
    expect(canDeleteSkill(skill('workspace', 'other'), admin)).toBe(true);
  });
});
