import { describe, expect, it } from 'vitest';
import { DEFAULT_NAV_ORDER } from '@/lib/sidebar-nav';
import { mergeFeatureFlags } from '@/lib/feature-access';
import {
  desktopOnlyFeatureAt,
  isNavFeaturePath,
  mobileLevelOf,
  NAV_FEATURES,
  navDescriptionKey,
  navEntries,
  navFeature,
  navLabelKey,
  type NavFeatureId,
} from './nav-registry';
import { testTranslator } from '@/i18n/testing';

const OWNER = mergeFeatureFlags('owner', { code: true, work: true, agent_session: true });
const ids = (entries: { id: string }[]) => entries.map((entry) => entry.id);

describe('the navigation registry', () => {
  it('lists each feature once', () => {
    expect(new Set(ids([...NAV_FEATURES])).size).toBe(NAV_FEATURES.length);
  });

  it("builds the dock's list from the features of its default order, and pins Settings under it", () => {
    expect(ids(navEntries('dock', OWNER)).sort()).toEqual([...DEFAULT_NAV_ORDER].sort());
    expect(ids(navEntries('dock-bottom', OWNER))).toEqual(['settings']);
  });

  it("puts Chat, Apps and Files in the phone's bottom bar, in that order (D2)", () => {
    expect(ids(navEntries('phone-tabs', OWNER))).toEqual(['chat', 'apps', 'files']);
  });

  it('offers every other feature a phone opens in More, Settings last', () => {
    expect(ids(navEntries('phone-more', OWNER))).toEqual([
      'home', 'search', 'documents', 'slides', 'sheets', 'maps', 'work', 'agent-sessions', 'orchestrations', 'marketplace', 'code', 'settings',
    ]);
  });

  it('gives each feature its level on a phone (D1)', () => {
    const levels = Object.fromEntries(NAV_FEATURES.map((entry) => [entry.id, entry.mobile]));
    expect(levels).toEqual({
      chat: 'full', files: 'full', search: 'full', settings: 'full',
      apps: 'read', home: 'read', documents: 'read', slides: 'read', sheets: 'read', maps: 'read',
      work: 'read', 'agent-sessions': 'read', orchestrations: 'read', marketplace: 'read',
      code: 'read', ontology: 'desktop-only', graph: 'desktop-only', datasets: 'desktop-only', vectors: 'desktop-only',
    });
    expect(mobileLevelOf('graph')).toBe('desktop-only');
    expect(mobileLevelOf('chat')).toBe('full');
  });

  it('keeps the desktop-only features off the phone, and on the dock', () => {
    const desktopOnly = NAV_FEATURES.filter((entry) => entry.mobile === 'desktop-only').map((entry) => entry.id);
    const onPhone = ids([...navEntries('phone-tabs', OWNER), ...navEntries('phone-more', OWNER)]);
    for (const id of desktopOnly) {
      expect(onPhone).not.toContain(id);
      expect(ids(navEntries('dock', OWNER))).toContain(id);
    }
  });

  it('leaves out on every surface the features the workspace turned off', () => {
    const off = mergeFeatureFlags('owner', { chat: false, search: false, code: false });
    expect(ids(navEntries('phone-tabs', off))).toEqual(['apps', 'files']);
    expect(ids(navEntries('phone-more', off))).not.toContain('search');
    const dock = ids(navEntries('dock', off));
    for (const id of ['chat', 'search', 'code']) expect(dock).not.toContain(id);
  });

  it("follows the role's features: a member has neither Search nor Tasks", () => {
    const member = mergeFeatureFlags('member');
    expect(ids(navEntries('phone-tabs', member))).toEqual(['chat', 'apps', 'files']);
    expect(ids(navEntries('phone-more', member))).toEqual(['home', 'documents', 'slides', 'sheets', 'maps', 'settings']);
  });

  it("finds a feature's pages under the workspace, not a lookalike", () => {
    const graph = navFeature('graph')!;
    expect(isNavFeaturePath(graph, '/workspace/ws-1/graph', 'ws-1')).toBe(true);
    expect(isNavFeaturePath(graph, '/workspace/ws-1/graph/explorer', 'ws-1')).toBe(true);
    expect(isNavFeaturePath(graph, '/workspace/ws-1/graphs', 'ws-1')).toBe(false);
    expect(isNavFeaturePath(graph, '/workspace/ws-2/graph', 'ws-1')).toBe(false);
  });

  it("takes Apps off a phone when the workspace turns it off, not when the role lacks it (#2115)", () => {
    const member = mergeFeatureFlags('member');
    expect(member.apps).toBe(false);
    expect(ids(navEntries('phone-tabs', member, {}))).toEqual(['chat', 'apps', 'files']);
    const off = mergeFeatureFlags('owner', { apps: false });
    expect(ids(navEntries('phone-tabs', off, { apps: false }))).toEqual(['chat', 'files']);
    expect(ids(navEntries('phone-more', off, { apps: false }))).not.toContain('apps');
    // The dock keeps it: a member opens the apps the API lets them open.
    expect(ids(navEntries('dock', off, { apps: false }))).toContain('apps');
  });

  it('names the desktop-only feature of a page, for the gate (#2100)', () => {
    const t = testTranslator();
    const at = (path: string) => {
      const feature = desktopOnlyFeatureAt(path, 'ws-1');
      return feature ? t(navLabelKey(feature.id)) : null;
    };
    // The browser's editor stays on a computer; the repositories open on a phone (below).
    expect(at('/workspace/ws-1/code/workspaces')).toBe('Code');
    expect(at('/workspace/ws-1/graph/explorer')).toBe('Knowledge Graph');
    expect(at('/workspace/ws-1/graph/composer')).toBe('Knowledge Graph');
    expect(at('/workspace/ws-1/ontology/import')).toBe('Ontology');
    expect(at('/workspace/ws-1/datasets/sales/orders')).toBe('Datasets');
    expect(at('/workspace/ws-1/vectors/support')).toBe('Vectors');
    expect(at('/workspace/ws-1/verticals')).toBe('Verticals');
    expect(desktopOnlyFeatureAt('/workspace/ws-1/code/workspaces', 'ws-1')?.icon).toBe(navFeature('code')!.icon);
  });

  it('lets a phone open every other page, and leaves the settings to their layouts', () => {
    const at = (path: string) => desktopOnlyFeatureAt(path, 'ws-1');
    for (const path of ['/workspace/ws-1/chat', '/workspace/ws-1/documents/q3', '/workspace/ws-1/orchestrations',
      '/workspace/ws-1/code', '/workspace/ws-1/code/r/acme/api/pulls/3', '/workspace/ws-1/code/r/acme/api/sessions/new',
      '/workspace/ws-1/settings/general', '/workspace/ws-1/codes', '/workspace/ws-2/code']) {
      expect(at(path), path).toBeNull();
    }
  });

  it('has no entry for the workspaces directory', () => {
    expect(navFeature('workspaces')).toBeUndefined();
    expect(navFeature(null)).toBeUndefined();
    expect(navFeature('chat' satisfies NavFeatureId)?.id).toBe('chat');
  });

  it('names every feature and its tooltip in each catalog', () => {
    for (const locale of ['en', 'fr'] as const) {
      const t = testTranslator(locale);
      for (const entry of NAV_FEATURES) {
        expect(t(navLabelKey(entry.id))).not.toContain('shell.nav');
        expect(t(navDescriptionKey(entry.id))).not.toContain('shell.nav');
      }
    }
    expect(testTranslator('fr')(navLabelKey('graph'))).toBe('Graphe de connaissances');
  });
});
