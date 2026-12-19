// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const world = vi.hoisted(() => ({ path: '/workspace/ws-1/home', pushed: [] as string[] }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: (href: string) => world.pushed.push(href), prefetch: () => undefined }),
  usePathname: () => world.path,
}));

import { useWorkspaceStore } from '@/stores/workspace';
import { rememberFeaturePath } from '@/lib/feature-return-path';
import type { WorkspaceFeatureFlags } from '@/lib/feature-access';
import { MobileBottomNav } from './mobile-bottom-nav';

let mounted: Mounted | null = null;

function inWorkspace(featureFlags?: WorkspaceFeatureFlags, role = 'owner') {
  useWorkspaceStore.setState({
    workspaces: [{ id: 'ws-1', name: 'Ops', organizationId: 'acme', currentUserRole: role, featureFlags }] as never,
    currentWorkspaceId: 'ws-1',
  });
}

async function show(onMoreToggle: () => void = () => undefined) {
  mounted = await mount(MobileBottomNav, { moreOpen: false, onMoreToggle });
}

const tabs = () => [...(mounted?.host.querySelectorAll('button') ?? [])].map((button) => button.textContent);
const tab = (label: string) =>
  [...(mounted?.host.querySelectorAll('button') ?? [])].find((button) => button.textContent === label) ?? null;

async function tap(label: string): Promise<string | undefined> {
  await mounted?.click(tab(label));
  return world.pushed.at(-1);
}

beforeEach(() => inWorkspace({ code: true }));

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  world.path = '/workspace/ws-1/home';
  world.pushed = [];
  window.sessionStorage.clear();
});

describe('the phone bottom nav', () => {
  it('shows Chat, Apps, Files and More, in that order: Code is desktop-only', async () => {
    await show();
    expect(tabs()).toEqual(['Chat', 'Apps', 'Files', 'More']);
  });

  it('opens each feature on its default page when nothing is remembered', async () => {
    await show();
    expect(await tap('Apps')).toBe('/workspace/ws-1/apps');
    expect(await tap('Files')).toBe('/workspace/ws-1/files');
    expect(await tap('Chat')).toBe('/workspace/ws-1/chat');
  });

  it('marks the tab of the page shown', async () => {
    world.path = '/workspace/ws-1/files/browse';
    await show();
    expect(tab('Files')?.getAttribute('aria-current')).toBe('page');
    expect(tab('Chat')?.getAttribute('aria-current')).toBeNull();
  });

  it('reopens the page a feature was left on in this tab', async () => {
    rememberFeaturePath('ws-1', 'files', '/workspace/ws-1/files?view=recent&path=reports');
    rememberFeaturePath('ws-1', 'apps', '/workspace/ws-1/apps?open=crm');
    await show();
    expect(await tap('Files')).toBe('/workspace/ws-1/files?view=recent&path=reports');
    expect(await tap('Apps')).toBe('/workspace/ws-1/apps?open=crm');
  });

  it("does not bring another workspace's page into this one", async () => {
    rememberFeaturePath('ws-2', 'files', '/workspace/ws-2/files?view=recent');
    await show();
    expect(await tap('Files')).toBe('/workspace/ws-1/files');
  });

  it("goes back to the top of the feature that is already shown", async () => {
    rememberFeaturePath('ws-1', 'files', '/workspace/ws-1/files?view=recent');
    world.path = '/workspace/ws-1/files';
    await show();
    expect(await tap('Files')).toBe('/workspace/ws-1/files');
  });

  it('hides the features the workspace turned off', async () => {
    inWorkspace({ chat: false, files: false });
    await show();
    expect(tabs()).toEqual(['Apps', 'More']);
  });

  it('drops Apps when the workspace turns it off, as a member without it keeps it (#2115)', async () => {
    inWorkspace({ apps: false });
    await show();
    expect(tabs()).toEqual(['Chat', 'Files', 'More']);
    await mounted?.unmount();
    inWorkspace(undefined, 'member');
    await show();
    expect(tabs()).toEqual(['Chat', 'Apps', 'Files', 'More']);
  });

  it('toggles the More sheet without navigating', async () => {
    const onMoreToggle = vi.fn();
    await show(onMoreToggle);
    await mounted?.click(tab('More'));
    expect(onMoreToggle).toHaveBeenCalledTimes(1);
    expect(world.pushed).toEqual([]);
  });
});
