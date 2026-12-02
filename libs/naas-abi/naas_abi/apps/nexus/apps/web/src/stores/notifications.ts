/**
 * Notifications in this tab: whether the platform offers them (the probe of
 * `GET /api/notifications/counts`: 200 on, 404 off), the counts on the bell, and a
 * revision the open inbox follows to read its lists again. Kept up to date by
 * `NotificationsLive` (root layout): the socket event `notification`, a reconnect,
 * the window's focus. Nothing is persisted.
 */
import { create } from 'zustand';
import { fetchCounts, type Fetcher, type NotificationCounts } from '@/lib/notifications/api';

/** `error`: the first probe failed with another answer than 404 (a 503 when the engine
 *  has no notification service, a 500, no network): the inbox says so and can try again. */
export type NotificationsStatus = 'unknown' | 'on' | 'off' | 'error';

interface NotificationsState {
  status: NotificationsStatus;
  counts: NotificationCounts | null;
  /** Bumped when the inbox's lists changed on the server. */
  revision: number;
  /** The ids of the waits a live event said were closed (the newest few): the inbox
   *  removes them from "Needs you", also from the pages "Load more" brought. */
  closedIds: string[];
  /** Set the counts from the server (an event, a read): the feature is on. */
  setCounts: (counts: NotificationCounts) => void;
  /** The inbox should read its lists again; `closedId`: a wait closed on the server. */
  bump: (closedId?: string | null) => void;
  /** Nothing kept: `unknown` while no one is signed in (yet), `off` during a view. */
  reset: (status?: 'unknown' | 'off') => void;
  /** Read the counts again; a change bumps the revision. */
  refresh: (fetcher?: Fetcher) => Promise<void>;
}

// How many ids of waits closed by live events the store keeps.
const MAX_CLOSED_IDS = 200;

// A reset, or counts set from the server, while a read runs makes its answer stale.
let generation = 0;

const sameCounts = (a: NotificationCounts | null, b: NotificationCounts | null) =>
  a?.open_waits === b?.open_waits && a?.unread === b?.unread;

export const useNotificationsStore = create<NotificationsState>()((set, get) => ({
  status: 'unknown',
  counts: null,
  revision: 0,
  closedIds: [],
  setCounts: (counts) => {
    generation += 1;
    set({ status: 'on', counts });
  },
  bump: (closedId) =>
    set((state) => ({
      revision: state.revision + 1,
      closedIds: closedId ? [...state.closedIds.filter((id) => id !== closedId), closedId].slice(-MAX_CLOSED_IDS) : state.closedIds,
    })),
  reset: (status = 'off') => {
    generation += 1;
    set({ status, counts: null, closedIds: [] });
  },
  refresh: async (fetcher) => {
    const mine = ++generation;
    let counts: NotificationCounts | null;
    try {
      counts = await fetchCounts(fetcher);
    } catch {
      // Offline or failing: keep what is shown; with nothing shown yet, say it failed.
      if (mine === generation && get().status === 'unknown') set({ status: 'error' });
      return;
    }
    if (mine !== generation) return;
    if (counts === null) {
      set({ status: 'off', counts: null });
      return;
    }
    const before = get();
    const changed = before.status === 'on' && !sameCounts(before.counts, counts);
    set((state) => ({ status: 'on', counts, revision: changed ? state.revision + 1 : state.revision }));
  },
}));

/** Whether the bell, the inbox and the Notifications page are shown. */
export const selectNotificationsOn = (state: Pick<NotificationsState, 'status'>) => state.status === 'on';
