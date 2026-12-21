// Invitations through the engine's identity providers, and the IdP groups bound
// to roles: the shapes the API answers, and what the UI says about them.

import { msg, UserError, type Message, type Text } from '@/i18n/message';

export type InviteProvider = {
  name: string;
  display_name: string;
  provisioning: 'builtin' | 'zitadel' | 'keycloak' | 'none' | string;
  // The provider's people are managed in the provider itself, never from here.
  managed_in_provider: boolean;
};

export type InviteProviders = {
  // False: no identity provider is configured and invitations create the
  // account in Nexus, as they always did.
  enabled: boolean;
  default_provider: string | null;
  providers: InviteProvider[];
};

export type Invitation = {
  id: string;
  email: string;
  provider: string;
  organization_id: string | null;
  org_role: string | null;
  workspace_id: string | null;
  workspace_role: string | null;
  invited_by: string | null;
  status: string;
  created_at: string | null;
};

export type GroupBinding = { provider: string; group: string; role: string };

export type GroupBindings = {
  providers: InviteProvider[];
  bindings: GroupBinding[];
  roles: string[];
};

export type InviteScope = 'organizations' | 'workspaces';

export const NO_PROVIDERS: InviteProviders = {
  enabled: false,
  default_provider: null,
  providers: [],
};

export type InviteAnswer =
  | {
      kind: 'invited';
      invitation: Invitation;
      provider: InviteProvider;
      userCreated: boolean;
      emailSent: boolean;
      renewed: boolean;
      // What the provider could not do for them (its own mail), if anything.
      warning: string | null;
    }
  | { kind: 'member' };

/**
 * What an invite route answered. Someone with no account is invited (an
 * `invitation` and the provider); anyone else is added as a member, in the
 * route's older shapes, which also say `status: "invited"` for workspaces.
 */
export function classifyInviteAnswer(data: unknown): InviteAnswer {
  const answer = (data ?? {}) as Record<string, unknown>;
  const invitation = answer.invitation as Invitation | undefined;
  const provider = answer.provider as InviteProvider | undefined;
  if (invitation && typeof invitation === 'object' && provider && typeof provider === 'object') {
    return {
      kind: 'invited',
      invitation,
      provider,
      userCreated: answer.user_created === true,
      emailSent: answer.sign_in_email_sent === true,
      renewed: answer.renewed === true,
      warning: typeof answer.provisioning_warning === 'string' ? answer.provisioning_warning : null,
    };
  }
  return { kind: 'member' };
}

/** The provider an invitation goes through when none is picked: the default, else the first. */
export function defaultInviteProvider(known: InviteProviders): string | undefined {
  if (!known.enabled || known.providers.length === 0) return undefined;
  const preferred = known.providers.find((p) => p.name === known.default_provider);
  return (preferred ?? known.providers[0]).name;
}

/** The `provider` an invite request names: only when there is a choice to make. */
export function providerToSend(known: InviteProviders, picked: string | undefined): string | undefined {
  if (!known.enabled || known.providers.length < 2) return undefined;
  return known.providers.some((p) => p.name === picked) ? picked : defaultInviteProvider(known);
}

/** What the invite dialog tells the admin about the provider before they send. */
export function providerHint(provider: InviteProvider | undefined): Message | null {
  if (!provider) return null;
  return msg(provider.managed_in_provider ? 'invitations.providerHint.managed' : 'invitations.providerHint.builtin', {
    provider: provider.display_name,
  });
}

/** The success message after an invitation for someone with no account. */
export function inviteSuccessMessage(answer: Extract<InviteAnswer, { kind: 'invited' }>): Message {
  const { invitation, provider } = answer;
  return msg(provider.managed_in_provider ? 'invitations.success.managed' : 'invitations.success.direct', {
    renewed: answer.renewed ? 'yes' : 'no',
    email: invitation.email,
    provider: provider.display_name,
    emailed: answer.emailSent ? 'yes' : 'no',
    hasWarning: answer.warning ? 'yes' : 'no',
    warning: answer.warning ?? '',
  });
}

/** The roles an invitation carries, for a list ("Organization admin", "Workspace member"),
 *  joined with " · " where they are shown; none: an empty list. */
