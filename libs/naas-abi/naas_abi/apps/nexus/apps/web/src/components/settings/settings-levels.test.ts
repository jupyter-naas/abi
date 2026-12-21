import { describe, expect, it } from 'vitest';
import { accountSettingsNav } from '@/app/account/lib/nav';
import { testTranslator } from '@/i18n/testing';
import { orgSettingsNavForRole, type OrgSettingsSlug } from '@/app/organizations/[orgId]/settings/lib/nav';
import { visiblePlatformSettingsGroups as visibleGroups, type PlatformActions } from '@/app/settings/lib/nav';
import { EN_PLATFORM_NAV_TEXT } from '@/app/settings/lib/nav.testkit';

// The Platform column's names in English, as a page under the English catalog shows them.
const visiblePlatformSettingsGroups = (actions: PlatformActions) => visibleGroups(actions, EN_PLATFORM_NAV_TEXT);
import { labelSettingsGroups, SETTINGS_GROUPS } from '@/components/shell/settings-nav';
import type { Text } from '@/i18n/message';
import {
  activeSettingsHref,
  currentSettingsLevel,
  settingsLevels,
  settingsTabs,
  type SettingsLevelsInput,
} from './settings-levels';

const tAccount = testTranslator('en');
// The workspace's groups with their English names, as `useSettingsLevels` passes them.
const WORKSPACE_GROUPS = labelSettingsGroups(SETTINGS_GROUPS, {
  group: (id) => tAccount(`shell.settingsNav.groups.${id}`),
  item: (id) => tAccount(`shell.settingsNav.items.${id}`),
});
const member: SettingsLevelsInput = {
  account: accountSettingsNav((id) => tAccount(`shell.accountNav.${id}`)),
  workspace: null,
  organization: null,
  otherOrganizations: [],
  platform: [],
};

const orgLabel = (slug: OrgSettingsSlug) => tAccount(`settings.organization.nav.sections.${slug}`);
/** A level's, a group's or a tab's label in English (a message of the catalog, or a label as given). */
const en = (text: Text | null | undefined) =>
  text == null ? null : typeof text === 'string' ? text : tAccount(text.key as never, text.values as never);
const titles = (input: SettingsLevelsInput) => settingsLevels(input).map((level) => en(level.label));
const labels = (input: SettingsLevelsInput, id: string) =>
  settingsLevels(input)
    .find((level) => level.id === id)
    ?.groups.flatMap((group) => group.links.map((link) => link.label)) ?? [];

const all: SettingsLevelsInput = {
  ...member,
  workspace: { id: 'ws-1', name: 'Support', groups: WORKSPACE_GROUPS },
  organization: { id: 'acme', name: 'Acme', items: orgSettingsNavForRole('admin', { label: orgLabel, access: { actions: { 'iam:ListPolicies': true, 'iam:ListGroups': true } } }), current: true },
  platform: visiblePlatformSettingsGroups({ 'nexus:ReadSystem': true, 'nexus:ListUsers': true }),
};

