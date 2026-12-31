// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { StartSessionLink } from './start-session-link';

const world = vi.hoisted(() => ({ offered: true, profiles: {} as Record<string, { usable: boolean }> }));
vi.mock('@/hooks/use-feature', () => ({ useFeature: (key: string) => key === 'agent_session' && world.offered }));
vi.mock('./workspace-agent-sessions', () => ({ useWorkspaceAgentSessions: () => ({ profiles: world.profiles }) }));

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  world.offered = true;
  world.profiles = {};
});

async function href(): Promise<string | null> {
  mounted = await mount(StartSessionLink, { workspaceId: 'w1', repoId: 'acme/app', branch: 'feat/x', className: '' });
  return mounted.host.querySelector('a')?.getAttribute('href') ?? null;
}

describe('StartSessionLink', () => {
  it('opens the form of the repository on the branch', async () => {
    expect(await href()).toBe('/workspace/w1/code/r/acme/app/sessions/new?branch=feat%2Fx');
  });

  it('shows nothing where agent sessions are not offered to the person', async () => {
    world.offered = false;
    expect(await href()).toBeNull();
  });

  it('shows nothing when no profile is theirs to use', async () => {
    world.profiles = { a: { usable: false } };
    expect(await href()).toBeNull();
    await mounted!.unmount();
    world.profiles = { a: { usable: false }, b: { usable: true } };
    expect(await href()).not.toBeNull();
  });
});
