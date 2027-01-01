// @vitest-environment jsdom
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLeaveGuard } from '@/lib/leave-guard';
import { mount, type Mounted } from '@/lib/testing/mount';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }) }));
vi.mock('@/contexts/websocket-context', () => ({ useWebSocket: () => ({ socket: null }) }));
vi.mock('@/lib/notifications/api', async (original) => ({
  ...(await original<typeof import('@/lib/notifications/api')>()),
  fetchInboxPage: async (list: string) => ({ items: list === 'recent' ? [ITEM] : [], cursor: null }),
}));

import { useNotificationsStore } from '@/stores/notifications';
import { Inbox } from './inbox';
import { NotificationBell } from './notification-bell';
import { NotificationsLive } from './notifications-live';

const LINK = '/workspace/ws-1/work/board?task=4';
const ITEM = {
  id: 'n1', category: 'mentions', title: 'Ada wrote to you', body: '', link: LINK, workspace_id: 'ws-1', workspace_name: 'Acme', closable: false,
  open: true, unread: false, created_at: '2026-12-15T10:00:00Z', updated_at: '2026-12-15T10:00:00Z', read_at: null, closed_at: null,
};

let mounted: Mounted | null = null;
let agreed: () => void;
let removeGuard: () => void;
beforeEach(() => {
  push.mockClear();
  agreed = () => undefined;
  // The page has changes that are not saved: it keeps each way out until the person agrees.
  removeGuard = setLeaveGuard((go) => (agreed = go));
});
afterEach(async () => {
  removeGuard();
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
});

describe('a notification asks before it leaves a page with changes', () => {
  it('from an item of the inbox, and from its settings', async () => {
    const onOpen = vi.fn();
    mounted = await mount(Inbox, { onOpen });
    await mounted.waitFor(() => expect(mounted!.host.textContent).toContain('Ada wrote to you'));
    const button = (words: string) => [...mounted!.host.querySelectorAll('button')].find((each) => each.textContent?.includes(words)) ?? null;
    for (const [words, path] of [['Ada wrote to you', LINK], ['Settings', '/account/notifications']]) {
      await mounted.click(button(words));
      expect(push).not.toHaveBeenCalled();
      expect(onOpen).not.toHaveBeenCalled();
      await act(async () => agreed());
      expect(push).toHaveBeenCalledExactlyOnceWith(path);
      expect(onOpen).toHaveBeenCalledOnce();
      push.mockClear();
      onOpen.mockClear();
    }
  });

  it('from the bell of a phone', async () => {
    useNotificationsStore.setState({ status: 'on', counts: { open_waits: 1, unread: 1 } } as never);
    mounted = await mount(NotificationBell, { placement: 'phone' as const });
    await mounted.click(mounted.host.querySelector('[data-testid="notification-bell"]'));
    expect(push).not.toHaveBeenCalled();
    agreed();
    expect(push).toHaveBeenCalledExactlyOnceWith('/inbox');
  });

  it('from a push that the service worker gives to this window', async () => {
    const serviceWorker = new EventTarget();
    vi.stubGlobal('navigator', { serviceWorker });
    mounted = await mount(NotificationsLive, {});
    serviceWorker.dispatchEvent(new MessageEvent('message', { data: { type: 'notification-click', url: LINK } }));
    expect(push).not.toHaveBeenCalled();
    agreed();
    expect(push).toHaveBeenCalledExactlyOnceWith(LINK);
  });
});
