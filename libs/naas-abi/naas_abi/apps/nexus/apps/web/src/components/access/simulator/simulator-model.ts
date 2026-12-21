import { msg, type Message, type Text } from '@/i18n/message';
import type { DecidingStatement, Simulation } from '@/lib/iam-admin/types';
import { scopeLabel } from '../attachments/attachments-model';
import { platformAccessPath } from '../access-paths';

const REASONS: Record<string, 'allow' | 'explicitDeny' | 'implicitDeny' | 'suspended' | 'sealed'> = {
  allow: 'allow',
  explicit_deny: 'explicitDeny',
  implicit_deny: 'implicitDeny',
  suspended: 'suspended',
  sealed: 'sealed',
};

/** IAM's reason for a decision, in a sentence; a reason this page does not know, as IAM says it. */
export function reasonText(reason: string): Text {
  const key = REASONS[reason];
  return key ? msg(`access.simulator.reason.${key}`) : reason;
}

export function headline(simulation: Pick<Simulation, 'allowed'>): Message {
  return msg(simulation.allowed ? 'access.simulator.allowed' : 'access.simulator.denied');
}

/** Whose statement decided: a call can be the principal's own, its user's, or a token's. */
export function sideText(side: DecidingStatement['side']): Message {
  return msg(`access.simulator.side.${side}`);
}

export type Fact = { label: Message; value: Text };

/** What to show of the deciding statement, in reading order; empty fields are left out. */
export function statementFacts(statement: DecidingStatement): Fact[] {
  const facts: Fact[] = [
    { label: msg('access.simulator.facts.effect'), value: statement.effect },
    { label: msg('access.simulator.facts.heldBy'), value: sideText(statement.side) },
    {
      label: msg('access.simulator.facts.policy'),
      value: statement.policy_name
        ? `${statement.policy_name} (${statement.policy_id})`
        : (statement.policy_id ?? msg('access.simulator.theToken')),
    },
    {
      label: msg('access.simulator.facts.statement'),
      value: `#${statement.statement_index + 1}${statement.sid ? ` (${statement.sid})` : ''}`,
    },
  ];
  if (statement.attachment_id) facts.push({ label: msg('access.simulator.facts.attachment'), value: statement.attachment_id });
  if (statement.scope) facts.push({ label: msg('access.simulator.facts.attachedAt'), value: scopeLabel(statement.scope) });
  if (statement.via_group) facts.push({ label: msg('access.simulator.facts.throughGroup'), value: statement.via_group });
  return facts;
}

/** What a link opens the Simulator with (`?principal=&action=&resource=`, #1869): the
 *  question to ask IAM again, as Activity's "Authorized by" names it. */
export type SimulatorPrefill = { principal: string; action: string; resource: string };

const PREFILL_KEYS = ['principal', 'action', 'resource'] as const;

/** The question a Simulator address asks (each part '' when absent). */
export function simulatorPrefill(params: URLSearchParams): SimulatorPrefill {
  const [principal, action, resource] = PREFILL_KEYS.map((key) => (params.get(key) ?? '').trim());
  return { principal, action, resource };
}

/** Settings › Platform › Access › Simulator, its form filled with what is known. */
export function simulatorHref(prefill: Partial<SimulatorPrefill>): string {
  const params = new URLSearchParams();
  for (const key of PREFILL_KEYS) {
    const value = prefill[key]?.trim();
    if (value) params.set(key, value);
  }
  const query = params.toString();
  return `${platformAccessPath('simulator')}${query ? `?${query}` : ''}`;
}
