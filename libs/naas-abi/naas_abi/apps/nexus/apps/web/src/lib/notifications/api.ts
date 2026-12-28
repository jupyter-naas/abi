/**
 * Notifications: the inbox, the counts on the bell, the preferences and the push
 * devices, through /api/notifications (services/notifications in the API). Every
 * route answers 404 when the platform does not offer the feature: the web then
 * shows no bell, no inbox and no Notifications page.
 *
 * Each call takes an injectable fetcher (`authFetch` by default), so tests need
 * no network.
 */
import { msg, TextError, type Message, type Text } from '@/i18n/message';
import { authFetch } from '@/stores/auth';

export type NotificationCategory = 'needs_you' | 'agent_finished' | 'mentions' | 'security';

export const NOTIFICATION_CATEGORIES: readonly NotificationCategory[] = [
  'needs_you',
  'agent_finished',
  'mentions',
  'security',
];

export type NotificationItem = {
  id: string;
  category: NotificationCategory;
  title: string;
  body: string;
  /** A Nexus path, or "" when the item opens nothing. */
  link: string;
  workspace_id: string | null;
  workspace_name: string | null;
  /** A wait the recipient may close. */
  closable: boolean;
  /** Not closed. */
  open: boolean;
  unread: boolean;
  created_at: string;
  updated_at: string;
  read_at: string | null;
  closed_at: string | null;
};

export type NotificationCounts = { open_waits: number; unread: number };

/** `needs_you`: open waits, oldest first. `recent`: every other item, newest first. */
export type InboxList = 'needs_you' | 'recent';

export type InboxPage = { items: NotificationItem[]; cursor: string | null };

/** What the socket event `notification` carries: no text, the counts after the change. */
export type NotificationEvent = {
  change: 'created' | 'updated' | 'read' | 'closed';
  id: string | null;
  counts: NotificationCounts;
};

export type CategoryPreference = {
  id: NotificationCategory;
  label: string;
  wait: boolean;
  email: boolean;
  push: boolean;
};

export type PushDevice = {
  id: string;
  label: string;
  added_at: string;
  last_success_at: string | null;
  failures: number;
  /** Subscribed with an older key: push must be turned on again. */
  stale: boolean;
  /** This browser's subscription. */
  current: boolean;
};

export type Fetcher = (url: string, options?: RequestInit) => Promise<Response>;

const BASE = '/api/notifications';
export const PAGE_SIZE = 50;

/** What the API said went wrong, in words for the user. `off`: the feature is not offered. */
export class NotificationsError extends TextError {
  readonly status: number;

  constructor(text: Text, status: number) {
    super(text);
    this.name = 'NotificationsError';
    this.status = status;
  }

  get off(): boolean {
    return this.status === 404;
  }
}

async function failure(response: Response, fallback: Message): Promise<NotificationsError> {
  let detail = '';
  try {
    const body = await response.json();
    if (typeof body?.detail === 'string') detail = body.detail;
  } catch {
    // no JSON body
  }
  return new NotificationsError(detail || fallback, response.status);
}

const JSON_HEADERS = { 'Content-Type': 'application/json' };

async function read<T>(response: Response, fallback: Message): Promise<T> {
  if (!response.ok) throw await failure(response, fallback);
  return (await response.json()) as T;
}

/** The counts, or null when the platform does not offer notifications (404). */
export async function fetchCounts(fetcher: Fetcher = authFetch): Promise<NotificationCounts | null> {
  const response = await fetcher(`${BASE}/counts`, { cache: 'no-store' });
  if (response.status === 404) return null;
  return read<NotificationCounts>(response, msg('shell.notifications.errors.load'));
}

export async function fetchInboxPage(
  list: InboxList,
  cursor: string | null = null,
  fetcher: Fetcher = authFetch,
): Promise<InboxPage> {
  const params = new URLSearchParams({ list, limit: String(PAGE_SIZE) });
  if (cursor) params.set('cursor', cursor);
  const response = await fetcher(`${BASE}?${params}`, { cache: 'no-store' });
  return read<InboxPage>(response, msg('shell.notifications.errors.load'));
}

export async function markRead(
  target: { ids: string[] } | { all: true },
  fetcher: Fetcher = authFetch,
): Promise<{ changed: number; counts: NotificationCounts }> {
  const response = await fetcher(`${BASE}/read`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(target),
  });
  return read(response, msg('shell.notifications.errors.markRead'));
}

export async function closeWait(id: string, fetcher: Fetcher = authFetch): Promise<NotificationItem> {
  const response = await fetcher(`${BASE}/${encodeURIComponent(id)}/close`, { method: 'POST' });
  return read(response, msg('shell.notifications.errors.close'));
}

export async function sendTest(fetcher: Fetcher = authFetch): Promise<NotificationItem> {
  const response = await fetcher(`${BASE}/test`, { method: 'POST' });
  return read(response, msg('account.notifications.devices.errors.test'));
}

export async function fetchPreferences(fetcher: Fetcher = authFetch): Promise<CategoryPreference[]> {
  const response = await fetcher(`${BASE}/preferences`, { cache: 'no-store' });
  const body = await read<{ categories: CategoryPreference[] }>(response, msg('account.notifications.errors.load'));
  return body.categories;
}

export async function savePreferences(
  categories: CategoryPreference[],
  fetcher: Fetcher = authFetch,
): Promise<CategoryPreference[]> {
  const payload: Record<string, { email: boolean; push: boolean }> = {};
  for (const category of categories) payload[category.id] = { email: category.email, push: category.push };
  const response = await fetcher(`${BASE}/preferences`, {
    method: 'PUT',
    headers: JSON_HEADERS,
    body: JSON.stringify({ categories: payload }),
  });
  const body = await read<{ categories: CategoryPreference[] }>(response, msg('account.notifications.errors.save'));
  return body.categories;
}

/** The key push subscriptions are made with (base64url). Null when push is not configured (503). */
export async function fetchVapidKey(fetcher: Fetcher = authFetch): Promise<string | null> {
  const response = await fetcher(`${BASE}/vapid-public-key`, { cache: 'no-store' });
  if (response.status === 503) return null;
  const body = await read<{ key: string }>(response, msg('account.notifications.devices.errors.key'));
  return body.key;
}

/** The user's devices; `endpoint` (this browser's subscription) marks the current one. */
export async function fetchDevices(
  endpoint: string | null = null,
  fetcher: Fetcher = authFetch,
): Promise<PushDevice[]> {
  const query = endpoint ? `?${new URLSearchParams({ endpoint })}` : '';
  const response = await fetcher(`${BASE}/devices${query}`, { cache: 'no-store' });
  const body = await read<{ devices: PushDevice[] }>(response, msg('account.notifications.devices.errors.load'));
  return body.devices;
}

export type SubscriptionPayload = {
  endpoint: string;
  keys: { p256dh: string; auth: string };
  label: string;
};

export async function registerDevice(
  payload: SubscriptionPayload,
  fetcher: Fetcher = authFetch,
): Promise<PushDevice> {
  const response = await fetcher(`${BASE}/devices`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
  });
  return read(response, msg('account.notifications.devices.errors.turnOn'));
}

export async function removeDevice(id: string, fetcher: Fetcher = authFetch): Promise<void> {
  const response = await fetcher(`${BASE}/devices/${encodeURIComponent(id)}`, { method: 'DELETE' });
  if (!response.ok) throw await failure(response, msg('account.notifications.devices.errors.remove'));
}
