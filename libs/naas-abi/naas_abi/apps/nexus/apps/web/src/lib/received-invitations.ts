// The invitations waiting for the signed-in person's consent (#905): someone who has an
// account and does not belong to an organization yet is asked before they join it. Nothing
// is given until they accept; a decline gives nothing. The API is `/api/invitations/received`.

import { readApiError } from '@/lib/invitations';
import { LEVEL_LABELS, type Level } from '@/lib/people';

export type Fetcher = (url: string, options?: RequestInit) => Promise<Response>;

export type ReceivedInvitation = {
  id: string;
  /** The organization's name; null for a workspace in no organization. */
  organization: string | null;
  workspaces: { name: string; admin: boolean }[];
  /** The level they would have in that organization; null keeps none asked. */
  level: Level | null;
  orgAdmin: boolean;
  invitedBy: string | null;
};

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null);

/** The answer's items; anything that is not one is left out. */
export function readReceivedInvitations(data: unknown): ReceivedInvitation[] {
  const items = (data as { items?: unknown } | null)?.items;
  if (!Array.isArray(items)) return [];
  const found: ReceivedInvitation[] = [];
  for (const raw of items) {
    const item = (raw ?? {}) as Record<string, unknown>;
    const id = text(item.id);
    if (!id) continue;
    const org = item.organization as Record<string, unknown> | null | undefined;
    const inviter = item.invited_by as Record<string, unknown> | null | undefined;
    const workspaces = Array.isArray(item.workspaces) ? item.workspaces : [];
    found.push({
      id,
      organization: org ? (text(org.name) ?? text(org.id)) : null,
      workspaces: workspaces.map((w) => {
        const ws = (w ?? {}) as Record<string, unknown>;
        return { name: text(ws.name) ?? text(ws.id) ?? 'a workspace', admin: ws.admin === true };
      }),
      level: item.level === 'member' || item.level === 'viewer' ? item.level : null,
      orgAdmin: item.org_admin === true,
      invitedBy: inviter ? (text(inviter.name) ?? text(inviter.id)) : null,
    });
  }
  return found;
}

/** "Ada invited you to join Acme as a Member (Research, as its admin; Sales)." */
export function invitationText(invitation: ReceivedInvitation): string {
  const who = invitation.invitedBy ?? 'Someone';
  const where = invitation.organization ?? invitation.workspaces[0]?.name ?? 'an organization';
  const as: string[] = [];
  if (invitation.level) as.push(`a ${LEVEL_LABELS[invitation.level]}`);
  if (invitation.orgAdmin) as.push('an admin of the organization');
  const role = as.length ? ` as ${as.join(' and ')}` : '';
  const workspaces = invitation.workspaces.length
    ? ` (${invitation.workspaces.map((w) => (w.admin ? `${w.name}, as its admin` : w.name)).join('; ')})`
    : '';
  return `${who} invited you to join ${where}${role}${workspaces}.`;
}

export type ReceivedInvitationsApi = {
  list: () => Promise<ReceivedInvitation[]>;
  accept: (id: string) => Promise<void>;
  decline: (id: string) => Promise<void>;
};

async function defaultFetcher(url: string, options?: RequestInit): Promise<Response> {
  const { authFetch } = await import('@/stores/auth');
  return authFetch(url, options);
}

export function createReceivedInvitationsApi(fetcher: Fetcher = defaultFetcher): ReceivedInvitationsApi {
  const base = '/api/invitations/received';
  const answer = async (url: string, fallback: string, method?: string) => {
    const response = await fetcher(url, method ? { method } : undefined);
    if (!response.ok) throw new Error(await readApiError(response, fallback));
    return response.json().catch(() => ({}));
  };
  return {
    async list() {
      return readReceivedInvitations(await answer(base, 'Failed to read your invitations'));
    },
    async accept(id) {
      await answer(`${base}/${encodeURIComponent(id)}/accept`, 'Failed to accept the invitation', 'POST');
    },
    async decline(id) {
      await answer(`${base}/${encodeURIComponent(id)}/decline`, 'Failed to decline the invitation', 'POST');
    },
  };
}