describe('the levels of Settings', () => {
  it('says what every page is for, at every level: its link\'s hover tip, one short line', () => {
    const everything: SettingsLevelsInput = {
      ...all,
      otherOrganizations: [{ id: 'globex', name: 'Globex' }],
      platform: visiblePlatformSettingsGroups({
        'nexus:ReadSystem': true,
        'nexus:ListUsers': true,
        'nexus:ListDrives': true,
        'iam:ListPolicies': true,
        'iam:ListGroups': true,
        'iam:ListPrincipals': true,
        'iam:ListManifests': true,
        'iam:Explain': true,
      }),
    };
    const links = settingsLevels(everything).flatMap((level) =>
      level.groups.flatMap((group) => group.links.map((link) => ({ level: level.id, ...link })))
    );
    expect(links.filter((link) => !link.description).map((link) => `${link.level} › ${link.label}`)).toEqual([]);
    const en = testTranslator('en');
    for (const link of links) {
      const description = en(link.description!.key as never, link.description!.values as never);
      expect(description.length, `${link.level} › ${link.label}`).toBeLessThanOrEqual(80);
      expect(description.endsWith('.'), `${link.level} › ${link.label}`).toBe(false);
    }
  });

  it('shows a member their account alone', () => {
    expect(titles(member)).toEqual(['Account']);
  });

  it('goes from the widest level to the narrowest, each with only what the caller opens', () => {
    expect(titles(all)).toEqual(['Platform', 'Organization', 'Workspace', 'Account']);
    expect(labels(all, 'organization')).toContain('Users');
    expect(labels(all, 'platform')).toEqual(expect.arrayContaining(['General', 'Organizations', 'Users', 'Orchestrations']));
    expect(labels(all, 'platform')).not.toContain('Roles & permissions');
    expect(labels(all, 'organization')).toEqual(expect.arrayContaining(['Users', 'Policies', 'Groups']));
    expect(labels(all, 'organization')).not.toContain('Roles & permissions');
  });

  it('puts the organization’s Access pages under their own heading, after its pages, then its Features', () => {
    const organization = settingsLevels(all).find((level) => level.id === 'organization');
    expect(organization?.groups.map((group) => en(group.label))).toEqual([null, 'Access', 'Features']);
    expect(organization?.groups[2].links.map((link) => [link.label, link.href])).toEqual([
      ['Agents', '/organizations/acme/settings/agents'],
      ['Apps', '/organizations/acme/settings/apps'],
      ['Datasets', '/organizations/acme/settings/datasets'],
      ['Files', '/organizations/acme/settings/files'],
      ['Models', '/organizations/acme/settings/models'],
      ['Ontologies', '/organizations/acme/settings/ontologies'],
      ['Orchestrations', '/organizations/acme/settings/orchestrations'],
      ['Search', '/organizations/acme/settings/search'],
      ['Vectors', '/organizations/acme/settings/vectors'],
    ]);
    expect(organization?.groups[1].links.map((link) => [link.label, link.href])).toEqual([
      ['Policies', '/organizations/acme/settings/policies'],
      ['Features', '/organizations/acme/settings/features'],
      ['Core Services', '/organizations/acme/settings/core-services'],
      ['Modules', '/organizations/acme/settings/modules'],
    ]);
    // Groups sit with the people, right under Users.
    const own = organization?.groups[0].links.map((link) => link.label) ?? [];
    expect(own.slice(own.indexOf('Users'), own.indexOf('Users') + 2)).toEqual(['Users', 'Groups']);
  });

  it('keeps every group of the platform, each under its heading, Layers and Diagrams in System', () => {
    const platform = settingsLevels(all).find((level) => level.id === 'platform');
    expect(platform?.groups.map((group) => en(group.label))).toEqual([null, 'Access', 'Features', 'System', 'Observability', 'Resources', 'Data']);
    expect(platform?.groups[1].links.map((link) => link.label)).toEqual(['Features', 'Core Services', 'Modules']);
    expect(platform?.groups[2].links.map((link) => link.label)).toEqual([
      'Agents',
      'Apps',
      'Datasets',
      'Files',
      'Models',
      'Ontologies',
      'Orchestrations',
      'Search',
      'Vectors',
    ]);
    expect(platform?.groups[3].links.map((link) => link.label)).toEqual(expect.arrayContaining(['Layers', 'Diagrams']));
    const usersOnly = settingsLevels({ ...member, platform: visiblePlatformSettingsGroups({ 'nexus:ListUsers': true }) });
    expect(usersOnly[0].groups).toMatchObject([{ label: null, links: [{ label: 'Users' }] }]);
  });

  it('roots the workspace pages at the workspace, its later groups named under the level', () => {
    const [workspace] = settingsLevels({ ...member, workspace: { id: 'ws-1', groups: WORKSPACE_GROUPS } });
    expect(workspace.groups.map((group) => en(group.label))).toEqual([null, 'Access', 'Features']);
    expect(workspace.groups[0].links[0].href).toBe('/workspace/ws-1/settings/general');
    expect(workspace.index).toBe('/workspace/ws-1/settings');
  });

  it('leaves a level out when the caller opens nothing there', () => {
    const input: SettingsLevelsInput = {
      ...member,
      workspace: { id: 'ws-1', groups: [{ id: 'general', label: 'General', items: [] }] },
      organization: { id: 'acme', name: 'Acme', items: [], current: true },
      platform: [{ label: 'Administration', items: [] }],
    };
    expect(titles(input)).toEqual(['Account']);
  });

  it('links the other organizations when the caller opens several, the tab staying unnamed', () => {
    const input: SettingsLevelsInput = {
      ...member,
      organization: { id: 'acme', name: 'Acme', items: orgSettingsNavForRole('admin', { label: orgLabel, access: null }), current: true },
      otherOrganizations: [{ id: 'beta', name: 'Beta' }],
    };
    const organization = settingsLevels(input).find((level) => level.id === 'organization');
    expect(en(organization?.label)).toBe('Organization');
    expect(en(organization?.groups.at(-1)?.label)).toBe('Other organizations');
    expect(organization?.groups.at(-1)).toMatchObject({
      links: [{ label: 'Beta', href: '/organizations/beta/settings' }],
    });
  });

  it('calls the tab Organization whichever organization it opens', () => {
    const items = orgSettingsNavForRole('admin', { label: orgLabel, access: null });
    const elsewhere = { ...member, organization: { id: 'acme', name: 'Acme', items, current: false } };
    const here = { ...member, organization: { id: 'acme', name: 'Acme', items, current: true } };
    expect(titles(elsewhere)).toEqual(['Organization', 'Account']);
    expect(titles(here)).toEqual(['Organization', 'Account']);
  });

  it('lists the organizations when none is the page\'s or the workspace\'s', () => {
    const input = { ...member, otherOrganizations: [{ id: 'acme', name: 'Acme' }, { id: 'beta', name: 'Beta' }] };
    expect(titles(input)).toEqual(['Organizations', 'Account']);
  });

  it('marks the link a page is, or is under, the longest first', () => {
    const levels = settingsLevels({ ...member, workspace: { id: 'ws-1', groups: WORKSPACE_GROUPS } });
    expect(activeSettingsHref(levels, '/workspace/ws-1/settings/agents/a-1')).toBe('/workspace/ws-1/settings/agents');
    expect(activeSettingsHref(levels, '/account/profile?tab=x')).toBe('/account/profile');
    expect(activeSettingsHref(levels, '/workspace/ws-1/chat')).toBeNull();
  });
});

