/**
 * "Runs on" of the start form: what the agent of a session on ABI runs on. The
 * organisation's key, or one of the person's own logins (Account › Logins) of a kind
 * the profile's program takes. The default is the person's order there: its first
 * entry that has room. A profile that takes no login, and a session on an enrolled
 * machine (its node's credentials), have no choice. The start checks the choice
 * again; the session's `credential` says what it runs on (an id, never a value).
 */
import { msg, translate } from '@/i18n/message';
import { ORGANISATION, formatClock, formatIn, orderOf, stateLabel, type LoginList } from '@/lib/agent-logins';
import type { AgentProfile } from './types';

/** The value of "Runs on" for the person's order (nothing sent). */
export const BY_ORDER = '';

export interface CredentialChoice {
  value: string;
  label: string;
  disabled: boolean;
}

/** Whether a start takes this login: one out of usage waits, a token that does not work fails. */
const takesStart = (login: LoginList['logins'][number]) => login.state === 'ok' || login.state === 'out';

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
  const choices: CredentialChoice[] = [{ value: BY_ORDER, label: translate(msg('agentSessions.credential.yourOrder')), disabled: false }];
  for (const id of ordered) {
    const login = byId.get(id)!;
    choices.push({
      value: login.id,
      label: login.state === 'ok' ? login.name : `${login.name} (${stateLabel(login.state)})`,
      disabled: !takesStart(login),
    });
  }
  if (!profile.login_only) {
    choices.push({ value: ORGANISATION, label: translate(msg('agentSessions.credential.organisationKey')), disabled: false });
  }
  return choices;
}

/**
 * Whether the person has a login to add (or a token to replace) for `profile`: `required` when it runs on a login only
 * (the start would fail), `missing` when it has an organisation key too, which may not be theirs
 * to use; null when they have one that a start takes, or when the profile takes none.
 */
export function loginToAdd(profile: AgentProfile | undefined, logins: LoginList | null, onAbi: boolean): 'required' | 'missing' | null {
  const kinds = profile?.logins ?? [];
  if (!profile || !onAbi || kinds.length === 0 || logins === null) return null;
  if (logins.logins.some((login) => kinds.includes(login.kind) && takesStart(login))) return null;
  return profile.login_only ? 'required' : 'missing';
}

/** What a start sends for the choice: nothing for the person's order. */
export function credentialToSend(value: string, choices: readonly CredentialChoice[]): string | undefined {
  if (value === BY_ORDER) return undefined;
  return choices.some((choice) => choice.value === value && !choice.disabled) ? value : undefined;
}

/**
 * What the session page says of a session's credential: "Runs on Work" (one of the person's own
 * logins, by its name when the page could read them), "Runs on the organisation key", or null
 * before its agent first starts (and on an enrolled machine).
 */
export function runsOnText(credential: string | null | undefined, logins: LoginList | null): string | null {
  if (!credential) return null;
  if (credential === ORGANISATION) return translate(msg('agentSessions.credential.runsOnOrganisation'));
  const login = logins?.logins.find((each) => each.id === credential);
  return translate(login ? msg('agentSessions.credential.runsOn', { name: login.name }) : msg('agentSessions.credential.runsOnOne'));
}

/**
 * A session that waits for a usage limit: "Usage limit until Tue 15:05: it continues by itself
 * in 2 h 5 min". Null when it does not wait. Once the time has come, the runner starts it again
 * (within a minute).
 */
export function usageWaitText(until: string | null | undefined, now: number = Date.now()): string | null {
  if (!until) return null;
  if (Date.parse(until) <= now) return translate(msg('agentSessions.credential.limitNow', { clock: formatClock(until) }));
  return translate(msg('agentSessions.credential.limitIn', { clock: formatClock(until), in: formatIn(until, now) }));
}
