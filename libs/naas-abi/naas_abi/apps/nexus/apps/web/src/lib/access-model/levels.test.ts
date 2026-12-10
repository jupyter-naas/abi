import { describe, expect, it } from 'vitest';
import {
  CAPABILITY_GROUPS,
  LEVEL_POLICIES,
  GROUP_KIND_LABELS,
  groupKind,
  groupRank,
  levelPolicyOf,
  levelSummary,
  orgAdminsGroupName,
  orgPeopleGroupName,
  workspaceAdminsGroupName,
  workspaceGroupName,
} from './levels';

const W = 'abi:nexus:organization/acme/nexus:workspace/ws-1';
const O = 'abi:nexus:organization/acme';
const group = (name: string, over: Record<string, unknown> = {}) => ({ name, owner_scope: 'abi:', ...over });

describe('the names of the access model (S2, #1585)', () => {
  it('names the groups made with each container', () => {
    expect(workspaceGroupName('Sales')).toBe('Sales workspace');
    expect(workspaceAdminsGroupName('Sales')).toBe('Sales admins');
    expect(orgAdminsGroupName('Acme')).toBe('Acme admins');
    expect(orgPeopleGroupName('Acme')).toBe('Acme people');
  });

  it('has three generic level policies, written once', () => {
    expect(LEVEL_POLICIES.map((p) => p.name)).toEqual(['Viewer access', 'Member access', 'Workspace admin access']);
    expect(levelPolicyOf({ name: 'Member access' })?.level).toBe('member');
    expect(levelPolicyOf({ name: 'Sales access' })).toBeNull();
  });

  it('says in plain words what each level policy grants', () => {
    expect(levelSummary('viewer')).toMatch(/read/i);
    expect(levelSummary('viewer')).toMatch(/no model/i);
    expect(levelSummary('member')).toMatch(/chat/);
    expect(levelSummary('member')).toMatch(/member model set/);
    expect(levelSummary('admin')).toMatch(/every model/i);
  });

  it('lists the two capability groups', () => {
    expect(CAPABILITY_GROUPS.map((c) => c.name)).toEqual(['Workflow runners', 'Models · all']);
  });
});

describe('what a group is', () => {
  it('reads the markers first', () => {
    expect(groupKind(group('Anything', { level_group: true }))).toBe('level');
    expect(groupKind(group('Anything', { membership_of: W, owner_scope: W }))).toBe('workspace');
    expect(groupKind(group('Anything', { membership_of: O, owner_scope: O }))).toBe('people');
  });

  it('else its name and owner', () => {
    expect(groupKind(group('Members'))).toBe('level');
    expect(groupKind(group('Viewers'))).toBe('level');
    expect(groupKind(group('Sales workspace', { owner_scope: W }))).toBe('workspace');
    expect(groupKind(group('Sales admins', { owner_scope: W }))).toBe('workspace-admins');
    expect(groupKind(group('Acme admins', { owner_scope: O }))).toBe('org-admins');
    expect(groupKind(group('Acme people', { owner_scope: O }))).toBe('people');
    expect(groupKind(group('Workflow runners', { owner_scope: O }))).toBe('capability');
    expect(groupKind(group('Models · all'))).toBe('capability');
    expect(groupKind(group('Platform admins'))).toBe('platform-admins');
    // The platform's "Workspace admins" (every "<W> admins" and "<O> admins" person).
    expect(groupKind(group('Workspace admins'))).toBe('workspace-admins');
    expect(groupKind(group('Data team', { owner_scope: W }))).toBe('custom');
    // "Members" owned by a workspace is someone's own group, not the level.
    expect(groupKind(group('Members', { owner_scope: W }))).toBe('custom');
  });

  it("reads an organization's own level groups and the platform's models groups (#905)", () => {
    // A level is an organization's: its "Members" and "Viewers" are owned by it.
    expect(groupKind(group('Members', { owner_scope: O }))).toBe('level');
    expect(groupKind(group('Viewers', { owner_scope: O }))).toBe('level');
    // The platform's groups of before hold the models of each level only.
    expect(groupKind(group('Member models'))).toBe('models');
    expect(groupKind(group('Viewer models'))).toBe('models');
    expect(GROUP_KIND_LABELS.models).toBe('Level models');
  });

  it('ranks the model groups before custom ones: platform admins, levels, admins, workspaces, people, capabilities', () => {
    const kinds = ['custom', 'capability', 'people', 'workspace', 'workspace-admins', 'org-admins', 'models', 'level', 'platform-admins'] as const;
    expect([...kinds].sort((a, b) => groupRank(a) - groupRank(b))).toEqual([
      'platform-admins',
      'level',
      'models',
      'org-admins',
      'workspace-admins',
      'workspace',
      'people',
      'capability',
      'custom',
    ]);
  });
});


describe('a level the organization caps (#1690)', () => {
  it('is not offered, the current level kept to be seen', async () => {
    const { withinCeiling } = await import('./access-levels');
    const row = {
      key: 'service:triple_store',
      kind: 'service' as const,
      name: 'triple_store',
      label: 'Triple store',
      level: 'admin' as const,
      choices: ['none', 'read', 'write', 'admin'] as ('none' | 'read' | 'write' | 'admin')[],
      actions: {},
      ceiling: 'read' as const,
    };
    expect(withinCeiling(row).choices).toEqual(['none', 'read', 'admin']);
    expect(withinCeiling({ ...row, level: 'none' }).choices).toEqual(['none', 'read']);
    expect(withinCeiling({ ...row, ceiling: null }).choices).toEqual(row.choices);
  });
});
