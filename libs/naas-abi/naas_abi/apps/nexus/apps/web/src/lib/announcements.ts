/**
 * Announcements (#2366): the messages an administrator shows in a banner at the top of Nexus
 * (`services/announcements`). The banner reads what is on for the page; the settings page of each
 * level writes them. The API decides who sees and who writes.
 */
import { readApiError } from '@/app/settings/lib/page-helpers';
import { msg, TextError, type Message } from '@/i18n/message';
import { authFetch } from '@/stores/auth';

export const ANNOUNCEMENT_TYPES = ['info', 'warning', 'critical'] as const;
export type AnnouncementType = (typeof ANNOUNCEMENT_TYPES)[number];
/** "scheduled", "live" and "ended" follow from the dates. */
export type AnnouncementState = 'draft' | 'scheduled' | 'live' | 'ended' | 'withdrawn';

/** What the banner shows. */
export type CurrentAnnouncement = {
  id: string;
  /** Sent back when it is closed. */
  revision: number;
  type: AnnouncementType;
  title: string;
  /** Markdown: bold, italics and links only. */
  message: string;
  ends_at: string;
};

/** What the settings page lists. */
export type Announcement = {
  id: string;
  type: AnnouncementType;
  title: string;
  message: string;
  starts_at: string | null;
  ends_at: string;
  state: AnnouncementState;
  published_at: string | null;
  author: string | null;
  created_at: string;
};

export type AnnouncementContent = Pick<Announcement, 'type' | 'title' | 'message' | 'starts_at' | 'ends_at'>;

/** As `service.py` checks them. */
export const MAX_TITLE = 120;
export const MAX_MESSAGE = 1000;

/** Where an announcement is written: the level of the settings page. */
export type AnnouncementPlace =
  | { level: 'platform' }
  | { level: 'organization'; id: string }
  | { level: 'workspace'; id: string };

export function announcementsPath(place: AnnouncementPlace): string {
  if (place.level === 'platform') return '/api/platform/announcements';
  const holder = place.level === 'organization' ? 'organizations' : 'workspaces';
  return `/api/${holder}/${encodeURIComponent(place.id)}/announcements`;
}

/** The workspace or the organization a page belongs to: whose announcements it shows, with the platform's. */
export function announcementScope(pathname: string | null | undefined): string {
  const workspace = /^(?:\/org\/[^/]+)?\/workspace\/([^/?#]+)/.exec(pathname ?? '');
  if (workspace) return `workspace_id=${workspace[1]}`;
  const organization = /^\/organizations\/([^/?#]+)/.exec(pathname ?? '');
  return organization ? `organization_id=${organization[1]}` : '';
}

/** What is on for a page (`announcementScope`), the most severe first; null when it cannot be read. */
export async function readCurrentAnnouncements(scope: string): Promise<CurrentAnnouncement[] | null> {
  try {
    const response = await authFetch(`/api/announcements/current${scope ? `?${scope}` : ''}`);
    if (!response.ok) return null;
    const { announcements } = (await response.json()) as { announcements?: CurrentAnnouncement[] };
    return Array.isArray(announcements) ? announcements : null;
  } catch {
    return null;
  }
}

async function send(path: string, method: 'POST' | 'PUT' | 'DELETE', failed: Message, body?: unknown): Promise<Response> {
  const response = await authFetch(path, {
    method,
    ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  });
  if (!response.ok) throw new TextError(await readApiError(response, failed));
  return response;
}

/** Hide one from the signed-in person, on every device, until it reads differently. */
export async function closeAnnouncement({ id, revision }: CurrentAnnouncement): Promise<void> {
  await send(`/api/announcements/${encodeURIComponent(id)}/close`, 'POST', msg('shell.announcements.closeFailed'), {
    revision,
  });
}

// -- the settings page ------------------------------------------------------------

const CHANGED = 'nexus-announcements-changed';

/** Another announcement is on, or one no longer is: the banner of this browser reads again. */
export function announcementsChanged(): void {
  window.dispatchEvent(new Event(CHANGED));
}

export function onAnnouncementsChanged(listener: () => void): () => void {
  window.addEventListener(CHANGED, listener);
  return () => window.removeEventListener(CHANGED, listener);
}

/** Every announcement written at a place, the newest first. Throws a `TextError`. */
export async function listAnnouncements(place: AnnouncementPlace): Promise<Announcement[]> {
  const response = await authFetch(announcementsPath(place), {}, { settingsCache: false });
  if (!response.ok) throw new TextError(await readApiError(response, msg('settings.announcements.loadFailed')));
  return ((await response.json()) as { announcements: Announcement[] }).announcements;
}

const FAILED = msg('settings.announcements.saveFailed');

/** Write a new draft (no `id`) or replace the content of one. Throws a `TextError`. */
export async function saveAnnouncement(
  place: AnnouncementPlace,
  id: string | null,
  content: AnnouncementContent,
): Promise<Announcement> {
  const base = announcementsPath(place);
  const response = id
    ? await send(`${base}/${encodeURIComponent(id)}`, 'PUT', FAILED, content)
    : await send(base, 'POST', FAILED, content);
  return (await response.json()) as Announcement;
}

export type AnnouncementMove = 'publish' | 'withdraw';

/** Show it to its people, or take it back. Throws a `TextError`. */
export async function moveAnnouncement(place: AnnouncementPlace, id: string, move: AnnouncementMove): Promise<void> {
  await send(`${announcementsPath(place)}/${encodeURIComponent(id)}/${move}`, 'POST', FAILED);
}

/** Drafts only. Throws a `TextError`. */
export async function deleteAnnouncement(place: AnnouncementPlace, id: string): Promise<void> {
  await send(`${announcementsPath(place)}/${encodeURIComponent(id)}`, 'DELETE', FAILED);
}
