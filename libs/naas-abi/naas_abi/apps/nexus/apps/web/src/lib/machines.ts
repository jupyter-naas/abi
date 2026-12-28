/**
 * Enrolled machines: the person's own computers that run `abi-node`, through
 * /api/machines (see services/machines in the API). A machine enrols with a
 * one-time code made here: single use, 10 minutes, at most 5 open at a time.
 * The code is shown once and never kept here.
 *
 * Every route is a 404 when the platform does not offer the feature
 * `agent_session`: the probe (`probeMachines`) reads that as "off".
 */
import { formatter, mediumDate } from '@/i18n/format';
import { msg, translate, TextError, type Message, type Text } from '@/i18n/message';
import { authFetch } from '@/stores/auth';

export type MachineState = 'active' | 'removed';

export type Machine = {
  id: string;
  owner: string;
  name: string;
  account_id: string;
  /** `machine/<name>-<suffix>`: the machine's service account. */
  account_name: string;
  subject_prefix: string;
  os: string;
  arch: string;
  node_version: string;
  /** The node runs with --allow-direct (agents may run with no sandbox). */
  direct_allowed: boolean;
  state: MachineState;
  /** A heartbeat in the last 30 seconds. */
  online: boolean;
  created_at: string;
  last_seen_at: string | null;
  removed_at: string | null;
};

export type MachinePage = { items: Machine[]; cursor: string | null };

export type EnrolCode = {
  /** `XXXX-XXXX`. Shown once. */
  code: string;
  expires_at: string;
  /** The API the node enrols with. */
  api_url: string;
};

export const MAX_OPEN_CODES = 5;
export const NODE_PACKAGE = 'naas-abi-sdk[node]';

type Fetcher = (url: string, options?: RequestInit) => Promise<Response>;

/** What the API said went wrong, in words for the user. */
export class MachinesError extends TextError {
  readonly status: number;

  constructor(text: Text, status: number) {
    super(text);
    this.name = 'MachinesError';
    this.status = status;
  }
}

async function failure(response: Response, fallback: Message): Promise<MachinesError> {
  let detail = '';
  try {
    const body = await response.json();
    if (typeof body?.detail === 'string') detail = body.detail;
    else if (typeof body?.detail?.message === 'string') detail = body.detail.message;
  } catch {
    // no JSON body
  }
  if (response.status === 404) {
    return new MachinesError(detail === 'Not found' ? msg('account.machines.errors.gone') : fallback, 404);
  }
  if (response.status === 409) {
    return new MachinesError(
      detail || msg('account.machines.errors.tooManyCodes', { max: MAX_OPEN_CODES }),
      409,
    );
  }
  return new MachinesError(detail || fallback, response.status);
}

export type MachinesProbe = 'on' | 'off' | 'error';

/** Whether the platform offers machines: the list answers (on), or is a 404 (off). */
export async function probeMachines(fetcher: Fetcher = authFetch): Promise<MachinesProbe> {
  try {
    const response = await fetcher('/api/machines?limit=1');
    if (response.ok) return 'on';
    return response.status === 404 ? 'off' : 'error';
  } catch {
    return 'error';
  }
}

export async function listMachines(fetcher: Fetcher = authFetch): Promise<Machine[]> {
  const items: Machine[] = [];
  let cursor: string | null = null;
  do {
    const query: string = cursor ? `?limit=200&cursor=${encodeURIComponent(cursor)}` : '?limit=200';
    const response = await fetcher(`/api/machines${query}`);
    if (!response.ok) throw await failure(response, msg('account.machines.errors.load'));
    const page = (await response.json()) as MachinePage;
    items.push(...page.items);
    cursor = page.cursor;
  } while (cursor);
  return items;
}

export async function createEnrolCode(fetcher: Fetcher = authFetch): Promise<EnrolCode> {
  const response = await fetcher('/api/machines/codes', { method: 'POST' });
  if (!response.ok) throw await failure(response, msg('account.machines.errors.code'));
  return (await response.json()) as EnrolCode;
}

export async function removeMachine(id: string, fetcher: Fetcher = authFetch): Promise<Machine> {
  const response = await fetcher(`/api/machines/${encodeURIComponent(id)}`, { method: 'DELETE' });
  if (!response.ok) throw await failure(response, msg('account.machines.errors.remove'));
  return (await response.json()) as Machine;
}

/** The three commands to run on the machine: install, enrol with the code, start. */
export function enrolCommands(code: string, apiUrl: string): string[] {
  const base = apiUrl.replace(/\/+$/, '');
  return [
    `pipx install '${NODE_PACKAGE}'`,
    `abi-node enrol ${base} --code ${code}`,
    'abi-node up',
  ];
}

/** Minutes and seconds until `expiresAt`, or null once it has passed. */
export function timeLeft(expiresAt: string, now: number = Date.now()): string | null {
  const left = Math.floor((new Date(expiresAt).getTime() - now) / 1000);
  if (Number.isNaN(left) || left <= 0) return null;
  const minutes = Math.floor(left / 60);
  const seconds = String(left % 60).padStart(2, '0');
  return `${minutes}:${seconds}`;
}

/** When the machine was last seen, in words: "Never", "Just now", "5 min ago", a day. */
export function formatLastSeen(value: string | null, now: number = Date.now()): string {
  if (!value) return translate(msg('common.never'));
  const time = new Date(value).getTime();
  if (Number.isNaN(time)) return translate(msg('common.never'));
  const seconds = Math.max(0, Math.floor((now - time) / 1000));
  if (seconds < 60) return translate(msg('shell.time.justNow'));
  if (seconds < 3600) return translate(msg('shell.time.minutesAgo', { minutes: Math.floor(seconds / 60) }));
  if (seconds < 86400) return translate(msg('shell.time.hoursAgo', { hours: Math.floor(seconds / 3600) }));
  return mediumDate(formatter(), time);
}

/** The operating system and the architecture, as the node said them. */
export function formatPlatform(machine: Pick<Machine, 'os' | 'arch'>): string {
  return [machine.os, machine.arch].filter(Boolean).join(' / ') || '—';
}
