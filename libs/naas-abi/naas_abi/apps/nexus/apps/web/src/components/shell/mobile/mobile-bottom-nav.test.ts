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
  it('opens each feature on its default page when nothing is remembered', async () => {
    await show();
    expect(await tap('Apps')).toBe('/workspace/ws-1/apps');
    expect(await tap('Code')).toBe('/workspace/ws-1/code');
    expect(await tap('Files')).toBe('/workspace/ws-1/files');
    expect(await tap('Chat')).toBe('/workspace/ws-1/chat');
  });

  it('reopens the page a feature was left on in this tab', async () => {
    rememberFeaturePath('ws-1', 'files', '/workspace/ws-1/files?view=recent&path=reports');
    rememberFeaturePath('ws-1', 'apps', '/workspace/ws-1/apps?open=crm');
    rememberFeaturePath('ws-1', 'code', '/workspace/ws-1/code/repos/demo');
    await show();
    expect(await tap('Files')).toBe('/workspace/ws-1/files?view=recent&path=reports');
    expect(await tap('Apps')).toBe('/workspace/ws-1/apps?open=crm');
    expect(await tap('Code')).toBe('/workspace/ws-1/code/repos/demo');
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
    inWorkspace({ code: false, files: false });
    await show();
    expect(tab('Files')).toBeNull();
    expect(tab('Code')).toBeNull();
    expect(tab('Chat')).not.toBeNull();
  });

  it('toggles the More sheet without navigating', async () => {
    const onMoreToggle = vi.fn();
    await show(onMoreToggle);
    await mounted?.click(tab('More'));
    expect(onMoreToggle).toHaveBeenCalledTimes(1);
    expect(world.pushed).toEqual([]);
  });
});
