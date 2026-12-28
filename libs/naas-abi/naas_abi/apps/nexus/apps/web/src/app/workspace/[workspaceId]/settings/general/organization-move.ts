/**
 * Moving a workspace to another organization from Workspace › General (#1860), on the API of
 * #1859: `GET /api/workspaces/{id}/move?organization_id=` (the plan) and `POST …/move`.
 *
 * Who may move it: the platform admin, or an owner or admin of the workspace's organization and
 * of the one it goes to. The field offers the organizations the caller administers (every listed
 * one for the platform admin); with none to go to, it stays read-only. The API decides in the
 * end: a refusal is shown as it says it.
 */

import { msg, type Message, type Text } from '@/i18n/message';
import { authFetch } from '@/stores/auth';

const ADMIN_ROLES = new Set(['owner', 'admin']);

export interface MoveOrganization {
  id: string;
  name?: string | null;
  slug?: string | null;
  currentUserRole?: string | null;
}

export interface MoveChoice {
  id: string;
  label: string;
}

const labelOf = (org: MoveOrganization) => org.name?.trim() || org.slug?.trim() || org.id;

function administers(org: MoveOrganization | undefined): boolean {
  return !!org && ADMIN_ROLES.has((org.currentUserRole ?? '').toLowerCase());
}

/**
 * The organizations the workspace may be moved to by the caller, A to Z: none when the caller
 * may not move it (not an admin of its organization, or it is in none and the caller is not the
 * platform admin).
 */
