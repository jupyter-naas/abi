/**
 * "Run on" of the start form: ABI (a sandbox on the platform) or one of the person's own
 * enrolled machines (Account › Machines). On a machine the agent runs in a sandbox of that
 * machine; "directly as you" (no sandbox) is offered only when the organization allows it
 * (its sandbox policy's direct mode) and the machine's node does (`abi-node up --allow-direct`).
 * The start checks both again: the session's first status says where it really runs.
 */
import { msg, translate, type Message } from '@/i18n/message';
import type { Machine } from '@/lib/machines';
import type { SessionEvent } from './types';

/** The value of "Run on" for ABI. */
export const ON_ABI = '';

export interface RunOnChoice {
  value: string;
  label: string;
  disabled: boolean;
}

/** ABI first, then each active machine; an offline machine is shown and cannot be picked. */
export function runOnChoices(machines: readonly Machine[]): RunOnChoice[] {
  const active = machines.filter((m) => m.state === 'active');
  return [
    { value: ON_ABI, label: translate(msg('agentSessions.runOn.abi')), disabled: false },
    ...active.map((m) => ({
      value: m.id,
      label: m.online ? translate(msg('agentSessions.runOn.on', { name: m.name || m.id })) : translate(msg('agentSessions.runOn.offline', { name: m.name || m.id })),
      disabled: !m.online,
    })),
  ];
}

/** Whether "directly as you" is offered for this machine. */
export function directOffered(machine: Machine | undefined, organisationAllows: boolean): boolean {
  return !!machine && machine.online && organisationAllows && machine.direct_allowed;
}

/** Why "directly as you" is not offered on this machine, or null when it is (or no machine). */
export function directUnavailableReason(machine: Machine | undefined, organisationAllows: boolean): string | null {
  if (!machine || directOffered(machine, organisationAllows)) return null;
  if (!organisationAllows) return translate(msg('agentSessions.runOn.organizationNoDirect'));
  return translate(msg('agentSessions.runOn.nodeNoDirect'));
}

/** Where a session on a machine runs, from its first `starting` status. */
export interface SessionPlacement {
  machineId: string;
  direct: boolean;
  detail: string | null;
  /** What was missing for a direct start that was asked: `organisation`, `machine`. */
  directRefused: string[];
}

/** The placement of the first `starting` status that names a machine, or null (a session on ABI). */
export function placementOf(event: SessionEvent): SessionPlacement | null {
  const data = event.data;
  if (event.kind !== 'status' || data.state !== 'starting') return null;
  if (typeof data.machine_id !== 'string' || !data.machine_id) return null;
  return {
    machineId: data.machine_id,
    direct: data.direct === true,
    detail: typeof data.detail === 'string' ? data.detail : null,
    directRefused: Array.isArray(data.direct_refused) ? data.direct_refused.filter((p): p is string => typeof p === 'string') : [],
  };
}

const REFUSED: Record<string, Message> = {
  organisation: msg('agentSessions.runOn.refused.organisation'),
  machine: msg('agentSessions.runOn.refused.machine'),
};

/** The placement, in words for the session page. */
export function placementText(placement: SessionPlacement, machineName?: string | null): string {
  // The owner's machine; a viewer who cannot read it (another user) gets no name.
  const where = { named: machineName ? 'yes' : 'no', machine: machineName ?? '' };
  if (placement.direct) return translate(msg('agentSessions.runOn.direct', where));
  if (placement.directRefused.length) {
    const reasons = placement.directRefused.map((part) => (REFUSED[part] ? translate(REFUSED[part]) : part)).join('; ');
    return translate(msg('agentSessions.runOn.directRefused', { ...where, reasons }));
  }
  return translate(msg('agentSessions.runOn.sandbox', where));
}
