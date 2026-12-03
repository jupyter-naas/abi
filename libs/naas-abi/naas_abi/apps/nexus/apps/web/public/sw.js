/*
 * Nexus service worker: web push only. Registered when the user turns push on
 * (Account › Notifications), never at page load. No offline cache, no fetch handler.
 *
 * A push carries JSON { title, body, link, id, tag, category }. A click opens its
 * link in a window of this site (the inbox when there is none).
 */

const ICON = '/icons/app/icon-192.png';
const FALLBACK_PATH = '/inbox';

self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});

function readPayload(event) {
  if (!event.data) return {};
  try {
    const data = event.data.json();
    return data && typeof data === 'object' ? data : {};
  } catch (error) {
    return {};
  }
}

const text = (value) => (typeof value === 'string' ? value : '');

self.addEventListener('push', (event) => {
  const data = readPayload(event);
  const title = text(data.title) || 'New notification';
  const id = text(data.id);
  const options = {
    body: text(data.body),
    tag: text(data.tag) || id || undefined,
    data: { link: text(data.link), id },
    icon: ICON,
    badge: ICON,
    renotify: false,
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

/** Only a path of this site: "//host" and "/\host" are other sites to a browser. */
function targetPath(link) {
  if (typeof link !== 'string' || !link.startsWith('/')) return FALLBACK_PATH;
  if (link.startsWith('//') || link.startsWith('/\\')) return FALLBACK_PATH;
  return link;
}

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const data = event.notification.data || {};
  const url = new URL(targetPath(data.link), self.location.origin).href;

  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      const client = windows.find((w) => new URL(w.url).origin === self.location.origin);
      if (!client) {
        await self.clients.openWindow(url);
        return;
      }
      try {
        await client.focus();
      } catch (error) {
        // Focus can be refused (no user activation): still go to the link.
      }
      try {
        if ('navigate' in client) {
          await client.navigate(url);
          return;
        }
      } catch (error) {
        // An uncontrolled window cannot be navigated from here: ask the page.
      }
      client.postMessage({ type: 'notification-click', url });
    })()
  );
});