describe('the level the column lists', () => {
  it('is the page\'s', () => {
    const levels = settingsLevels(all);
    expect(currentSettingsLevel(levels, '/settings/system/orchestrations')?.id).toBe('platform');
    expect(currentSettingsLevel(levels, '/organizations/acme/settings/members')?.id).toBe('organization');
    expect(currentSettingsLevel(levels, '/workspace/ws-1/settings/agents')?.id).toBe('workspace');
    expect(currentSettingsLevel(levels, '/account')?.id).toBe('account');
  });

  it('is the only level there is, on a page the caller may not open', () => {
    expect(currentSettingsLevel(settingsLevels(member), '/settings/users')?.id).toBe('account');
  });

  it('is none on a page whose level the caller does not open, among several', () => {
    const levels = settingsLevels({ ...all, platform: [] });
    expect(currentSettingsLevel(levels, '/settings/users')).toBeNull();
  });
});

describe('the tabs of Settings', () => {
  const nothingVisited = () => null;

  it('are none with one level', () => {
    expect(settingsTabs(settingsLevels(member), '/account/profile', { lastVisited: nothingVisited })).toEqual([]);
  });

  it('are the levels, widest first, the page\'s marked and staying on the page', () => {
    const tabs = settingsTabs(settingsLevels(all), '/settings/system/orchestrations', { lastVisited: nothingVisited });
    expect(tabs.map((tab) => [en(tab.label), tab.href, tab.active])).toEqual([
      ['Platform', '/settings/system/orchestrations', true],
      ['Organization', '/organizations/acme/settings/general', false],
      ['Workspace', '/workspace/ws-1/settings/general', false],
      ['Account', '/account/profile', false],
    ]);
    // The organization and the workspace are named in their tabs.
    expect(tabs.map((tab) => tab.name ?? null)).toEqual([null, 'Acme', 'Support', null]);
  });

  it('open a level where the caller left it, while that is still one of its pages', () => {
    const visited: Record<string, string> = {
      workspace: '/workspace/ws-1/settings/agents/a-1',
      account: '/account',
      organization: '/organizations/gone/settings/members',
    };
    const tabs = settingsTabs(settingsLevels(all), '/settings/general', {
      lastVisited: (level) => visited[level] ?? null,
    });
    expect(Object.fromEntries(tabs.map((tab) => [tab.id, tab.href]))).toMatchObject({
      workspace: '/workspace/ws-1/settings/agents/a-1',
      account: '/account/profile',
      organization: '/organizations/acme/settings/general',
    });
  });

});
