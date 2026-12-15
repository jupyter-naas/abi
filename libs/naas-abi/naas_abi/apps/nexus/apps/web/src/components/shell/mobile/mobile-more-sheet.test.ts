// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const world = vi.hoisted(() => ({ path: '/workspace/ws-1/home', pushed: [] as string[] }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: (href: string) => world.pushed.push(href), prefetch: () => undefined }),
  usePathname: () => world.path,
}));
// No network: a member's IAM read (Settings access) answers nothing, and never signs out,
// which would clear the Settings memory under a later test.
vi.mock('@/stores/auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/stores/auth')>()),
  authFetch: async () => new Response(null, { status: 404 }),
}));

import { useWorkspaceStore } from '@/stores/workspace';
import { rememberFeaturePath } from '@/lib/feature-return-path';
import { rememberSettingsPath } from '@/lib/settings-scope-path';
import type { WorkspaceFeatureFlags } from '@/lib/feature-access';
import { MobileMoreSheet } from './mobile-more-sheet';

let mounted: Mounted | null = null;

function inWorkspace(featureFlags?: WorkspaceFeatureFlags, role = 'owner') {
  useWorkspaceStore.setState({
    workspaces: [{ id: 'ws-1', name: 'Ops', organizationId: 'acme', currentUserRole: role, featureFlags }] as never,
    currentWorkspaceId: 'ws-1',
  });
}

async function show(onClose: () => void = () => undefined) {
  await mounted?.unmount();
  mounted = await mount(MobileMoreSheet, { open: true, onClose });
  await mounted.flush();
}

// The sheet is a portal on the body.
const labels = () =>
  [...document.querySelectorAll('[role="dialog"][aria-label="More"] .grid button')].map((b) => b.textContent);
const item = (label: string) =>
  [...document.querySelectorAll('[role="dialog"][aria-label="More"] .grid button')].find(
    (button) => button.textContent === label
  ) ?? null;

async function tap(label: string): Promise<string | undefined> {
  await mounted?.click(item(label));
  return world.pushed.at(-1);
}

const ADDED = ['Documents', 'Sheets', 'Orchestrations'];

beforeEach(() => inWorkspace());

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  world.path = '/workspace/ws-1/home';
  world.pushed = [];
  window.sessionStorage.clear();
});

describe('the phone More sheet', () => {
  it('opens each feature on its default page when nothing is remembered', async () => {
    const expected: Record<string, string> = {
      Home: '/workspace/ws-1/home',
      Maps: '/workspace/ws-1/maps',
      Search: '/workspace/ws-1/search',
      Ontology: '/workspace/ws-1/ontology',
      'Knowledge Graph': '/workspace/ws-1/graph/explorer',
      Datasets: '/workspace/ws-1/datasets',
      Slides: '/workspace/ws-1/slides',
      Documents: '/workspace/ws-1/documents',
      Sheets: '/workspace/ws-1/sheets',
      Orchestrations: '/workspace/ws-1/orchestrations',
      Marketplace: '/workspace/ws-1/marketplace',
    };
    for (const [label, href] of Object.entries(expected)) {
      await show();
      expect(await tap(label)).toBe(href);
    }
  });

  it('reopens the page a feature was left on in this tab', async () => {
    const left: [string, Parameters<typeof rememberFeaturePath>[1], string][] = [
      ['Datasets', 'datasets', '/workspace/ws-1/datasets/ds-9?tab=schema'],
      ['Knowledge Graph', 'graph', '/workspace/ws-1/graph/explorer?view=table'],
      ['Ontology', 'ontology', '/workspace/ws-1/ontology?class=Person'],
      ['Documents', 'documents', '/workspace/ws-1/documents/doc-1'],
      ['Sheets', 'sheets', '/workspace/ws-1/sheets?open=sheet-2'],
      ['Orchestrations', 'orchestrations', '/workspace/ws-1/orchestrations?tab=runs'],
    ];
    for (const [, feature, route] of left) rememberFeaturePath('ws-1', feature, route);
    for (const [label, , route] of left) {
      await show();
      expect(await tap(label)).toBe(route);
    }
  });

  it('goes back to the top of the feature already shown', async () => {
    rememberFeaturePath('ws-1', 'documents', '/workspace/ws-1/documents/doc-1');
    world.path = '/workspace/ws-1/documents/doc-1';
    await show();
    expect(await tap('Documents')).toBe('/workspace/ws-1/documents');
  });

  it('closes after opening an entry', async () => {
    const onClose = vi.fn();
    await show(onClose);
    await tap('Documents');
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('offers Documents, Sheets and Orchestrations with their feature', async () => {
    await show();
    expect(labels()).toEqual(expect.arrayContaining(ADDED));
  });

  it('leaves out each of them once its feature is off', async () => {
    for (const label of ADDED) {
      const feature = label.toLowerCase() as keyof WorkspaceFeatureFlags;
      inWorkspace({ [feature]: false });
      await show();
      expect(labels()).not.toContain(label);
      expect(labels()).toEqual(expect.arrayContaining(ADDED.filter((other) => other !== label)));
    }
  });

  it("follows the role's features: a member has Documents and Sheets, not Orchestrations", async () => {
    inWorkspace(undefined, 'member');
    await show();
    expect(labels()).toEqual(expect.arrayContaining(['Documents', 'Sheets']));
    expect(labels()).not.toContain('Orchestrations');
  });

  it('offers Work and Agent sessions only once their opt-in feature is on', async () => {
    await show();
    expect(labels()).not.toContain('Work');
    expect(labels()).not.toContain('Agent sessions');

    inWorkspace({ work: true, agent_session: true });
    const expected: Record<string, string> = {
      Work: '/workspace/ws-1/work',
      'Agent sessions': '/workspace/ws-1/agent-sessions',
    };
    for (const [label, href] of Object.entries(expected)) {
      await show();
      expect(await tap(label)).toBe(href);
    }
  });

  describe('Settings', () => {
    it('opens the list of Settings when no Settings page is remembered', async () => {
      await show();
      expect(await tap('Settings')).toBe('/workspace/ws-1/settings');
    });

    it('reopens the last Settings page, at any level', async () => {
      rememberSettingsPath('/workspace/ws-1/settings/users');
      await show();
      expect(await tap('Settings')).toBe('/workspace/ws-1/settings/users');
      rememberSettingsPath('/organizations/acme/settings/general');
      await show();
      expect(await tap('Settings')).toBe('/organizations/acme/settings/general');
      rememberSettingsPath('/account/profile');
      await show();
      expect(await tap('Settings')).toBe('/account/profile');
    });

    it("does not reopen another workspace's settings from this one", async () => {
      rememberSettingsPath('/workspace/ws-2/settings/users');
      await show();
      expect(await tap('Settings')).toBe('/workspace/ws-1/settings');
    });
  });
});
