// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { errorFromBody } from '@/lib/agent-sessions/api';
import { createAgentsStopApi, type AgentsStop, type AgentsStopApi, type LiveAgent } from '@/lib/agent-sessions/stop';

const toast = vi.hoisted(() => vi.fn());
vi.mock('@/components/ui/toast', () => ({ toast }));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { StopAllAgents } from '@/app/settings/system/agents/stop-all';
import { LiveAgents } from './live-agents';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  toast.mockClear();
  document.body.innerHTML = '';
});

const agent = (over: Partial<LiveAgent> = {}): LiveAgent => ({
  id: 's-1',
  owner: 'usr_1',
  owner_name: 'Alice',
  workspace_id: 'ws-1',
  profile_id: 'coder',
  state: 'running',
  created_at: '2026-12-01T09:00:00+00:00',
  last_activity_at: '2026-12-01T09:05:00+00:00',
  task_id: '12',
  ...over,
});
const MAY_RUN: AgentsStop = { stopped: false, by: null, by_name: null, at: null, reason: '', ended: 0 };
const STOPPED: AgentsStop = {
  stopped: true,
  by: 'usr_9',
  by_name: 'Root',
  at: '2026-12-01T09:00:00+00:00',
  reason: 'A leaked key',
  ended: 2,
};
/** The API: it reads what the last change left. */
const api = (over: Partial<AgentsStopApi> = {}, state: AgentsStop = MAY_RUN): AgentsStopApi => ({
  read: vi.fn(async () => state),
  change: vi.fn(async (stopped: boolean) => (state = stopped ? STOPPED : MAY_RUN)),
  live: vi.fn(async () => ({ items: [agent()] })),
  end: vi.fn(async () => agent({ state: 'stopped' })),
  ...over,
});
const text = () => document.body.textContent ?? '';
/** The last button with this label: the dialog's, once it is open. */
const button = (label: string) =>
  [...document.querySelectorAll('button')].filter((b) => b.textContent?.trim() === label).at(-1) ?? null;
const refused = (status: number, body: unknown = null) => vi.fn(async () => Promise.reject(errorFromBody(status, body)));

async function live(fake: AgentsStopApi) {
  mounted = await mount(LiveAgents, { workspaceId: 'ws-1', api: fake });
  await mounted.flush();
  return mounted;
}
async function stopCard(fake: AgentsStopApi) {
  mounted = await mount(StopAllAgents, { api: fake });
  await mounted.flush();
  return mounted;
}

describe('the live agents of a workspace', () => {
  it('lists who runs an agent and ends one after a question', async () => {
    const fake = api();
    const m = await live(fake);
    expect(text()).toContain('Alice');
    expect(text()).toContain('Running');
    expect(text()).toContain('Task 12');

    await m.click(button('End agent'));
    expect(text()).toContain('End the agent of Alice?');
    expect(fake.end).not.toHaveBeenCalled();
    await m.click(button('End agent'));
    await m.flush();

    expect(fake.end).toHaveBeenCalledWith('ws-1', 's-1');
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ tone: 'success' }));
  });

  it('shows nothing when none runs, and when the caller may not', async () => {
    await live(api({ live: vi.fn(async () => ({ items: [] })) }));
    expect(text()).toBe('');
    await mounted?.unmount();
    await live(api({ live: refused(404) }));
    expect(text()).toBe('');
  });

  it('says that it could not read them, and keeps the dialog open when the end fails', async () => {
    await live(api({ live: refused(503) }));
    expect(text()).toContain('could not be read');
    await mounted?.unmount();
    const m = await live(api({ end: refused(503, { detail: { code: 'X', message: 'Try again' } }) }));
    await m.click(button('End agent'));
    await m.click(button('End agent'));
    await m.flush();
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Try again');
    expect(toast).not.toHaveBeenCalled();
  });

  it('takes an agent that ended in between as ended', async () => {
    const m = await live(api({ end: refused(404) }));
    await m.click(button('End agent'));
    await m.click(button('End agent'));
    await m.flush();
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ tone: 'success' }));
  });
});

describe('the stop of all agents', () => {
  it('stops them all after a question, with its reason', async () => {
    const fake = api();
    const m = await stopCard(fake);
    await m.click(button('Stop all agents'));
    expect(text()).toContain('Stop all agents?');
    expect(fake.change).not.toHaveBeenCalled();
    await m.click(button('Stop all agents'));
    await m.flush();

    expect(fake.change).toHaveBeenCalledWith(true, '');
    expect(text()).toContain('Stopped by Root');
    expect(text()).toContain('A leaked key');
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ title: 'All agents are stopped: 2 ended' }));
  });

  it('lets agents start again', async () => {
    const fake = api({}, STOPPED);
    const m = await stopCard(fake);
    expect(button('Stop all agents')).toBeNull();
    await m.click(button('Allow agents again'));
    await m.click(button('Allow agents again'));
    await m.flush();
    expect(fake.change).toHaveBeenCalledWith(false, '');
  });

  it('shows nothing to who may not read it, and still offers the stop when the read fails', async () => {
    await stopCard(api({ read: refused(403) }));
    expect(text()).toBe('');
    await mounted?.unmount();
    await stopCard(api({ read: refused(503) }));
    expect(text()).toContain('could not be read');
    expect(button('Stop all agents')).not.toBeNull();
  });
});

describe('the API of the stop', () => {
  it('sends the workspace and the session in the address, and the stop in the body', async () => {
    const fetchFn = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(MAY_RUN)));
    const client = createAgentsStopApi(fetchFn);
    await client.end('ws 1', 's/1');
    await client.change(true, 'why');
    expect(fetchFn.mock.calls[0][0]).toBe('/api/agent-sessions/live/s%2F1/stop?workspace_id=ws%201');
    expect(fetchFn.mock.calls[1][1]).toMatchObject({ method: 'PUT', body: '{"stopped":true,"reason":"why"}' });
  });
});
