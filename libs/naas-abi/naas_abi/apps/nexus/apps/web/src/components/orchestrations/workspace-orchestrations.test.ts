// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createElement, type ReactNode } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';

const asked = vi.hoisted(() => [] as string[]);
vi.mock('@/stores/auth', async (original) => ({
  ...(await original<typeof import('@/stores/auth')>()),
  authFetch: vi.fn((url: string) => {
    asked.push(url);
    const body = url.includes('/failures')
      ? { since: '', count: 0, more: false, runs: [] }
      : { project: 'zen', jobs: [], sources: {} };
    return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
  }),
}));

import {
  WorkspaceOrchestrationsProvider,
  useOrchestrationsOverview,
  useWorkspaceOrchestrations,
} from './workspace-orchestrations';

function Badge() {
  useWorkspaceOrchestrations();
  return null;
}

function Panel() {
  useOrchestrationsOverview();
  return null;
}

function Page({ children }: { children: ReactNode }) {
  return createElement(WorkspaceOrchestrationsProvider, { workspaceId: 'ws-1', enabled: true }, children);
}

const overviews = () => asked.filter((url) => /\/orchestrations(\?|$)/.test(url)).length;
const failures = () => asked.filter((url) => url.includes('/orchestrations/failures')).length;

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  asked.length = 0;
});

describe('WorkspaceOrchestrationsProvider', () => {
  it("polls the failures on every page, the overview only while something shows it", async () => {
    mounted = await mount(Page, { children: createElement(Badge) });
    await mounted.flush();
    expect(failures()).toBeGreaterThan(0);
    expect(overviews()).toBe(0);
  });

  it('reads the overview once the sidebar panel or the page shows it', async () => {
    mounted = await mount(Page, { children: [createElement(Badge, { key: 'b' }), createElement(Panel, { key: 'p' })] });
    await mounted.flush();
    expect(overviews()).toBe(1);
  });
});
