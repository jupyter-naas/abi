/** Pure helpers for the Agents tab. */
import { msg, type Message, type MessageKey, type Text } from '@/i18n/message';
import type { Tone } from '../data/data-ui';
import type { AgentRunSummary } from './agents-types';

export const ACTIVE = ['ACCEPTED', 'RUNNING', 'CANCELLING'];
/** What the host still executes: CANCELLING has been asked already. */
export const CANCELLABLE = ['ACCEPTED', 'RUNNING'];

/** The run statuses the catalog names (`settings.platform.system.runStatus`), shared with Orchestrations. */
const RUN_STATUSES = ['ACCEPTED', 'QUEUED', 'RUNNING', 'RETRYING', 'CANCELLING', 'SUCCEEDED', 'SKIPPED', 'FAILED', 'CANCELLED', 'TIMED_OUT'];

/** A run status's name; one the web app does not know yet reads as the API spells it, capitalized. */
export function runStatusLabel(status: string): Text {
  return RUN_STATUSES.includes(status)
    ? msg(`settings.platform.system.runStatus.${status}` as MessageKey)
    : status.charAt(0) + status.slice(1).toLowerCase();
}

/** Each filter is named by `settings.platform.system.agents.filters.<id>`. */
export type StatusFilterId = 'all' | 'active' | 'failed' | 'succeeded' | 'cancelled';

export const STATUS_FILTERS: { id: StatusFilterId; statuses: string[] }[] = [
  { id: 'all', statuses: [] },
  { id: 'active', statuses: ACTIVE },
  { id: 'failed', statuses: ['FAILED', 'TIMED_OUT'] },
  { id: 'succeeded', statuses: ['SUCCEEDED'] },
  { id: 'cancelled', statuses: ['CANCELLED'] },
];

export const statusLabel = runStatusLabel;

export function statusTone(status: string): Tone {
  if (status === 'SUCCEEDED') return 'success';
  if (status === 'RUNNING' || status === 'ACCEPTED') return 'info';
  if (status === 'CANCELLING' || status === 'TIMED_OUT') return 'warning';
  if (status === 'FAILED') return 'destructive';
  return 'neutral';
}

export const isActive = (status: string) => ACTIVE.includes(status);
export const isCancellable = (status: string) => CANCELLABLE.includes(status);

/** How long the run took, or has been running for (``now`` for live runs). */
export function runDuration(run: AgentRunSummary, now: number = Date.now()): number | null {
  if (run.duration_ms !== null && run.duration_ms !== undefined) return run.duration_ms;
  const start = run.submitted_at ? Date.parse(run.submitted_at) : NaN;
  if (Number.isNaN(start)) return null;
  const end = run.finished_at ? Date.parse(run.finished_at) : isActive(run.status) ? now : NaN;
  return Number.isNaN(end) ? null : Math.max(0, end - start);
}

/** "service:api" style callers read better without their kind. */
export function callerLabel(caller: string): Text {
  return caller || (msg('settings.platform.system.agents.unknownCaller') as Message);
}

/** ``module/run`` keys split on the first slash (module ids have none). */
export function splitKey(key: string): [string, string] {
  const at = key.indexOf('/');
  return at < 0 ? [key, ''] : [key.slice(0, at), key.slice(at + 1)];
}
