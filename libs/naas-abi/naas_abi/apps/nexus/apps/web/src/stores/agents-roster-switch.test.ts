/**
 * Back on a workspace read earlier (#2064): the store empties the roster it held for another
 * workspace, and forgets when this one was last read, so Settings › Agents shows loading (then
 * the roster, or the failure) rather than "No agents configured" from an earlier read.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { useAgentsStore } from './agents';
import { useAuthStore } from './auth';

beforeEach(() => {
  useAuthStore.setState({
    csrfToken: 'csrf-1',
    isAuthenticated: true,
    user: { id: '1', email: 'test@example.test', name: 'Test', createdAt: new Date() },
  });
  vi.stubGlobal('document', { cookie: '' });
  // The roster read fails: the API is down.
  vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 503 })));
});
afterEach(() => vi.unstubAllGlobals());

describe('the agents store on a workspace switch (#2064)', () => {
  it("forgets when the workspace switched to was read, with the other workspace's roster", async () => {
    useAgentsStore.setState({
      agents: [{ id: 'a-1', name: 'Coach' } as never],
      agentsWorkspaceId: 'ws-b',
      lastFetchedAt: { 'ws-a': 1, 'ws-b': 2 },
    });
    await useAgentsStore.getState().fetchAgents('ws-a');
    const state = useAgentsStore.getState();
    expect(state.agentsWorkspaceId).toBe('ws-a');
    expect(state.agents).toEqual([]);
    // The read failed: nothing says ws-a's roster is known.
    expect(state.lastFetchedAt['ws-a']).toBeUndefined();
    expect(state.lastFetchedAt['ws-b']).toBe(2);
  });
});
