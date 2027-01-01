'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { useWebSocket } from '@/contexts/websocket-context';
import type { NotificationEvent } from '@/lib/notifications/api';
import { mayLeave } from '@/lib/leave-guard';
import { itemPath } from '@/lib/notifications/inbox-model';
import { useAuthStore } from '@/stores/auth';
import { useNotificationsStore } from '@/stores/notifications';

/**
 * Keeps the notifications store current, once for the app (root layout, inside the
 * WebSocket provider): probes the feature when someone is signed in, takes the counts
 * from the socket event `notification`, and reads them again on a reconnect and when
 * the window gets the focus back. Off when signed out or during a view. Renders nothing.
 */
export function NotificationsLive() {
  const router = useRouter();
  const signedIn = useAuthStore((state) => state.isAuthenticated && state.user !== null);
  const viewing = useAuthStore((state) => state.view !== null);
  const { socket } = useWebSocket();
  const active = signedIn && !viewing;

  useEffect(() => {
    const store = useNotificationsStore.getState();
    if (!active) {
      store.reset(viewing ? 'off' : 'unknown');
      return;
    }
    void store.refresh();
    const onFocus = () => void useNotificationsStore.getState().refresh();
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [active, viewing]);

  // A click on a push, when the service worker could not navigate this window itself.
  useEffect(() => {
    if (typeof navigator === 'undefined' || !('serviceWorker' in navigator)) return;
    const onMessage = (event: MessageEvent) => {
      if (event.data?.type !== 'notification-click' || typeof event.data.url !== 'string') return;
      let url: URL;
      try {
        url = new URL(event.data.url, window.location.origin);
      } catch {
        return;
      }
      if (url.origin !== window.location.origin) return;
      const path = itemPath(`${url.pathname}${url.search}${url.hash}`);
      if (path) mayLeave(() => router.push(path));
    };
    navigator.serviceWorker.addEventListener('message', onMessage);
    return () => navigator.serviceWorker.removeEventListener('message', onMessage);
  }, [router]);

  useEffect(() => {
    if (!socket || !active) return;
    const onNotification = (event: NotificationEvent) => {
      const store = useNotificationsStore.getState();
      if (event?.counts) store.setCounts(event.counts);
      store.bump(event?.change === 'closed' ? event.id : null);
    };
    // Events may have been missed while disconnected.
    const onConnect = () => {
      const store = useNotificationsStore.getState();
      void store.refresh();
      store.bump();
    };
    socket.on('notification', onNotification);
    socket.on('connect', onConnect);
    return () => {
      socket.off('notification', onNotification);
      socket.off('connect', onConnect);
    };
  }, [socket, active]);

  return null;
}
