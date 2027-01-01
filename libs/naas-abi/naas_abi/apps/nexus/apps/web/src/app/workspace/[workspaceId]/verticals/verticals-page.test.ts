// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const world = vi.hoisted(() => ({ offered: true }));
vi.mock('@/hooks/use-feature', () => ({ useFeature: (key: string) => key === 'agent_session' && world.offered }));
vi.mock('next/navigation', () => ({ useParams: () => ({ workspaceId: 'ws-1' }) }));
vi.mock('@/components/verticals/agent-panel', () => ({ AgentPanel: () => null }));

import VerticalsPage from './page';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

it('links to the agent sessions only for a person who may use them', async () => {
  for (const offered of [true, false]) {
    world.offered = offered;
    mounted = await mount(VerticalsPage, {});
    expect(mounted.host.querySelector('a[href="/workspace/ws-1/agent-sessions"]') !== null).toBe(offered);
    expect(mounted.host.querySelector('a[href="/workspace/ws-1/code/pulls"]')).not.toBeNull();
    await mounted.unmount();
  }
});
