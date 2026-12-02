import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/stores/auth', () => ({ authFetch: vi.fn() }));

import { selectNotificationsOn, useNotificationsStore } from './notifications';

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

beforeEach(() => {
  useNotificationsStore.setState({ status: 'unknown', counts: null, revision: 0, closedIds: [] });
});

describe('the notifications store', () => {
  it('turns the feature on when the counts answer', async () => {
    const fetcher = vi.fn(async () => json({ open_waits: 2, unread: 3 }));
    await useNotificationsStore.getState().refresh(fetcher);
    expect(fetcher).toHaveBeenCalledWith('/api/notifications/counts', { cache: 'no-store' });
    expect(selectNotificationsOn(useNotificationsStore.getState())).toBe(true);
    expect(useNotificationsStore.getState().counts).toEqual({ open_waits: 2, unread: 3 });
  });

  it('turns it off on a 404', async () => {
    await useNotificationsStore.getState().refresh(vi.fn(async () => json({ detail: 'Not Found' }, 404)));
    expect(useNotificationsStore.getState().status).toBe('off');
  });

  it('keeps what it shows when the read fails', async () => {
    useNotificationsStore.setState({ status: 'on', counts: { open_waits: 1, unread: 0 } });
    await useNotificationsStore.getState().refresh(vi.fn(async () => json({}, 500)));
    expect(useNotificationsStore.getState()).toMatchObject({ status: 'on', counts: { open_waits: 1, unread: 0 } });
  });

  it('says it failed when the first read fails with another answer than 404', async () => {
    await useNotificationsStore.getState().refresh(vi.fn(async () => json({ detail: 'unavailable' }, 503)));
    expect(useNotificationsStore.getState().status).toBe('error');
    // Try again: it answers now.
    await useNotificationsStore.getState().refresh(vi.fn(async () => json({ open_waits: 0, unread: 0 })));
    expect(useNotificationsStore.getState().status).toBe('on');
  });

  it('says it failed when the network is down at the first read', async () => {
    await useNotificationsStore.getState().refresh(vi.fn(async () => Promise.reject(new TypeError('Failed to fetch'))));
    expect(useNotificationsStore.getState().status).toBe('error');
  });

  it('lets no older read overwrite counts set from the server since', async () => {
    let answer: (response: Response) => void = () => undefined;
    const slow = vi.fn(() => new Promise<Response>((resolve) => (answer = resolve)));
    const reading = useNotificationsStore.getState().refresh(slow);
    useNotificationsStore.getState().setCounts({ open_waits: 3, unread: 3 }); // a socket event
    answer(json({ open_waits: 1, unread: 1 }));
    await reading;
    expect(useNotificationsStore.getState().counts).toEqual({ open_waits: 3, unread: 3 });
  });

  it('asks the inbox to read again when the counts changed', async () => {
    useNotificationsStore.setState({ status: 'on', counts: { open_waits: 1, unread: 0 } });
    await useNotificationsStore.getState().refresh(vi.fn(async () => json({ open_waits: 1, unread: 0 })));
    expect(useNotificationsStore.getState().revision).toBe(0);
    await useNotificationsStore.getState().refresh(vi.fn(async () => json({ open_waits: 2, unread: 1 })));
    expect(useNotificationsStore.getState().revision).toBe(1);
  });

  it('drops an answer that arrives after a reset', async () => {
    let answer: (response: Response) => void = () => undefined;
    const pending = useNotificationsStore
      .getState()
      .refresh(() => new Promise<Response>((resolve) => (answer = resolve)));
    useNotificationsStore.getState().reset('off');
    answer(json({ open_waits: 1, unread: 1 }));
    await pending;
    expect(useNotificationsStore.getState()).toMatchObject({ status: 'off', counts: null });
  });
});

describe('waits closed by live events', () => {
  it('keeps their ids for the inbox, each once, and forgets them at a reset', () => {
    const store = useNotificationsStore.getState();
    store.bump('w1');
    store.bump(null);
    store.bump('w2');
    store.bump('w1');
    expect(useNotificationsStore.getState().closedIds).toEqual(['w2', 'w1']);
    expect(useNotificationsStore.getState().revision).toBe(4);
    useNotificationsStore.getState().reset();
    expect(useNotificationsStore.getState().closedIds).toEqual([]);
  });
});
