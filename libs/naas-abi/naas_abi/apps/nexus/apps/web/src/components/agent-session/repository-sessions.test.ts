// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSession } from '@/lib/agent-sessions/types';
import { RepositorySessions } from './repository-sessions';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const session = (id: string, over: Partial<AgentSession> = {}) =>
  ({
    id, title: `Work ${id}`, state: 'idle', profile_id: 'p', workspace_id: 'w1', repository: 'acme/app', branch: 'feat/x', open_requests: [],
    created_at: '2026-12-30T10:00:00Z', last_activity_at: '2026-12-30T10:00:00Z', ...over,
  }) as unknown as AgentSession;

async function shown(list: ReturnType<typeof vi.fn>, branch = '') {
  mounted = await mount(RepositorySessions, {
    workspaceId: 'w1',
    repoId: 'acme/app',
    branch,
    api: { list } as unknown as AgentSessionsApi,
    sessionHref: (id: string) => `/s/${id}`,
  });
  await mounted.flush();
  return mounted.host;
}

describe('RepositorySessions', () => {
  it('asks for this repository only, and shows what happens and the branch, in groups', async () => {
    const list = vi.fn(async () => ({ items: [session('a', { state: 'waiting' }), session('b')], cursor: null }));
    const host = await shown(list);
    expect(list).toHaveBeenCalledWith(expect.objectContaining({ workspaceId: 'w1', repository: 'acme/app', branch: undefined }));
    const rows = [...host.querySelectorAll<HTMLAnchorElement>('[data-session-id]')];
    expect(rows.map((r) => r.getAttribute('href'))).toEqual(['/s/a', '/s/b']);
    for (const words of ['Waits for you', 'Work a', 'feat/x']) expect(rows[0].textContent).toContain(words);
    expect([...host.querySelectorAll('h2')].map((name) => name.textContent)).toEqual(['Needs you', 'Earlier']);
  });

  it('keeps the sessions of one branch', async () => {
    const list = vi.fn(async () => ({ items: [], cursor: null }));
    const host = await shown(list, 'feat/x');
    expect(list).toHaveBeenCalledWith(expect.objectContaining({ branch: 'feat/x' }));
    expect(host.textContent).toContain('You have no agent session on this branch');
  });

  it('reads the next page on demand', async () => {
    const list = vi.fn(async ({ cursor }: { cursor?: string }) =>
      cursor ? { items: [session('b')], cursor: null } : { items: [session('a')], cursor: 'c1' },
    );
    const host = await shown(list);
    await mounted!.click([...host.querySelectorAll('button')].find((x) => x.textContent === 'Load more')!);
    await mounted!.flush();
    expect(host.querySelectorAll('[data-session-id]')).toHaveLength(2);
    expect(host.textContent).not.toContain('Load more');
  });

  it('says that the list could not be read, never that it is empty', async () => {
    const list = vi.fn().mockRejectedValueOnce(new Error('no')).mockResolvedValue({ items: [session('a')], cursor: null });
    const host = await shown(list);
    expect(host.textContent).toContain('The sessions could not be read');
    expect(host.textContent).not.toContain('You have no agent session');
    await mounted!.click(host.querySelector('[data-action="retry"]'));
    await mounted!.flush();
    expect(host.querySelectorAll('[data-session-id]')).toHaveLength(1);
  });
});