export function moveTargets(
  organizations: MoveOrganization[],
  workspace: { organizationId?: string | null },
  platformAdmin: boolean
): MoveChoice[] {
  const own = workspace.organizationId || null;
  if (!platformAdmin) {
    if (!own || !administers(organizations.find((org) => org.id === own))) return [];
  }
  return organizations
    .filter((org) => org.id !== own && (platformAdmin || administers(org)))
    .map((org) => ({ id: org.id, label: labelOf(org) }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

/** What the plan lists, as the API sends it (`MovePlan.to_dict()`). */
export interface MovePlan {
  workspace_id: string;
  to_organization: string;
  from_organization: string | null;
  workspace_name: string | null;
  allowed: boolean;
  blockers: string[];
  dropped: { section: string; item: string }[];
  trimmed: { section: string; item: string }[];
  detached: { policy_id: string; policy_name: string; principal_id: string; scope: string }[];
  invitations: { id: string; email: string; whole: boolean }[];
  skills_kept: { id: string; name: string }[];
  analytics_history: boolean;
  active_views: number;
  /** Who reaches the workspace only through their role in its organization: the move takes it
   * from them, unless it keeps them as members (`moveWorkspace`'s `keep`). */
  losing?: LosingPerson[];
}

/** Someone the move takes out of the workspace (`MovePlan.losing`). */
export interface LosingPerson {
  user_id: string;
  name: string | null;
  email: string | null;
  role: string;
}

/** A person of `losing`, as the confirmation names them: name and email, and their role there. */
export function losingLabel(person: LosingPerson, fromLabel: string): Message {
  const who = person.name?.trim() || person.email?.trim() || person.user_id;
  const email = person.name?.trim() && person.email?.trim() ? person.email.trim() : '';
  return msg('settings.workspace.general.move.losingPerson', {
    who,
    email,
    hasEmail: email ? 'yes' : 'no',
    role: person.role,
    organization: fromLabel,
  });
}

/** The answer of the plan or of the move: the plan, or why it is refused (the API's words, or ours). */
export type MoveAnswer<T> = { ok: true; value: T } | { ok: false; reason: string; message: Text };

const BLOCKERS = [
  'forbidden',
  'unknown_workspace',
  'unknown_organization',
  'same_organization',
  'organization_not_ready',
  'move_failed',
] as const;
type Blocker = (typeof BLOCKERS)[number];
const isBlocker = (reason: string): reason is Blocker => (BLOCKERS as readonly string[]).includes(reason);

export function blockerMessage(reason: string): Message {
  return msg(`settings.workspace.general.move.blockers.${isBlocker(reason) ? reason : 'other'}`);
}

async function answer<T>(response: Response): Promise<MoveAnswer<T>> {
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    // An answer with no body: its status says enough.
  }
  if (response.ok) return { ok: true, value: body as T };
  const detail = (body as { detail?: { reason?: string; message?: string } | string } | null)?.detail;
  const reason = typeof detail === 'object' && detail?.reason ? detail.reason : 'move_failed';
  const message = typeof detail === 'object' && detail?.message ? detail.message : blockerMessage(reason);
  return { ok: false, reason, message };
}

const movePath = (workspaceId: string) => `/api/workspaces/${encodeURIComponent(workspaceId)}/move`;

/** The plan of moving the workspace to `organizationId`: changes nothing. */
export async function fetchMovePlan(workspaceId: string, organizationId: string): Promise<MoveAnswer<MovePlan>> {
  const query = new URLSearchParams({ organization_id: organizationId });
  try {
    return answer<MovePlan>(await authFetch(`${movePath(workspaceId)}?${query}`, { cache: 'no-store' }));
  } catch {
    return { ok: false, reason: 'move_failed', message: msg('settings.workspace.general.move.planFailed') };
  }
}

/**
 * Move it. The permission cache and every kept resource answer are cleared by `authFetch`.
 * `keep`: of the plan's `losing`, the user ids kept as members of the workspace (left out: the
 * API keeps every one of them). No mail is sent to them.
 */
export async function moveWorkspace(
  workspaceId: string,
  organizationId: string,
  keep?: string[]
): Promise<MoveAnswer<{ from_organization: string | null; to_organization: string; kept?: string[] }>> {
  const body: { organization_id: string; keep?: string[] } = { organization_id: organizationId };
  if (keep) body.keep = keep;
  try {
    return answer(
      await authFetch(movePath(workspaceId), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
    );
  } catch {
    return { ok: false, reason: 'move_failed', message: blockerMessage('move_failed') };
  }
}

/** One section of the confirmation: a heading and its lines; empty sections are left out. */
export interface PlanSection {
  key: string;
  title: Message;
  lines: Text[];
}

/** A line naming what the move drops: the section's name (`move.item`'s select), then the item. */
const itemLine = (item: { section: string; item: string }): Message =>
  msg('settings.workspace.general.move.item', { section: item.section, item: item.item });

/** What the confirmation shows of a plan, in the order a reader weighs it. */
export function planSections(plan: MovePlan, fromLabel: string): PlanSection[] {
  const from = { organization: fromLabel };
  const sections: PlanSection[] = [
    {
      key: 'dropped',
      title: msg('settings.workspace.general.move.sections.dropped', from),
      lines: plan.dropped.map(itemLine),
    },
    {
      key: 'trimmed',
      title: msg('settings.workspace.general.move.sections.trimmed'),
      lines: plan.trimmed.map(itemLine),
    },
    {
      key: 'detached',
      title: msg('settings.workspace.general.move.sections.detached', from),
      lines: [...new Set(plan.detached.map((d) => d.policy_name || d.policy_id))],
    },
    {
      key: 'invitations',
      title: msg('settings.workspace.general.move.sections.invitations'),
      lines: plan.invitations.map((i) =>
        i.whole ? i.email : msg('settings.workspace.general.move.invitationKept', { email: i.email, organization: fromLabel })
      ),
    },
    {
      key: 'kept',
      title: msg('settings.workspace.general.move.sections.kept', from),
      lines: [
        ...plan.skills_kept.map((s) => msg('settings.workspace.general.move.skill', { name: s.name })),
        ...(plan.analytics_history ? [msg('settings.workspace.general.move.analyticsHistory')] : []),
      ],
    },
    {
      key: 'views',
      title: msg('settings.workspace.general.move.sections.views'),
      lines: plan.active_views > 0
        ? [msg('settings.workspace.general.move.viewSessions', { count: plan.active_views })]
        : [],
    },
  ];
  return sections.filter((section) => section.lines.length > 0);
}

/** What to read again after a move, so every view shows the workspace in its new organization. */
export interface MoveRefresh {
  fetchWorkspaces: () => Promise<unknown> | unknown;
  fetchOrganizations: () => Promise<unknown> | unknown;
  invalidatePermissions: () => void;
}

export async function refreshAfterMove(refresh: MoveRefresh): Promise<void> {
  // `authFetch` clears it on the POST (`changesPermissions`); cleared here too, so the refresh
  // never hangs on that list. The Settings navigation reads its permissions through it.
  refresh.invalidatePermissions();
  await Promise.all([refresh.fetchWorkspaces(), refresh.fetchOrganizations()]);
}
