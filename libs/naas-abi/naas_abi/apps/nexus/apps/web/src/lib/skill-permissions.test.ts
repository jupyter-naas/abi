import { describe, expect, it } from 'vitest';

import { canDeleteSkill, canModifySkill, isWorkspaceAdminRole, skillScopesFor } from './skill-permissions';

const skill = (scope: 'user' | 'workspace' | 'organization', userId = 'author') => ({ scope, userId });
const member = { userId: 'author', workspaceAdmin: false };
const admin = { userId: 'admin', workspaceAdmin: true };

describe('skill permissions', () => {
  it('reads admins from the workspace role', () => {
    expect(isWorkspaceAdminRole('owner')).toBe(true);
    expect(isWorkspaceAdminRole('admin')).toBe(true);
    expect(isWorkspaceAdminRole('member')).toBe(false);
    expect(isWorkspaceAdminRole(undefined)).toBe(false);
  });

  it('offers a member personal skills only', () => {
    expect(skillScopesFor(member)).toEqual(['user']);
    expect(skillScopesFor(admin)).toEqual(['user', 'workspace', 'organization']);
  });

  it('lets a member change only their personal skills', () => {
    expect(canModifySkill(skill('user'), member)).toBe(true);
    expect(canModifySkill(skill('user', 'other'), member)).toBe(false);
    // Even a shared skill they wrote before members lost the right.
    expect(canModifySkill(skill('workspace'), member)).toBe(false);
    expect(canModifySkill(skill('workspace', 'other'), admin)).toBe(true);
    expect(canModifySkill(skill('user', 'other'), admin)).toBe(false);
  });

  it('lets the author take a shared skill back', () => {
    expect(canDeleteSkill(skill('workspace'), member)).toBe(true);
    expect(canDeleteSkill(skill('workspace', 'other'), member)).toBe(false);
    expect(canDeleteSkill(skill('workspace', 'other'), admin)).toBe(true);
  });
});
