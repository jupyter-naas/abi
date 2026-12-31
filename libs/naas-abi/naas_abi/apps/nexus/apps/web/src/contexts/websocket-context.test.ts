// @vitest-environment jsdom
/** The socket is not opened during a view: the server refuses its handshake (no presence, no room). */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createElement } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { useAuthStore } from '@/stores/auth';

const socket = {
  on: vi.fn(), off: vi.fn(), emit: vi.fn(), connect: vi.fn(), disconnect: vi.fn(),
  io: { opts: {} as { reconnection?: boolean } },
};
const signOut = vi.hoisted(() => vi.fn());
vi.mock('@/lib/sign-out', () => ({ signOut }));
const io = vi.fn(() => socket);
vi.mock('socket.io-client', () => ({ io: (...args: unknown[]) => (io as (...a: unknown[]) => unknown)(...args) }));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getWebsocketPath: () => '/ws/socket.io' }));

import { WebSocketProvider } from './websocket-context';

const USER = { id: 'usr_1', email: 'a@example.com', name: 'A', createdAt: new Date() };
const VIEW = {
  person: { id: 'iam_dave', name: 'Dave' },
  workspace: { id: 'ws-alpha', name: 'Alpha' },
  ends_at: new Date(Date.now() + 900_000).toISOString(),
  groups_from: null,
};

let mounted: Mounted | null = null;
beforeEach(() => {
  io.mockClear();
  socket.on.mockClear();
  socket.connect.mockClear();
  socket.disconnect.mockClear();
  signOut.mockReset();
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  useAuthStore.setState({ user: null, view: null, isAuthenticated: false });
});

const open = () => mount(WebSocketProvider, { children: createElement('div') });

describe('the WebSocket', () => {
  it('opens for a signed-in user', async () => {
    useAuthStore.setState({ user: USER, isAuthenticated: true, view: null });
    mounted = await open();
    expect(io).toHaveBeenCalledOnce();
  });

  it('opens on the WebSocket transport only, with no polling fallback', async () => {
    useAuthStore.setState({ user: USER, isAuthenticated: true, view: null });
    mounted = await open();
    const [url, options] = io.mock.calls[0] as unknown as [string, { path: string; transports: string[] }];
    expect(url).toBe('https://api.example.test');
    expect(options.path).toBe('/ws/socket.io');
    expect(options.transports).toEqual(['websocket']);
  });

  it('is not opened during a view', async () => {
    useAuthStore.setState({ user: USER, isAuthenticated: true, view: VIEW });
    mounted = await open();
    expect(io).not.toHaveBeenCalled();
  });

  it('is closed when a view begins', async () => {
    useAuthStore.setState({ user: USER, isAuthenticated: true, view: null });
    mounted = await open();
    const { act } = await import('react');
    await act(async () => useAuthStore.setState({ view: VIEW }));
    expect(socket.disconnect).toHaveBeenCalled();
  });

  describe('refused for the session', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    async function refused(ended: boolean) {
      signOut.mockResolvedValue(ended);
      useAuthStore.setState({ user: USER, isAuthenticated: true, view: null });
      mounted = await open();
      const [, onError] = socket.on.mock.calls.find(([event]) => event === 'connect_error')!;
      onError(new Error('401 unauthorized'));
      expect(socket.disconnect).toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1_000);
      expect(signOut).toHaveBeenCalledOnce();
      expect(socket.connect).not.toHaveBeenCalled();
    }

    it('connects again later when the session did not end', async () => {
      await refused(false);
      await vi.advanceTimersByTimeAsync(30_000);
      expect(socket.connect).toHaveBeenCalledOnce();
      expect(socket.io.opts.reconnection).toBe(true);
    });

    it('does not when the session ended', async () => {
      await refused(true);
      await vi.advanceTimersByTimeAsync(120_000);
      expect(socket.connect).not.toHaveBeenCalled();
    });

    it('does not once the page has closed it', async () => {
      await refused(false);
      await mounted?.unmount();
      mounted = null;
      await vi.advanceTimersByTimeAsync(120_000);
      expect(socket.connect).not.toHaveBeenCalled();
    });
  });
});
