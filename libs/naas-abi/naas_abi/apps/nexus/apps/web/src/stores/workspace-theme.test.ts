// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiWorkspaces = vi.hoisted(() => ({ value: [] as Record<string, unknown>[] }));

// GET /api/workspaces answers the workspaces below; keep the test off the network.
vi.mock('./auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./auth')>()),
  hasSession: () => true,
  authFetch: vi.fn(async () => ({ ok: true, json: async () => apiWorkspaces.value })),
}));

import { shellBrandColors } from '@/components/shell/shell-brand';
import { workspaceOrPlatformColors } from '@/lib/platform-colors';
import { useWorkspaceStore } from './workspace';

const TENANT = { primary_color: '#ff5500', accent_color: '#112233' };

async function readWorkspace(fields: Record<string, unknown>) {
  apiWorkspaces.value = [{ id: 'ws-1', name: 'Workspace', ...fields }];
  await useWorkspaceStore.getState().fetchWorkspaces();
  const workspace = useWorkspaceStore.getState().workspaces.find((w) => w.id === 'ws-1');
  if (!workspace) throw new Error('workspace not read');
  return workspace;
}

beforeEach(() => {
  useWorkspaceStore.setState({ workspaces: [], currentWorkspaceId: null });
});

describe("a workspace's accent as read from the API", () => {
  it.each([
    ['empty', ''],
    ['blank', '  '],
    ['null', null],
  ])('is unset when %s, so the workspace primary stands in for it', async (_label, accent) => {
    const workspace = await readWorkspace({ primary_color: '#16a34a', accent_color: accent });
    expect(workspace.theme.accentColor).toBeUndefined();
    expect(shellBrandColors(workspace)).toEqual({ primary: '#16a34a', accent: '#16a34a' });
    expect(workspaceOrPlatformColors(workspace.theme, TENANT)).toEqual({ primary: '#16a34a', accent: '#16a34a' });
  });

  it('is the workspace accent when it has one', async () => {
    const workspace = await readWorkspace({ primary_color: '#16a34a', accent_color: '#a855f7' });
    expect(shellBrandColors(workspace)).toEqual({ primary: '#16a34a', accent: '#a855f7' });
  });
});
