/**
 * "Runs on" of the start form: what the agent of a session on ABI runs on. The
 * organisation's key, or one of the person's own logins (Account › Logins) of a kind
 * the profile's program takes. The default is the person's order there: its first
 * entry that has room. A profile that takes no login, and a session on an enrolled
 * machine (its node's credentials), have no choice. The start checks the choice
 * again; the session's `credential` says what it runs on (an id, never a value).
 */
import { ORGANISATION, orderOf, stateLabel, type LoginList } from '@/lib/agent-logins';
import type { AgentProfile } from './types';

/** The value of "Runs on" for the person's order (nothing sent). */
export const BY_ORDER = '';

export interface CredentialChoice {
  value: string;
  label: string;
  disabled: boolean;
}

/** The choices for `profile`, or none when there is nothing to choose. */
export function credentialChoices(
  profile: AgentProfile | undefined,
  logins: LoginList | null,
  onAbi: boolean,
): CredentialChoice[] {
  const kinds = profile?.logins ?? [];
  if (!profile || !onAbi || kinds.length === 0 || logins === null) return [];
  const own = logins.logins.filter((login) => kinds.includes(login.kind));
  if (own.length === 0) return [];
  const byId = new Map(own.map((login) => [login.id, login]));
  const ordered = kinds.flatMap((kind) => orderOf(logins, kind)).filter((entry) => byId.has(entry));
  const choices: CredentialChoice[] = [{ value: BY_ORDER, label: 'Your order (Account › Logins)', disabled: false }];
  for (const id of ordered) {
    const login = byId.get(id)!;
    const usable = login.state === 'ok' || login.state === 'out';
    choices.push({
      value: login.id,
      label: login.state === 'ok' ? login.name : `${login.name} (${stateLabel(login.state)})`,
      disabled: !usable,
    });
  }
  if (!profile.login_only) {
    choices.push({ value: ORGANISATION, label: 'Organisation key', disabled: false });
  }
  return choices;
}

/** What a start sends for the choice: nothing for the person's order. */
export function credentialToSend(value: string, choices: readonly CredentialChoice[]): string | undefined {
  if (value === BY_ORDER) return undefined;
  return choices.some((choice) => choice.value === value && !choice.disabled) ? value : undefined;
}