export function invitationRoles(invitation: Invitation): Message[] {
  const roles: Message[] = [];
  if (invitation.org_role) roles.push(msg('invitations.roles.organization', { role: invitation.org_role }));
  if (invitation.workspace_role) roles.push(msg('invitations.roles.workspace', { role: invitation.workspace_role }));
  return roles;
}

// -- API ----------------------------------------------------------------------------

async function api(url: string, options: RequestInit = {}): Promise<Response> {
  const { authFetch } = await import('@/stores/auth');
  return authFetch(url, options);
}

/** What the API said of a refusal (`detail`), or null when it said nothing readable. */
async function apiDetail(response: Response): Promise<string | null> {
  try {
    const data = await response.json();
    if (typeof data?.detail === 'string') return data.detail;
    if (Array.isArray(data?.detail)) {
      return data.detail.map((d: { msg?: string }) => d.msg || String(d)).join(', ');
    }
  } catch {
    // ignore parse errors
  }
  return null;
}

/**
 * The error to throw for a refused request: the API's words as they are (D6), else `fallback`,
 * a message of the catalog (a `UserError`).
 */
export async function apiFailure(response: Response, fallback: Message): Promise<Error> {
  const detail = await apiDetail(response);
  return detail ? new Error(detail) : new UserError(fallback);
}

/** What to show of a failure: a `UserError`'s message, an error's own words, else `fallback`. */
export function failureText(error: unknown, fallback: Message): Text {
  if (error instanceof UserError) return error.text;
  return error instanceof Error && error.message ? error.message : fallback;
}

async function json<T>(response: Response, fallback: Message): Promise<T> {
  if (!response.ok) throw await apiFailure(response, fallback);
  return (await response.json()) as T;
}

/** The providers an invitation can go through; "none" when they cannot be read. */
export async function fetchInviteProviders(): Promise<InviteProviders> {
  try {
    const response = await api('/api/invitations/providers');
    if (!response.ok) return NO_PROVIDERS;
    const data = (await response.json()) as Partial<InviteProviders>;
    return {
      enabled: data.enabled === true,
      default_provider: data.default_provider ?? null,
      providers: Array.isArray(data.providers) ? data.providers : [],
    };
  } catch {
    return NO_PROVIDERS;
  }
}

export async function fetchInvitations(scope: InviteScope, id: string): Promise<Invitation[]> {
  const data = await json<{ invitations: Invitation[] }>(
    await api(`/api/invitations/${scope}/${encodeURIComponent(id)}`),
    msg('invitations.api.loadFailed')
  );
  return data.invitations ?? [];
}

export async function resendInvitation(id: string): Promise<{ sign_in_email_sent: boolean }> {
  return json(
    await api(`/api/invitations/${encodeURIComponent(id)}/resend`, { method: 'POST' }),
    msg('invitations.api.resendFailed')
  );
}

export async function revokeInvitation(id: string): Promise<void> {
  await json(
    await api(`/api/invitations/${encodeURIComponent(id)}`, { method: 'DELETE' }),
    msg('invitations.api.revokeFailed')
  );
}

export async function fetchGroupBindings(scope: InviteScope, id: string): Promise<GroupBindings> {
  return json(
    await api(`/api/idp-groups/${scope}/${encodeURIComponent(id)}`),
    msg('invitations.api.groupsLoadFailed')
  );
}

export async function bindGroup(
  scope: InviteScope,
  id: string,
  binding: GroupBinding
): Promise<GroupBindings> {
  return json(
    await api(`/api/idp-groups/${scope}/${encodeURIComponent(id)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(binding),
    }),
    msg('invitations.api.bindFailed')
  );
}

export async function unbindGroup(
  scope: InviteScope,
  id: string,
  binding: GroupBinding
): Promise<GroupBindings> {
  const query = new URLSearchParams({
    provider: binding.provider,
    group: binding.group,
    role: binding.role,
  });
  return json(
    await api(`/api/idp-groups/${scope}/${encodeURIComponent(id)}?${query}`, { method: 'DELETE' }),
    msg('invitations.api.unbindFailed')
  );
}
